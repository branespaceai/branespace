"""Fork-safe exact-child custody and cleanup primitives."""

from __future__ import annotations

import errno
import os
import signal
import socket
import subprocess
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, final

_WORKER_GRACEFUL_EXIT_SECONDS = 32.0
_WORKER_TERMINATE_SECONDS = 1.0
_WORKER_KILL_SECONDS = 1.0
_WORKER_POLL_SECONDS = 0.01
_WORKER_EOF_SECONDS = 0.25
_MANAGER_CLOSE_MARGIN_SECONDS = 0.25
_CURRENT_PROCESS_ID = os.getpid
_CLOSE_DESCRIPTOR = os.close
_WAITPID = os.waitpid
_KILL_EXACT_PROCESS = os.kill
_WAITPID_NOHANG = os.WNOHANG
_FORK_REGISTRY_LOCK = threading.Lock()
_FORK_SENSITIVE_PROXIES: dict[int, Any] = {}
_FORK_ENDPOINT_SNAPSHOT: tuple[Any, ...] = ()


def _before_process_fork() -> None:
    global _FORK_ENDPOINT_SNAPSHOT
    _FORK_REGISTRY_LOCK.acquire()
    _FORK_ENDPOINT_SNAPSHOT = tuple(_FORK_SENSITIVE_PROXIES.values())


def _after_process_fork_in_parent() -> None:
    global _FORK_ENDPOINT_SNAPSHOT
    _FORK_ENDPOINT_SNAPSHOT = ()
    _FORK_REGISTRY_LOCK.release()


def _after_process_fork_in_child() -> None:
    global _FORK_ENDPOINT_SNAPSHOT, _FORK_REGISTRY_LOCK
    try:
        for proxy in _FORK_ENDPOINT_SNAPSHOT:
            with suppress(BaseException):
                proxy._invalidate_after_fork_without_locks()
        _FORK_SENSITIVE_PROXIES.clear()
    finally:
        _FORK_ENDPOINT_SNAPSHOT = ()
        _FORK_REGISTRY_LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(
        before=_before_process_fork,
        after_in_parent=_after_process_fork_in_parent,
        after_in_child=_after_process_fork_in_child,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _ExactChildObservation:
    state: str
    raw_wait_status: int | None

    @property
    def is_observed_alive(self) -> bool:
        return self.state == "OWNED_RUNNING"

    @property
    def is_terminal(self) -> bool:
        return self.state in ("NO_CHILD", "EXACT_EXITED", "LOST", "FORK_INVALID")

    @property
    def was_host_reaped(self) -> bool:
        return self.state == "EXACT_EXITED"

    @property
    def is_clean_exit(self) -> bool:
        status = self.raw_wait_status
        return (
            self.state == "EXACT_EXITED"
            and status is not None
            and os.WIFEXITED(status)
            and os.WEXITSTATUS(status) == 0
        )

    def __repr__(self) -> str:
        return "<private exact child observation>"


@final
class _ExactChildCustody:
    """Exclusive host authority over one exact spawned child PID.

    The launch handle is detached immediately after its PID is adopted and is
    never consulted for lifecycle truth.  A launch ticket may retain that inert
    handle only until interrupted adoption is resolved.  Only this object's
    captured exact-PID ``waitpid`` observations may establish exit.
    """

    __slots__ = (
        "_creator_pid",
        "_lock",
        "_pending_process",
        "_pid",
        "_raw_wait_status",
        "_state",
    )

    def __init__(self, process: subprocess.Popen[bytes] | None = None) -> None:
        object.__setattr__(self, "_creator_pid", _CURRENT_PROCESS_ID())
        object.__setattr__(self, "_lock", threading.RLock())
        object.__setattr__(self, "_pending_process", None)
        object.__setattr__(self, "_pid", None)
        object.__setattr__(self, "_raw_wait_status", None)
        object.__setattr__(self, "_state", "PENDING_SPAWN")
        if process is not None:
            self.adopt_exact_process(process)

    @property
    def exact_pid(self) -> int:
        with self._lock:
            self._resume_pending_adoption_locked()
            pid = self._pid
            if type(pid) is not int or pid <= 0:
                raise RuntimeError("computer supervisor exact child PID is unavailable.")
            return pid

    def adopt_exact_process(self, process: subprocess.Popen[bytes]) -> None:
        """Monotonically retain and detach one exact Popen launch handle."""

        with self._lock:
            if self._state == "OWNED_RUNNING":
                if self._pid != process.pid:
                    raise RuntimeError("computer supervisor exact child custody drifted.")
                process._child_created = False
                return
            if self._state != "PENDING_SPAWN":
                raise RuntimeError("computer supervisor exact child custody is terminal.")
            pending_process = self._pending_process
            if pending_process is not None and pending_process is not process:
                raise RuntimeError("computer supervisor exact child custody drifted.")
            object.__setattr__(self, "_pending_process", process)
            self._resume_pending_adoption_locked()

    def resolve_spawn_completion(self, process: subprocess.Popen[bytes] | None) -> None:
        """Resume adoption, or prove that this launch never returned a child."""

        with self._lock:
            if process is not None:
                pending_process = self._pending_process
                if pending_process is not None and pending_process is not process:
                    raise RuntimeError("computer supervisor exact child custody drifted.")
                object.__setattr__(self, "_pending_process", process)
            self._resume_pending_adoption_locked()
            if self._state == "PENDING_SPAWN" and self._pending_process is None:
                object.__setattr__(self, "_state", "NO_CHILD")

    def observe_nohang(self) -> _ExactChildObservation:
        foreign = self._foreign_creator_observation_without_locks()
        if foreign is not None:
            return foreign
        with self._lock:
            self._resume_pending_adoption_locked()
            current = self._snapshot_locked()
            if current.state != "OWNED_RUNNING":
                return current
            pid = self._pid
            if type(pid) is not int or pid <= 0:
                return self._mark_custody_lost_locked()
            while True:
                try:
                    observed_pid, raw_status = _WAITPID(pid, _WAITPID_NOHANG)
                except ChildProcessError:
                    return self._mark_custody_lost_locked()
                except OSError as exception:
                    if exception.errno == errno.EINTR:
                        continue
                    if exception.errno == errno.ECHILD:
                        return self._mark_custody_lost_locked()
                    raise
                if observed_pid == 0:
                    return self._snapshot_locked()
                if (
                    type(observed_pid) is not int
                    or observed_pid != pid
                    or type(raw_status) is not int
                    or raw_status < 0
                ):
                    return self._mark_custody_lost_locked()
                object.__setattr__(self, "_state", "EXACT_EXITED")
                object.__setattr__(self, "_raw_wait_status", raw_status)
                return self._snapshot_locked()

    def signal_exact(self, signal_number: int) -> _ExactChildObservation:
        foreign = self._foreign_creator_observation_without_locks()
        if foreign is not None:
            return foreign
        with self._lock:
            current = self.observe_nohang()
            if not current.is_observed_alive:
                return current
            while True:
                try:
                    _KILL_EXACT_PROCESS(self._pid, signal_number)
                except ProcessLookupError:
                    observation = self.observe_nohang()
                    if observation.is_observed_alive:
                        raise
                    return observation
                except OSError as exception:
                    if exception.errno == errno.EINTR:
                        continue
                    raise
                return self._snapshot_locked()

    def snapshot(self) -> _ExactChildObservation:
        foreign = self._foreign_creator_observation_without_locks()
        if foreign is not None:
            return foreign
        with self._lock:
            self._resume_pending_adoption_locked()
            return self._snapshot_locked()

    def invalidate_after_fork_without_locks(self) -> None:
        pending_process = object.__getattribute__(self, "_pending_process")
        if pending_process is not None:
            with suppress(BaseException):
                pending_process._child_created = False
        object.__setattr__(self, "_pending_process", None)
        object.__setattr__(self, "_state", "FORK_INVALID")
        object.__setattr__(self, "_raw_wait_status", None)

    def _resume_pending_adoption_locked(self) -> None:
        if self._state != "PENDING_SPAWN":
            return
        process = self._pending_process
        if process is None:
            return
        pid = process.pid
        if type(pid) is not int or pid <= 0:
            raise ValueError("computer supervisor exact child PID is unavailable.")
        process._child_created = False
        object.__setattr__(self, "_pid", pid)
        object.__setattr__(self, "_pending_process", None)
        object.__setattr__(self, "_state", "OWNED_RUNNING")

    def _mark_custody_lost_locked(self) -> _ExactChildObservation:
        object.__setattr__(self, "_state", "LOST")
        object.__setattr__(self, "_raw_wait_status", None)
        return self._snapshot_locked()

    def _foreign_creator_observation_without_locks(
        self,
    ) -> _ExactChildObservation | None:
        if self._creator_pid == _CURRENT_PROCESS_ID():
            return None
        if self._state != "FORK_INVALID":
            object.__setattr__(self, "_state", "LOST")
            object.__setattr__(self, "_raw_wait_status", None)
        return _ExactChildObservation(
            state=self._state,
            raw_wait_status=self._raw_wait_status,
        )

    def _snapshot_locked(self) -> _ExactChildObservation:
        return _ExactChildObservation(
            state=self._state,
            raw_wait_status=self._raw_wait_status,
        )

    def __repr__(self) -> str:
        return "<private exact child custody>"


def _manager_close_timeout_seconds() -> float:
    return (
        _WORKER_GRACEFUL_EXIT_SECONDS
        + _WORKER_TERMINATE_SECONDS
        + _WORKER_KILL_SECONDS
        + _MANAGER_CLOSE_MARGIN_SECONDS
    )


def _unique_exact_custodies(
    values: tuple[_ExactChildCustody, ...],
) -> tuple[_ExactChildCustody, ...]:
    unique: dict[int, _ExactChildCustody] = {}
    for value in values:
        if type(value) is _ExactChildCustody:
            unique[id(value)] = value
    return tuple(unique.values())


def _bounded_reap_exact_process(
    custody: _ExactChildCustody,
) -> _ExactChildObservation:
    """Try graceful exit, then signal only the exact PID retained in custody."""

    observation = _wait_for_exact_terminal(
        custody,
        timeout_seconds=_WORKER_GRACEFUL_EXIT_SECONDS,
    )
    if observation.is_terminal:
        return observation
    return _force_reap_exact_process(custody)


def _wait_for_exact_clean_exit(
    custody: _ExactChildCustody,
    *,
    cancellation_requested: Any,
    timeout_seconds: float,
) -> bool:
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        cancelled = True
        try:
            cancelled = cancellation_requested() is not False
        except BaseException:
            cancelled = True
        if cancelled:
            return False
        observation = custody.observe_nohang()
        if observation.is_terminal:
            return observation.is_clean_exit
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(_WORKER_POLL_SECONDS, remaining))


def _require_exact_control_eof(
    control: socket.socket,
    *,
    cancellation_requested: Any,
) -> bool:
    if cancellation_requested():
        return False
    previous_timeout: float | None = None
    value: bytes | None = None
    failed = False
    try:
        previous_timeout = control.gettimeout()
        control.settimeout(_WORKER_EOF_SECONDS)
        value = control.recv(1)
    except BaseException:
        failed = True
    finally:
        try:
            control.settimeout(previous_timeout)
        except BaseException:
            failed = True
    return not failed and not cancellation_requested() and value == b""


def _wait_for_exact_terminal(
    custody: _ExactChildCustody,
    *,
    timeout_seconds: float,
) -> _ExactChildObservation:
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        observation = custody.observe_nohang()
        if observation.is_terminal:
            return observation
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return observation
        time.sleep(min(_WORKER_POLL_SECONDS, remaining))


def _force_reap_exact_process(
    custody: _ExactChildCustody,
) -> _ExactChildObservation:
    observation = custody.observe_nohang()
    if observation.is_terminal:
        return observation
    observation = custody.signal_exact(signal.SIGTERM)
    if observation.is_terminal:
        return observation
    observation = _wait_for_exact_terminal(
        custody,
        timeout_seconds=_WORKER_TERMINATE_SECONDS,
    )
    if observation.is_terminal:
        return observation
    observation = custody.signal_exact(signal.SIGKILL)
    if observation.is_terminal:
        return observation
    return _wait_for_exact_terminal(
        custody,
        timeout_seconds=_WORKER_KILL_SECONDS,
    )


def _bounded_reap_exact_custody_group(
    custodies: tuple[_ExactChildCustody, ...],
    *,
    aggregate_deadline: float | None = None,
) -> None:
    """Reap raw launch custodies under one aggregate shutdown bound."""

    pending = list(custodies)
    overall_deadline = (
        time.monotonic() + _manager_close_timeout_seconds()
        if aggregate_deadline is None
        else aggregate_deadline
    )
    pending = _poll_custody_group_until(
        pending,
        deadline=min(
            overall_deadline,
            time.monotonic() + _WORKER_GRACEFUL_EXIT_SECONDS,
        ),
    )
    for custody in pending:
        with suppress(BaseException):
            custody.signal_exact(signal.SIGTERM)
    pending = _poll_custody_group_until(
        pending,
        deadline=min(
            overall_deadline,
            time.monotonic() + _WORKER_TERMINATE_SECONDS,
        ),
    )
    for custody in pending:
        with suppress(BaseException):
            custody.signal_exact(signal.SIGKILL)
    _poll_custody_group_until(
        pending,
        deadline=min(
            overall_deadline,
            time.monotonic() + _WORKER_KILL_SECONDS,
        ),
    )


def _force_reap_exact_custody_group(
    custodies: tuple[_ExactChildCustody, ...],
    *,
    aggregate_deadline: float,
) -> None:
    """Resume interrupted raw-custody cleanup without another grace phase."""

    pending = list(custodies)
    for custody in pending:
        with suppress(BaseException):
            custody.signal_exact(signal.SIGTERM)
    pending = _poll_custody_group_until(
        pending,
        deadline=min(
            aggregate_deadline,
            time.monotonic() + _WORKER_TERMINATE_SECONDS,
        ),
    )
    for custody in pending:
        with suppress(BaseException):
            custody.signal_exact(signal.SIGKILL)
    _poll_custody_group_until(
        pending,
        deadline=min(
            aggregate_deadline,
            time.monotonic() + _WORKER_KILL_SECONDS,
        ),
    )


def _poll_custody_group_until(
    custodies: list[_ExactChildCustody],
    *,
    deadline: float,
) -> list[_ExactChildCustody]:
    pending = list(custodies)
    while pending:
        still_pending: list[_ExactChildCustody] = []
        for custody in pending:
            terminal = False
            with suppress(BaseException):
                terminal = custody.observe_nohang().is_terminal
            if not terminal:
                still_pending.append(custody)
        pending = still_pending
        if not pending:
            return []
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return pending
        time.sleep(min(_WORKER_POLL_SECONDS, remaining))
    return []


def _close_socket_endpoint(endpoint: socket.socket) -> bool:
    with suppress(BaseException):
        endpoint.shutdown(socket.SHUT_RDWR)
    endpoint.close()
    return endpoint.fileno() < 0
