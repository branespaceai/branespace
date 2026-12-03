"""Fork-safe exact-child custody and cleanup primitives."""

from __future__ import annotations

import errno
import os
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, final

from branespace.app.runtime.custody.application import application_child
from branespace.app.runtime.desktop.tls import bundled_tls_environment

_WORKER_GRACEFUL_EXIT_SECONDS = 32.0
_WORKER_TERMINATE_SECONDS = 1.0
_WORKER_KILL_SECONDS = 1.0
_WORKER_POLL_SECONDS = 0.01
_WORKER_EOF_SECONDS = 0.25
_MANAGER_CLOSE_MARGIN_SECONDS = 0.25
COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS = 5.0
COMPUTER_SUPERVISOR_TERMINAL_CLEANUP_CEILING_SECONDS = (
    _WORKER_GRACEFUL_EXIT_SECONDS
    + _WORKER_TERMINATE_SECONDS
    + _WORKER_KILL_SECONDS
    + _MANAGER_CLOSE_MARGIN_SECONDS
)
_CURRENT_PROCESS_ID = os.getpid
_CLOSE_DESCRIPTOR = os.close
_WAITPID = getattr(os, "waitpid", None)
_KILL_EXACT_PROCESS = os.kill
_WAITPID_NOHANG = getattr(os, "WNOHANG", None)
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
    windows_exit_code: int | None = None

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
        if self.windows_exit_code is not None:
            return self.state == "EXACT_EXITED" and self.windows_exit_code == 0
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
        "_native",
        "_pending_process",
        "_pid",
        "_raw_wait_status",
        "_state",
    )

    def __init__(self, process: subprocess.Popen[bytes] | None = None) -> None:
        native = None
        if os.name == "nt":
            from branespace.app.runtime.computer_windows.custody import WindowsChildCustody

            native = WindowsChildCustody()
        elif not callable(_WAITPID) or type(_WAITPID_NOHANG) is not int:
            raise RuntimeError("computer supervisor exact child custody is unsupported.")
        object.__setattr__(self, "_native", native)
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
        if self._native is not None:
            return self._native.exact_pid
        with self._lock:
            self._resume_pending_adoption_locked()
            pid = self._pid
            if type(pid) is not int or pid <= 0:
                raise RuntimeError("computer supervisor exact child PID is unavailable.")
            return pid

    def adopt_exact_process(self, process: subprocess.Popen[bytes]) -> None:
        """Monotonically retain and detach one exact Popen launch handle."""
        if self._native is not None:
            self._native.adopt(process)
            return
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
        if self._native is not None:
            self._native.resolve(process)
            return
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
        if self._native is not None:
            return self._native_observation(self._native.observe())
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
        if self._native is not None:
            raise RuntimeError("computer supervisor native custody does not use POSIX signals.")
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
        if self._native is not None:
            return self._native_observation(self._native.snapshot())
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

    @staticmethod
    def _native_observation(value) -> _ExactChildObservation:
        state, exit_code = value
        return _ExactChildObservation(state, None, exit_code)

    def terminate_exact(self, *, force: bool) -> _ExactChildObservation:
        if self._native is not None:
            return self._native_observation(self._native.terminate())
        return self.signal_exact(signal.SIGKILL if force else signal.SIGTERM)


def _manager_close_timeout_seconds() -> float:
    return COMPUTER_SUPERVISOR_TERMINAL_CLEANUP_CEILING_SECONDS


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
    timeout_seconds: float = _WORKER_EOF_SECONDS,
) -> bool:
    if cancellation_requested():
        return False
    previous_timeout: float | None = None
    value: bytes | None = None
    failed = False
    try:
        previous_timeout = control.gettimeout()
        control.settimeout(timeout_seconds)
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
    observation = custody.terminate_exact(force=False)
    if observation.is_terminal:
        return observation
    observation = _wait_for_exact_terminal(
        custody,
        timeout_seconds=_WORKER_TERMINATE_SECONDS,
    )
    if observation.is_terminal:
        return observation
    observation = custody.terminate_exact(force=True)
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
            custody.terminate_exact(force=False)
    pending = _poll_custody_group_until(
        pending,
        deadline=min(
            overall_deadline,
            time.monotonic() + _WORKER_TERMINATE_SECONDS,
        ),
    )
    for custody in pending:
        with suppress(BaseException):
            custody.terminate_exact(force=True)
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
            custody.terminate_exact(force=False)
    pending = _poll_custody_group_until(
        pending,
        deadline=min(
            aggregate_deadline,
            time.monotonic() + _WORKER_TERMINATE_SECONDS,
        ),
    )
    for custody in pending:
        with suppress(BaseException):
            custody.terminate_exact(force=True)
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


@final
class _BoundedSupervisorProcessAcquisition:
    """Let one daemon thread own launch FDs until Popen returns or is abandoned."""

    __slots__ = (
        "_arguments",
        "_cancellation_requested",
        "_condition",
        "_custody",
        "_deadline_monotonic_ns",
        "_owned_descriptors",
        "_process",
        "_process_factory",
        "_retain_spawned_process",
        "_start_gate",
        "_state",
        "_thread",
        "_windows_environment",
    )

    def __init__(
        self,
        *,
        executable_arguments: tuple[str, ...],
        control_descriptor: int,
        liveness_descriptor: int,
        expected_parent_pid: int,
        process_factory: Callable[..., subprocess.Popen[bytes]],
        retain_spawned_process: Callable[[subprocess.Popen[bytes]], None],
        cancellation_requested: Callable[[], bool],
        custody: _ExactChildCustody,
        deadline_monotonic_ns: int,
        windows_environment: dict[str, str] | None = None,
    ) -> None:
        owned_descriptors = _duplicate_launch_descriptors((control_descriptor, liveness_descriptor))
        object.__setattr__(
            self,
            "_arguments",
            (
                *executable_arguments,
                str(owned_descriptors[0]),
                str(owned_descriptors[1]),
                str(expected_parent_pid),
            ),
        )
        object.__setattr__(self, "_cancellation_requested", cancellation_requested)
        object.__setattr__(self, "_condition", threading.Condition())
        object.__setattr__(self, "_custody", custody)
        object.__setattr__(self, "_deadline_monotonic_ns", deadline_monotonic_ns)
        object.__setattr__(self, "_windows_environment", windows_environment)
        object.__setattr__(self, "_owned_descriptors", owned_descriptors)
        object.__setattr__(self, "_process", None)
        object.__setattr__(self, "_process_factory", process_factory)
        object.__setattr__(self, "_retain_spawned_process", retain_spawned_process)
        object.__setattr__(self, "_start_gate", threading.Event())
        object.__setattr__(self, "_state", "waiting")
        object.__setattr__(
            self,
            "_thread",
            threading.Thread(
                target=self._acquire,
                name="branespace-computer-supervisor-spawn",
                daemon=True,
            ),
        )

    def start(self) -> None:
        try:
            self._thread.start()
        except BaseException:
            self.abandon()
            self._start_gate.set()
            if self._thread.ident is None:
                _close_descriptors(self._take_owned_descriptors())
            raise
        self._start_gate.set()

    def claim_until_deadline(self) -> subprocess.Popen[bytes]:
        process: subprocess.Popen[bytes] | None = None
        while process is None:
            try:
                with self._condition:
                    if self._state == "returned":
                        if (
                            time.monotonic_ns() < self._deadline_monotonic_ns
                            and not self._cancellation_requested()
                        ):
                            process = self._process
                            object.__setattr__(self, "_state", "claimed")
                        else:
                            object.__setattr__(self, "_state", "abandoned")
                        self._condition.notify_all()
                        break
                    if self._state in ("abandoned", "failed"):
                        break
                    remaining_ns = self._deadline_monotonic_ns - time.monotonic_ns()
                    if remaining_ns <= 0 or self._cancellation_requested():
                        object.__setattr__(self, "_state", "abandoned")
                        self._condition.notify_all()
                        break
                    self._condition.wait(min(_WORKER_POLL_SECONDS, remaining_ns / 1_000_000_000))
            except BaseException:
                self.abandon()
                break
        if process is None:
            raise RuntimeError("computer supervisor exact child acquisition failed.")
        _adopt_claimed_process(
            process=process,
            retain_spawned_process=self._retain_spawned_process,
            custody=self._custody,
        )
        return process

    def abandon(self) -> None:
        with self._condition:
            if self._state in ("waiting", "returned"):
                object.__setattr__(self, "_state", "abandoned")
                self._condition.notify_all()

    def _acquire(self) -> None:
        self._start_gate.wait()
        with self._condition:
            if self._state != "waiting":
                descriptors = self._take_owned_descriptors()
                self._condition.notify_all()
                _close_descriptors(descriptors)
                return
        process: subprocess.Popen[bytes] | None = None
        try:
            if os.name == "nt":
                from branespace.app.runtime.computer_windows.native import create_worker

                process = create_worker(
                    self._arguments,
                    inherited_sockets=self._owned_descriptors,
                    before_create=self._require_live_launch,
                    environment=self._windows_environment,
                )
            else:
                process = self._process_factory(
                    self._arguments,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    **application_child(
                        {"LANG": "C", "LC_ALL": "C", **bundled_tls_environment()},
                        descriptors=self._owned_descriptors,
                    ),
                    restore_signals=True,
                    start_new_session=True,
                )
        except BaseException:
            pass
        finally:
            _close_descriptors(self._take_owned_descriptors())
        if process is None:
            with self._condition:
                if self._state == "waiting":
                    object.__setattr__(self, "_state", "failed")
                self._condition.notify_all()
            return
        late_process = False
        with self._condition:
            if self._state != "waiting" or time.monotonic_ns() >= self._deadline_monotonic_ns:
                object.__setattr__(self, "_state", "abandoned")
                late_process = True
            else:
                object.__setattr__(self, "_process", process)
                object.__setattr__(self, "_state", "returned")
            self._condition.notify_all()
            while self._state == "returned":
                self._condition.wait()
            late_process = late_process or self._state == "abandoned"
        if late_process:
            _reap_late_process(process)

    def _take_owned_descriptors(self) -> tuple[int, ...]:
        descriptors = self._owned_descriptors
        object.__setattr__(self, "_owned_descriptors", ())
        return descriptors

    def _require_live_launch(self) -> None:
        with self._condition:
            if (
                self._state != "waiting"
                or time.monotonic_ns() >= self._deadline_monotonic_ns
                or self._cancellation_requested()
            ):
                raise RuntimeError("computer supervisor exact child acquisition failed.")


def _bounded_spawn_and_adopt_exact_process(
    *,
    custody: _ExactChildCustody,
    executable_arguments: tuple[str, ...],
    control_descriptor: int,
    liveness_descriptor: int,
    expected_parent_pid: int,
    process_factory: Callable[..., subprocess.Popen[bytes]],
    retain_spawned_process: Callable[[subprocess.Popen[bytes]], None],
    cancellation_requested: Callable[[], bool],
    timeout_seconds: float = COMPUTER_SUPERVISOR_SPAWN_CEILING_SECONDS,
    windows_environment: dict[str, str] | None = None,
) -> subprocess.Popen[bytes]:
    deadline_monotonic_ns = time.monotonic_ns() + int(max(0.0, timeout_seconds) * 1_000_000_000)
    acquisition: _BoundedSupervisorProcessAcquisition | None = None
    try:
        acquisition = _BoundedSupervisorProcessAcquisition(
            executable_arguments=executable_arguments,
            control_descriptor=control_descriptor,
            liveness_descriptor=liveness_descriptor,
            expected_parent_pid=expected_parent_pid,
            process_factory=process_factory,
            retain_spawned_process=retain_spawned_process,
            cancellation_requested=cancellation_requested,
            custody=custody,
            deadline_monotonic_ns=deadline_monotonic_ns,
            windows_environment=windows_environment,
        )
        acquisition.start()
        return acquisition.claim_until_deadline()
    except BaseException:
        if acquisition is not None:
            acquisition.abandon()
        raise RuntimeError("computer supervisor exact child acquisition failed.") from None


def _adopt_claimed_process(
    *,
    process: subprocess.Popen[bytes],
    retain_spawned_process: Callable[[subprocess.Popen[bytes]], None],
    custody: _ExactChildCustody,
) -> None:
    retained = False
    operations = (
        ("retain", lambda: retain_spawned_process(process)),
        ("adopt", lambda: custody.adopt_exact_process(process)),
    )
    interrupted = False
    for name, operation in operations:
        while True:
            try:
                operation()
                retained = retained or name == "retain"
                break
            except Exception:
                if not retained:
                    _reap_late_process(process)
                raise RuntimeError("computer supervisor exact child acquisition failed.") from None
            except BaseException:
                interrupted = True
    if interrupted:
        raise RuntimeError("computer supervisor exact child acquisition failed.")


def _duplicate_launch_descriptors(descriptors: tuple[int, int]) -> tuple[int, int]:
    duplicates: list[int] = []
    try:
        for descriptor in descriptors:
            if type(descriptor) is not int or descriptor < 0:
                raise ValueError("computer supervisor exact child acquisition failed.")
            if os.name == "nt":
                from branespace.app.runtime.computer_windows.native import duplicate_socket_handle

                duplicate = duplicate_socket_handle(descriptor)
            else:
                duplicate = os.dup(descriptor)
                os.set_inheritable(duplicate, False)
            duplicates.append(duplicate)
    except BaseException:
        _close_descriptors(tuple(duplicates))
        raise RuntimeError("computer supervisor exact child acquisition failed.") from None
    if len(duplicates) != 2:
        _close_descriptors(tuple(duplicates))
        raise RuntimeError("computer supervisor exact child acquisition failed.")
    return duplicates[0], duplicates[1]


def _reap_late_process(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        from branespace.app.runtime.computer_windows.cleanup import reap_late_worker

        reap_late_worker(process)
        return
    pid = process.pid
    if type(pid) is not int or pid <= 0:
        raise RuntimeError("computer supervisor exact child PID is unavailable.")
    try:
        custody = _ExactChildCustody(process)
        observation = _force_reap_exact_process(custody)
        if observation.is_terminal:
            return
    except BaseException:
        # This process was returned only to the unpublished acquisition worker.
        # It is still this host's exact, unreaped child, so a zero-result
        # waitpid observation pins the PID against reuse before SIGKILL.  Keep a
        # raw fallback here because exact-custody construction and cleanup must
        # not be allowed to turn an abandoned late spawn into an orphan.
        pass
    _kill_and_wait_unpublished_exact_child(pid)


def _kill_and_wait_unpublished_exact_child(pid: int) -> None:
    while True:
        try:
            observed_pid, _ = _WAITPID(pid, _WAITPID_NOHANG)
        except ChildProcessError:
            return
        except OSError as exception:
            if exception.errno == errno.EINTR:
                continue
            if exception.errno == errno.ECHILD:
                return
            raise
        if observed_pid == pid:
            return
        if observed_pid != 0:
            raise RuntimeError("computer supervisor exact child custody drifted.")
        break

    while True:
        try:
            _KILL_EXACT_PROCESS(pid, signal.SIGKILL)
        except ProcessLookupError:
            break
        except OSError as exception:
            if exception.errno == errno.EINTR:
                continue
            if exception.errno != errno.ESRCH:
                raise
        break

    while True:
        try:
            observed_pid, _ = _WAITPID(pid, 0)
        except ChildProcessError:
            return
        except OSError as exception:
            if exception.errno == errno.EINTR:
                continue
            if exception.errno == errno.ECHILD:
                return
            raise
        if observed_pid != pid:
            raise RuntimeError("computer supervisor exact child custody drifted.")
        return


def _close_descriptors(descriptors: tuple[int, ...]) -> None:
    for descriptor in descriptors:
        with suppress(OSError):
            if os.name == "nt":
                socket.close(descriptor)
            else:
                os.close(descriptor)
