"""Dedicated clean-exec supervisor for one exact computer provider artifact.

This is private host composition.  Its wire identities, worker generations,
process handles, and proxies are deliberately neither Kernel contracts nor
durable facts.
"""

from __future__ import annotations

import errno
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn, final
from uuid import RFC_4122, UUID, uuid4

from branespace.app.runtime.computer_supervisor_recipe import (
    ComputerSupervisorLaunchRecipe,
    rematerialize_computer_supervisor_launch_recipe,
)
from branespace.app.runtime.computer_supervisor_wire import (
    _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    _ComputerSupervisorHandshakeIdentity,
    _receive_computer_supervisor_handshake,
    _receive_envelope,
    _require_expected_computer_supervisor_handshake,
    _send_envelope,
)
from branespace.kernel.domain.computer_resource_bindings import (
    ComputerExecutionBinding,
    ComputerExecutionLimits,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceMountedSeal,
    parse_computer_execution_binding,
    parse_computer_execution_limits,
    parse_computer_resource_descriptor_declaration,
    revalidate_computer_execution_binding_against_mounted_resource,
    revalidate_computer_resource_descriptor_declaration,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
    render_windows_msvcrt_command_line,
)
from branespace.kernel.domain.json_values import to_json_compatible

__all__: tuple[str, ...] = ()

_WORKER_MODULE = "branespace.app.runtime.computer_supervisor_worker"
_LAUNCH_FRAME_KIND = "launch"
_READY_FRAME_KIND = "ready"
_EXECUTION_REQUEST_FRAME_KIND = "execution_request"
_EXECUTION_RESPONSE_FRAME_KIND = "execution_response"

_READY_MAX_FRAME_BYTES = _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES
_WORKER_GRACEFUL_EXIT_SECONDS = 32.0
_WORKER_TERMINATE_SECONDS = 1.0
_WORKER_KILL_SECONDS = 1.0
_WORKER_POLL_SECONDS = 0.01
_WORKER_EOF_SECONDS = 0.25
_MANAGER_CLOSE_MARGIN_SECONDS = 0.25
_PROVIDER_MAX_CLEANUP_NS = 30_000_000_000
_RESPONSE_IPC_MARGIN_NS = 1_000_000_000
_MAX_APP_HOME_UTF8_BYTES = 4_096
_MAX_ENTRYPOINT_UTF8_BYTES = 4_096
_MAX_SIGNED_64_BIT_INTEGER = (1 << 63) - 1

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

_LAUNCH_FIELDS = frozenset(
    (
        "activated_manifest_digest",
        "app_home",
        "binding_digest",
        "capability_name",
        "contract_digest",
        "contract_id",
        "launch_nonce",
        "provider_id",
        "provider_plugin_id",
        "resource_descriptor_revision",
        "runtime_artifact_paths",
        "runtime_artifact_revision",
        "runtime_entrypoint",
        "steward_plugin_id",
    )
)
_READY_FIELDS = frozenset(("declaration", "launch_nonce", "worker_generation_id"))
_EXECUTION_REQUEST_FIELDS = frozenset(
    (
        "binding_digest",
        "contract_id",
        "deadline_monotonic_ns",
        "launch_nonce",
        "limits",
        "operation_id",
        "request",
        "worker_generation_id",
    )
)
_EXECUTION_RESPONSE_FIELDS = frozenset(
    (
        "binding_digest",
        "contract_id",
        "launch_nonce",
        "operation_id",
        "response",
        "worker_generation_id",
    )
)


class ComputerProviderSupervisorUnavailableError(RuntimeError):
    """The exact provider supervisor did not become or remain ready."""

    def __init__(self) -> None:
        super().__init__("computer provider supervisor is unavailable.")


class ComputerProviderSupervisorOutcomeUnknownError(RuntimeError):
    """Dispatch may have reached the provider and can never be retried here."""

    def __init__(self) -> None:
        super().__init__("computer provider execution outcome is unknown.")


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


@dataclass(frozen=True, slots=True, repr=False)
class _ComputerSupervisorLaunchSpecification:
    app_home: Path
    recipe: ComputerSupervisorLaunchRecipe
    mounted_resource: ComputerResourceMountedSeal
    binding: ComputerExecutionBinding
    declaration: ComputerResourceDescriptorDeclaration
    launch_nonce: str

    def __repr__(self) -> str:
        return "<private computer supervisor launch specification>"


@dataclass(frozen=True, slots=True, repr=False)
class _ComputerSupervisorWorkerLaunch:
    app_home: Path
    recipe: ComputerSupervisorLaunchRecipe
    resource_descriptor_revision: str
    binding_digest: str
    launch_nonce: str

    def __repr__(self) -> str:
        return "<private computer supervisor worker launch>"


@final
class _ComputerSupervisorInFlightLaunchControl:
    """One manager-owned admission ticket spanning spawn through publication."""

    __slots__ = (
        "_cancel_requested",
        "_complete",
        "_custody",
        "_launch_identity",
        "_lock",
        "_parent_control",
        "_parent_liveness",
        "_predecessor_proxy",
        "_proxy",
        "_published",
        "_spawn_process",
    )

    def __init__(self, *, launch_identity: tuple[Any, ...] | None = None) -> None:
        object.__setattr__(self, "_cancel_requested", threading.Event())
        object.__setattr__(self, "_complete", threading.Event())
        object.__setattr__(self, "_custody", None)
        object.__setattr__(self, "_launch_identity", launch_identity)
        object.__setattr__(self, "_lock", threading.Lock())
        object.__setattr__(self, "_parent_control", None)
        object.__setattr__(self, "_parent_liveness", None)
        object.__setattr__(self, "_predecessor_proxy", None)
        object.__setattr__(self, "_proxy", None)
        object.__setattr__(self, "_published", threading.Event())
        object.__setattr__(self, "_spawn_process", None)

    def cancellation_requested(self) -> bool:
        return self._cancel_requested.is_set()

    def attach_exact_proxy(self, proxy: ComputerProviderSupervisorProxy) -> bool:
        if type(proxy) is not ComputerProviderSupervisorProxy:
            raise TypeError("computer supervisor launch ownership is invalid.")
        with self._lock:
            if self._proxy is not None or proxy._custody is not self._custody:
                raise RuntimeError("computer supervisor launch ownership is already attached.")
            object.__setattr__(self, "_proxy", proxy)
            return not self._cancel_requested.is_set()

    def attach_predecessor_proxy(self, proxy: ComputerProviderSupervisorProxy) -> None:
        if type(proxy) is not ComputerProviderSupervisorProxy:
            raise TypeError("computer supervisor predecessor ownership is invalid.")
        with self._lock:
            if self._predecessor_proxy is not None:
                raise RuntimeError("computer supervisor predecessor is already attached.")
            object.__setattr__(self, "_predecessor_proxy", proxy)

    def snapshot_predecessor_proxy(self) -> ComputerProviderSupervisorProxy | None:
        with self._lock:
            proxy = self._predecessor_proxy
        if proxy is None or type(proxy) is ComputerProviderSupervisorProxy:
            return proxy
        raise RuntimeError("computer supervisor predecessor ownership is invalid.")

    def attach_exact_custody(self, custody: _ExactChildCustody) -> bool:
        if type(custody) is not _ExactChildCustody:
            raise TypeError("computer supervisor launch custody is invalid.")
        with self._lock:
            if self._custody is not None or self._proxy is not None:
                raise RuntimeError("computer supervisor launch custody is already attached.")
            object.__setattr__(self, "_custody", custody)
            return not self._cancel_requested.is_set()

    def attach_parent_endpoints(
        self,
        control: socket.socket,
        liveness: socket.socket,
    ) -> bool:
        if type(control) is not socket.socket or type(liveness) is not socket.socket:
            raise TypeError("computer supervisor launch endpoints are invalid.")
        with self._lock:
            if self._parent_control is not None or self._parent_liveness is not None:
                raise RuntimeError("computer supervisor launch endpoints are already attached.")
            object.__setattr__(self, "_parent_control", control)
            object.__setattr__(self, "_parent_liveness", liveness)
            return not self._cancel_requested.is_set()

    def snapshot_parent_endpoints(self) -> tuple[socket.socket, socket.socket]:
        with self._lock:
            control = self._parent_control
            liveness = self._parent_liveness
        if type(control) is not socket.socket or type(liveness) is not socket.socket:
            raise RuntimeError("computer supervisor launch endpoints are unavailable.")
        return control, liveness

    def retain_spawned_process(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            retained = self._spawn_process
            if retained is not None and retained is not process:
                raise RuntimeError("computer supervisor launch process drifted.")
            object.__setattr__(self, "_spawn_process", process)
            process._child_created = False

    def resolve_exact_custody_after_launch(self) -> _ExactChildObservation:
        with self._lock:
            custody = self._custody
            process = self._spawn_process
        if type(custody) is not _ExactChildCustody:
            raise RuntimeError("computer supervisor launch custody is unavailable.")
        custody.resolve_spawn_completion(process)
        observation = custody.snapshot()
        if observation.state != "PENDING_SPAWN":
            with self._lock:
                if self._spawn_process is process:
                    object.__setattr__(self, "_spawn_process", None)
        return observation

    def request_parent_endpoint_close(self) -> bool:
        self._cancel_requested.set()
        with self._lock:
            control = self._parent_control
            liveness = self._parent_liveness
        if liveness is not None:
            with suppress(BaseException):
                _close_socket_endpoint(liveness)
        if control is not None:
            with suppress(BaseException):
                _close_socket_endpoint(control)
        return self.parent_endpoints_are_closed()

    def parent_endpoints_are_closed(self) -> bool:
        with self._lock:
            control = self._parent_control
            liveness = self._parent_liveness
        return (control is None or control.fileno() < 0) and (
            liveness is None or liveness.fileno() < 0
        )

    def cancel_and_snapshot_proxy(self) -> ComputerProviderSupervisorProxy | None:
        self._cancel_requested.set()
        return self.snapshot_proxy()

    def snapshot_proxy(self) -> ComputerProviderSupervisorProxy | None:
        with self._lock:
            proxy = self._proxy
        if proxy is None or type(proxy) is ComputerProviderSupervisorProxy:
            return proxy
        raise RuntimeError("computer supervisor launch ownership is invalid.")

    def snapshot_custody(self) -> _ExactChildCustody | None:
        with self._lock:
            custody = self._custody
        if custody is None or type(custody) is _ExactChildCustody:
            return custody
        raise RuntimeError("computer supervisor launch custody is invalid.")

    def mark_complete(self) -> None:
        self._complete.set()

    def is_complete(self) -> bool:
        return self._complete.is_set()

    def mark_published(self) -> None:
        self._published.set()

    def is_published(self) -> bool:
        return self._published.is_set()

    def blocks_launch_identity(self, launch_identity: tuple[Any, ...]) -> bool:
        with self._lock:
            return self._launch_identity == launch_identity

    def _invalidate_after_fork_without_locks(self) -> None:
        self._cancel_requested.set()
        control = object.__getattribute__(self, "_parent_control")
        liveness = object.__getattribute__(self, "_parent_liveness")
        process = object.__getattribute__(self, "_spawn_process")
        custody = object.__getattribute__(self, "_custody")
        proxy = object.__getattribute__(self, "_proxy")
        if process is not None:
            with suppress(BaseException):
                process._child_created = False
        if control is not None:
            with suppress(BaseException):
                control.close()
        if liveness is not None:
            with suppress(BaseException):
                liveness.close()
        if custody is not None:
            with suppress(BaseException):
                custody.invalidate_after_fork_without_locks()
        if proxy is not None:
            with suppress(BaseException):
                proxy._invalidate_after_fork_without_locks()

    def __repr__(self) -> str:
        return "<private computer supervisor in-flight launch control>"


@final
class ComputerProviderSupervisorManager:
    """Own exact clean-exec workers and recognize only their proxy objects."""

    __slots__ = (
        "_app_home",
        "_close_complete",
        "_close_cycle_complete",
        "_close_in_progress",
        "_closed",
        "_creator_pid",
        "_inflight_launches",
        "_leases",
        "_lock",
        "_proxies",
    )

    def __init__(self, *, app_home: Path) -> None:
        object.__setattr__(self, "_app_home", _require_absolute_app_home(app_home))
        object.__setattr__(self, "_close_complete", threading.Event())
        close_cycle_complete = threading.Event()
        close_cycle_complete.set()
        object.__setattr__(self, "_close_cycle_complete", close_cycle_complete)
        object.__setattr__(self, "_close_in_progress", False)
        object.__setattr__(self, "_closed", False)
        object.__setattr__(self, "_creator_pid", _CURRENT_PROCESS_ID())
        object.__setattr__(self, "_inflight_launches", {})
        object.__setattr__(self, "_leases", {})
        object.__setattr__(self, "_lock", threading.RLock())
        object.__setattr__(self, "_proxies", {})

    def launch(
        self,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: ComputerResourceMountedSeal,
        binding: ComputerExecutionBinding,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> ComputerProviderSupervisorProxy:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerProviderSupervisorUnavailableError from None
        try:
            specification = _seal_launch_specification(
                app_home=self._app_home,
                recipe=recipe,
                mounted_resource=mounted_resource,
                binding=binding,
                declaration=declaration,
                launch_nonce=str(uuid4()),
            )
        except BaseException:
            raise ComputerProviderSupervisorUnavailableError from None
        launch_identity = _launch_ownership_identity(specification)
        with self._lock:
            prior_controls = tuple(self._inflight_launches.values())
        self._reconcile_launch_controls(prior_controls)
        with self._lock:
            if self._closed:
                raise ComputerProviderSupervisorUnavailableError from None
            if any(
                control.blocks_launch_identity(launch_identity)
                for control in self._inflight_launches.values()
            ):
                raise ComputerProviderSupervisorUnavailableError from None
            launch_control = _ComputerSupervisorInFlightLaunchControl(
                launch_identity=launch_identity,
            )
            self._inflight_launches[id(launch_control)] = launch_control
        result: ComputerProviderSupervisorProxy | None = None
        failed = False
        try:
            proxy = _launch_worker(
                specification,
                launch_control=launch_control,
                on_closed=self._forget_proxy,
                on_frozen=self._register_lease,
            )
            publish = False
            with self._lock:
                if not self._closed and not launch_control.cancellation_requested():
                    self._proxies[id(proxy)] = proxy
                    publish = True
            if not publish:
                proxy.close()
                raise ComputerProviderSupervisorUnavailableError from None
            result = proxy
        except BaseException:
            failed = True
            failed_proxy: ComputerProviderSupervisorProxy | None = None
            with suppress(BaseException):
                failed_proxy = launch_control.cancel_and_snapshot_proxy()
            if failed_proxy is not None:
                with suppress(BaseException):
                    failed_proxy.close()
        finally:
            if not failed and result is not None:
                try:
                    launch_control.mark_published()
                    self._complete_launch_control(launch_control)
                except BaseException:
                    with suppress(BaseException):
                        launch_control.cancel_and_snapshot_proxy()
            else:
                try:
                    self._complete_launch_control(launch_control)
                except BaseException:
                    failed = True
        if failed or result is None:
            if result is not None:
                result.close()
            raise ComputerProviderSupervisorUnavailableError from None
        return result

    def restart_readiness(
        self,
        proxy: ComputerProviderSupervisorProxy,
    ) -> ComputerProviderSupervisorProxy:
        """Restart only an unused owned worker under its identical sealed identity."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerProviderSupervisorUnavailableError from None
        launch_control: _ComputerSupervisorInFlightLaunchControl | None = None
        result: ComputerProviderSupervisorProxy | None = None
        failed = False
        try:
            with self._lock:
                prior_controls = tuple(self._inflight_launches.values())
            self._reconcile_launch_controls(prior_controls)
            with self._lock:
                if self._closed or self._proxies.get(id(proxy)) is not proxy:
                    raise ComputerProviderSupervisorUnavailableError from None
                launch_identity = _launch_ownership_identity(proxy._specification)
                if any(
                    control.blocks_launch_identity(launch_identity)
                    for control in self._inflight_launches.values()
                ):
                    raise ComputerProviderSupervisorUnavailableError from None
                launch_control = _ComputerSupervisorInFlightLaunchControl(
                    launch_identity=launch_identity,
                )
                launch_control.attach_predecessor_proxy(proxy)
                self._inflight_launches[id(launch_control)] = launch_control
            specification = proxy._claim_readiness_restart()
            if not proxy._close_process() or launch_control.cancellation_requested():
                raise ComputerProviderSupervisorUnavailableError from None
            with self._lock:
                if self._proxies.get(id(proxy)) is proxy:
                    raise ComputerProviderSupervisorUnavailableError from None
            replacement_specification = _seal_launch_specification(
                app_home=specification.app_home,
                recipe=specification.recipe,
                mounted_resource=specification.mounted_resource,
                binding=specification.binding,
                declaration=specification.declaration,
                launch_nonce=str(uuid4()),
            )
            if launch_control.cancellation_requested():
                raise ComputerProviderSupervisorUnavailableError from None
            replacement = _launch_worker(
                replacement_specification,
                launch_control=launch_control,
                on_closed=self._forget_proxy,
                on_frozen=self._register_lease,
            )
            publish = False
            with self._lock:
                if not self._closed and not launch_control.cancellation_requested():
                    self._proxies[id(replacement)] = replacement
                    publish = True
            if not publish:
                replacement.close()
                raise ComputerProviderSupervisorUnavailableError from None
            result = replacement
        except BaseException:
            failed = True
            if launch_control is not None:
                failed_proxy = None
                with suppress(BaseException):
                    failed_proxy = launch_control.cancel_and_snapshot_proxy()
                if failed_proxy is not None:
                    with suppress(BaseException):
                        failed_proxy.close()
        finally:
            if launch_control is not None:
                if not failed and result is not None:
                    try:
                        launch_control.mark_published()
                        self._complete_launch_control(launch_control)
                    except BaseException:
                        with suppress(BaseException):
                            launch_control.cancel_and_snapshot_proxy()
                else:
                    try:
                        self._complete_launch_control(launch_control)
                    except BaseException:
                        failed = True
        if failed or result is None:
            if result is not None:
                result.close()
            raise ComputerProviderSupervisorUnavailableError from None
        return result

    def recognizes_exact_ready_proxy(
        self,
        proxy: object,
        *,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: ComputerResourceMountedSeal,
        binding: ComputerExecutionBinding,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        """Return true only for one owned live proxy with the exact rematerialized seal."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        if type(proxy) is not ComputerProviderSupervisorProxy:
            return False
        try:
            specification = _seal_launch_specification(
                app_home=self._app_home,
                recipe=recipe,
                mounted_resource=mounted_resource,
                binding=binding,
                declaration=declaration,
                launch_nonce=proxy._launch_nonce_for_recognition(),
            )
        except Exception:
            return False
        with self._lock:
            return (
                not self._closed
                and self._proxies.get(id(proxy)) is proxy
                and proxy._matches_ready_specification(specification)
            )

    def recognizes_exact_frozen_lease(
        self,
        lease: object,
        *,
        operation_id: str,
        recipe: ComputerSupervisorLaunchRecipe,
        mounted_resource: ComputerResourceMountedSeal,
        binding: ComputerExecutionBinding,
        declaration: ComputerResourceDescriptorDeclaration,
    ) -> bool:
        """Recognize one exact operation lease only by registered object identity."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        if type(lease) is not ComputerProviderSupervisorLease:
            return False
        try:
            operation_id = _require_canonical_uuid(operation_id)
            specification = _seal_launch_specification(
                app_home=self._app_home,
                recipe=recipe,
                mounted_resource=mounted_resource,
                binding=binding,
                declaration=declaration,
                launch_nonce=lease._launch_nonce_for_recognition(),
            )
        except Exception:
            return False
        with self._lock:
            return (
                not self._closed
                and self._leases.get(id(lease)) is lease
                and lease._matches_frozen_specification(
                    specification,
                    operation_id=operation_id,
                )
            )

    def close(self) -> None:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        self.fence_invocation_admission()
        aggregate_deadline = time.monotonic() + _manager_close_timeout_seconds()
        while True:
            with self._lock:
                if self._close_complete.is_set():
                    return
                if self._close_in_progress:
                    close_cycle_complete = self._close_cycle_complete
                    owns_close_cycle = False
                    controls: tuple[_ComputerSupervisorInFlightLaunchControl, ...] = ()
                    proxies: tuple[ComputerProviderSupervisorProxy, ...] = ()
                else:
                    close_cycle_complete = threading.Event()
                    object.__setattr__(self, "_close_cycle_complete", close_cycle_complete)
                    object.__setattr__(self, "_close_in_progress", True)
                    owns_close_cycle = True
                    controls = tuple(self._inflight_launches.values())
                    proxies = tuple(self._proxies.values())
            if not owns_close_cycle:
                remaining = aggregate_deadline - time.monotonic()
                if remaining <= 0 or not close_cycle_complete.wait(remaining):
                    return
                continue

            cycle_complete = False
            try:
                cycle_complete = self._run_close_cycle(
                    controls=controls,
                    proxies=proxies,
                    aggregate_deadline=aggregate_deadline,
                )
            except BaseException:
                cycle_complete = False
            finally:
                with self._lock:
                    if cycle_complete and not self._inflight_launches and not self._proxies:
                        self._close_complete.set()
                    object.__setattr__(self, "_close_in_progress", False)
                    close_cycle_complete.set()
            return

    def fence_invocation_admission(self) -> None:
        """Synchronously prevent every published worker generation from invocation."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        with self._lock:
            object.__setattr__(self, "_closed", True)
            leases = tuple(self._leases.values())
            proxies = tuple(self._proxies.values())
            for lease in leases:
                lease._fence_invocation_admission()
            for proxy in proxies:
                proxy._fence_invocation_admission()

    def _is_creator_process(self) -> bool:
        return self._creator_pid == _CURRENT_PROCESS_ID()

    def _invalidate_after_fork_without_locks(self) -> None:
        object.__setattr__(self, "_closed", True)
        proxies = tuple(self._proxies.values())
        controls = tuple(self._inflight_launches.values())
        self._proxies.clear()
        self._inflight_launches.clear()
        self._leases.clear()
        close_complete = threading.Event()
        close_complete.set()
        close_cycle_complete = threading.Event()
        close_cycle_complete.set()
        object.__setattr__(self, "_close_complete", close_complete)
        object.__setattr__(self, "_close_cycle_complete", close_cycle_complete)
        object.__setattr__(self, "_close_in_progress", False)
        for control in controls:
            control._invalidate_after_fork_without_locks()
        for proxy in proxies:
            proxy._invalidate_after_fork_without_locks()

    def _run_close_cycle(
        self,
        *,
        controls: tuple[_ComputerSupervisorInFlightLaunchControl, ...],
        proxies: tuple[ComputerProviderSupervisorProxy, ...],
        aggregate_deadline: float,
    ) -> bool:
        attached: list[ComputerProviderSupervisorProxy] = []
        for control in controls:
            proxy: ComputerProviderSupervisorProxy | None = None
            with suppress(BaseException):
                proxy = control.cancel_and_snapshot_proxy()
            if proxy is not None:
                attached.append(proxy)
        with _FORK_REGISTRY_LOCK:
            pass
        raw_custodies: list[_ExactChildCustody] = []
        for control in controls:
            try:
                control.resolve_exact_custody_after_launch()
                proxy = control.snapshot_proxy()
                custody = control.snapshot_custody()
            except BaseException:
                continue
            if proxy is not None:
                attached.append(proxy)
            elif custody is not None:
                control.request_parent_endpoint_close()
                raw_custodies.append(custody)
        candidates = _unique_exact_proxies((*proxies, *attached))
        self._close_exact_proxy_group(
            candidates,
            aggregate_deadline=aggregate_deadline,
        )
        raw_candidates = _unique_exact_custodies(tuple(raw_custodies))
        self._close_exact_custody_group(
            raw_candidates,
            aggregate_deadline=aggregate_deadline,
        )

        self._reconcile_launch_controls(controls)

        trailing: list[ComputerProviderSupervisorProxy] = []
        with self._lock:
            trailing.extend(self._proxies.values())
            unfinished_controls = tuple(self._inflight_launches.values())
        trailing_raw: list[_ExactChildCustody] = []
        for control in unfinished_controls:
            try:
                control.cancel_and_snapshot_proxy()
                control.resolve_exact_custody_after_launch()
                proxy = control.snapshot_proxy()
                custody = control.snapshot_custody()
            except BaseException:
                continue
            if proxy is not None:
                trailing.append(proxy)
            elif custody is not None:
                control.request_parent_endpoint_close()
                trailing_raw.append(custody)
        candidates = _unique_exact_proxies(tuple(trailing))
        self._close_exact_proxy_group(
            candidates,
            aggregate_deadline=aggregate_deadline,
        )
        raw_candidates = _unique_exact_custodies(tuple(trailing_raw))
        self._close_exact_custody_group(
            raw_candidates,
            aggregate_deadline=aggregate_deadline,
        )
        self._reconcile_launch_controls(unfinished_controls)
        self._prune_terminal_notified_proxies()

        controls_complete = all(control.is_complete() for control in unfinished_controls)
        proxies_complete = all(proxy._cleanup_complete.is_set() for proxy in candidates)
        custodies_complete = all(custody.snapshot().is_terminal for custody in raw_candidates)
        with self._lock:
            return (
                controls_complete
                and proxies_complete
                and custodies_complete
                and not self._inflight_launches
                and not self._proxies
            )

    def _close_exact_proxy_group(
        self,
        proxies: tuple[ComputerProviderSupervisorProxy, ...],
        *,
        aggregate_deadline: float,
    ) -> None:
        if not proxies:
            return
        for proxy in proxies:
            with suppress(BaseException):
                proxy._request_close()
        try:
            _bounded_reap_exact_proxy_group(
                proxies,
                aggregate_deadline=aggregate_deadline,
            )
        except BaseException:
            with suppress(BaseException):
                _force_reap_exact_proxy_group(
                    proxies,
                    aggregate_deadline=aggregate_deadline,
                )
        for proxy in proxies:
            try:
                if not proxy._finish_close():
                    proxy._finish_close()
            except BaseException:
                with suppress(BaseException):
                    proxy._finish_close()

    def _close_exact_custody_group(
        self,
        custodies: tuple[_ExactChildCustody, ...],
        *,
        aggregate_deadline: float,
    ) -> None:
        if not custodies:
            return
        try:
            _bounded_reap_exact_custody_group(
                custodies,
                aggregate_deadline=aggregate_deadline,
            )
        except BaseException:
            with suppress(BaseException):
                _force_reap_exact_custody_group(
                    custodies,
                    aggregate_deadline=aggregate_deadline,
                )

    def _complete_launch_control(
        self,
        control: _ComputerSupervisorInFlightLaunchControl,
    ) -> None:
        proxy = control.snapshot_proxy()
        custody = control.snapshot_custody()
        if custody is not None:
            control.resolve_exact_custody_after_launch()
        if proxy is not None:
            with self._lock:
                retained_proxy_work = (
                    not proxy._cleanup_complete.is_set()
                    or proxy._close_notification_state != "complete"
                )
                if retained_proxy_work:
                    self._proxies[id(proxy)] = proxy
            if retained_proxy_work and not control.is_published():
                return
            with _FORK_REGISTRY_LOCK:
                if not proxy._cleanup_complete.is_set():
                    _FORK_SENSITIVE_PROXIES[id(proxy)] = proxy
                if _FORK_SENSITIVE_PROXIES.get(id(control)) is control:
                    _FORK_SENSITIVE_PROXIES.pop(id(control), None)
        else:
            predecessor = control.snapshot_predecessor_proxy()
            if predecessor is not None:
                with predecessor._lock:
                    predecessor_left_ready = predecessor._state != "ready"
                with self._lock:
                    predecessor_work = predecessor_left_ready and (
                        not predecessor._cleanup_complete.is_set()
                        or predecessor._close_notification_state != "complete"
                    )
                    if predecessor_work:
                        self._proxies[id(predecessor)] = predecessor
                if predecessor_work:
                    return
            if custody is not None and not custody.snapshot().is_terminal:
                return
            control.request_parent_endpoint_close()
            if not control.parent_endpoints_are_closed():
                return
            with _FORK_REGISTRY_LOCK:
                if _FORK_SENSITIVE_PROXIES.get(id(control)) is control:
                    _FORK_SENSITIVE_PROXIES.pop(id(control), None)
        control.mark_complete()
        with self._lock:
            if self._inflight_launches.get(id(control)) is control:
                self._inflight_launches.pop(id(control), None)

    def _reconcile_launch_controls(
        self,
        controls: tuple[_ComputerSupervisorInFlightLaunchControl, ...],
    ) -> None:
        for control in controls:
            if not control.cancellation_requested():
                continue
            try:
                self._complete_launch_control(control)
            except BaseException:
                continue

    def _prune_terminal_notified_proxies(self) -> None:
        with self._lock:
            for proxy_id, proxy in tuple(self._proxies.items()):
                if (
                    proxy._cleanup_complete.is_set()
                    and proxy._close_notification_state == "complete"
                ):
                    self._proxies.pop(proxy_id, None)

    def _forget_proxy(self, proxy: ComputerProviderSupervisorProxy) -> None:
        with self._lock:
            if self._proxies.get(id(proxy)) is proxy:
                self._proxies.pop(id(proxy), None)
            for lease_id, lease in tuple(self._leases.items()):
                if lease._owns_proxy(proxy):
                    self._leases.pop(lease_id, None)

    def _register_lease(
        self,
        proxy: ComputerProviderSupervisorProxy,
        lease: ComputerProviderSupervisorLease,
    ) -> None:
        with self._lock:
            if self._closed or self._proxies.get(id(proxy)) is not proxy:
                raise ComputerProviderSupervisorUnavailableError from None
            self._leases[id(lease)] = lease

    def __enter__(self) -> ComputerProviderSupervisorManager:
        return self

    def __exit__(self, exception_type: object, exception: object, traceback: object) -> bool:
        del exception_type, exception, traceback
        self.close()
        return False

    def __repr__(self) -> str:
        return "<Computer provider supervisor manager redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer provider supervisor managers are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer provider supervisor managers are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer provider supervisor managers are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer provider supervisor managers are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer provider supervisor managers are process-local.")


@final
class ComputerProviderSupervisorProxy:
    """Readiness-only identity for one exact clean worker generation."""

    __slots__ = (
        "_cleanup_complete",
        "_close_notification_lock",
        "_close_notification_state",
        "_close_requested",
        "_control",
        "_creator_pid",
        "_custody",
        "_identity",
        "_liveness_writer",
        "_lock",
        "_on_closed",
        "_on_frozen",
        "_specification",
        "_state",
    )

    def __init__(self) -> None:
        raise TypeError("computer provider supervisor proxies must be host-created.")

    def freeze_for_operation(
        self,
        operation_id: str,
    ) -> ComputerProviderSupervisorLease:
        """Atomically bind this live generation to one operation before T1."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerProviderSupervisorUnavailableError from None
        operation_id = _require_canonical_uuid(operation_id)
        with self._lock:
            process_alive = False
            with suppress(BaseException):
                process_alive = self._custody.observe_nohang().is_observed_alive
            if self._state != "ready" or not process_alive:
                raise ComputerProviderSupervisorUnavailableError from None
            object.__setattr__(self, "_state", "frozen")
        lease = _new_operation_lease(proxy=self, operation_id=operation_id)
        registration_failed = False
        try:
            self._on_frozen(self, lease)
        except BaseException:
            registration_failed = True
        if registration_failed:
            lease.close()
            raise ComputerProviderSupervisorUnavailableError from None
        return lease

    def _invoke_frozen(
        self,
        lease: ComputerProviderSupervisorLease,
        *,
        operation_id: str,
        request: ComputerExecutionRequest,
        deadline_monotonic_ns: int,
        limits: ComputerExecutionLimits,
    ) -> ComputerExecutionResponse:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise RuntimeError("frozen computer provider worker is unavailable.")
        with self._lock:
            process_alive = False
            with suppress(BaseException):
                process_alive = self._custody.observe_nohang().is_observed_alive
            if self._state != "frozen" or not process_alive or not lease._owns_proxy(self):
                raise RuntimeError("frozen computer provider worker is unavailable.")
            object.__setattr__(self, "_state", "dispatched")
        body = _execution_request_body(
            identity=self._identity,
            operation_id=operation_id,
            request=request,
            deadline_monotonic_ns=deadline_monotonic_ns,
            limits=limits,
        )
        response_transport_deadline = _response_transport_deadline(deadline_monotonic_ns)
        response: ComputerExecutionResponse | None = None
        response_body: dict[str, Any] | None = None
        exchange_failed = False
        try:
            _send_envelope(
                self._control,
                kind=_EXECUTION_REQUEST_FRAME_KIND,
                body=body,
                maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
                deadline_monotonic_ns=deadline_monotonic_ns,
                cancellation_requested=self._close_requested.is_set,
            )
            response_body = _receive_envelope(
                self._control,
                expected_kind=_EXECUTION_RESPONSE_FRAME_KIND,
                maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
                deadline_monotonic_ns=response_transport_deadline,
                cancellation_requested=self._close_requested.is_set,
            )
            response = _parse_execution_response_body(
                response_body,
                expected_identity=self._identity,
                expected_operation_id=operation_id,
                limits=limits,
            )
        except BaseException:
            exchange_failed = True
        clean_exit = False
        if not exchange_failed and response is not None:
            clean_exit = self._verify_clean_response_completion()
        else:
            self._close_process()
        body = None
        response_body = None
        if exchange_failed or response is None or not clean_exit:
            response = None
            raise RuntimeError("computer provider worker outcome is uncertain.")
        return response

    def close(self) -> None:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return
        with suppress(BaseException):
            self._close_process()

    def _close_process(self) -> bool:
        with suppress(BaseException):
            self._request_close()
        try:
            try:
                _bounded_reap_exact_process(self._custody)
            except BaseException:
                with suppress(BaseException):
                    _force_reap_exact_process(self._custody)
        finally:
            with suppress(BaseException):
                self._finish_close()
        return self._custody.snapshot().was_host_reaped

    def _request_close(self) -> None:
        with _FORK_REGISTRY_LOCK:
            self._request_close_with_fork_gate_held()

    def _fence_invocation_admission(self) -> None:
        with self._lock:
            self._close_requested.set()
            object.__setattr__(self, "_state", "closed")

    def _request_close_with_fork_gate_held(self) -> None:
        with self._lock:
            self._close_requested.set()
            object.__setattr__(self, "_state", "closed")
            liveness_writer = self._liveness_writer
            control = self._control
        with suppress(BaseException):
            _close_socket_endpoint(liveness_writer)
        with suppress(BaseException):
            _close_socket_endpoint(control)

    def _verify_clean_response_completion(self) -> bool:
        with self._lock:
            if self._state != "dispatched" or self._close_requested.is_set():
                return False
            object.__setattr__(self, "_state", "verifying_response")
        clean = False
        completion_failed = False
        try:
            clean = _wait_for_exact_clean_exit(
                self._custody,
                cancellation_requested=self._close_requested.is_set,
                timeout_seconds=_WORKER_GRACEFUL_EXIT_SECONDS,
            )
            if clean:
                clean = _require_exact_control_eof(
                    self._control,
                    cancellation_requested=self._close_requested.is_set,
                )
        except BaseException:
            completion_failed = True
            clean = False
        finally:
            try:
                self._request_close()
            except BaseException:
                completion_failed = True
                clean = False
            try:
                if not self._custody.snapshot().is_terminal:
                    _force_reap_exact_process(self._custody)
            except BaseException:
                completion_failed = True
                clean = False
            try:
                if not self._finish_close():
                    completion_failed = True
                    clean = False
            except BaseException:
                completion_failed = True
                clean = False
        return clean and not completion_failed

    def _finish_close(self) -> bool:
        with _FORK_REGISTRY_LOCK:
            terminal, should_notify = self._finish_close_with_fork_gate_held()
        if not terminal:
            return False
        if should_notify:
            self._deliver_close_notification()
        with self._lock:
            return self._close_notification_state == "complete"

    def _finish_close_with_fork_gate_held(self) -> tuple[bool, bool]:
        if (
            not self._custody.snapshot().is_terminal
            or self._control.fileno() >= 0
            or self._liveness_writer.fileno() >= 0
        ):
            return False, False
        should_notify = False
        with self._lock:
            if not self._cleanup_complete.is_set():
                self._cleanup_complete.set()
            should_notify = self._close_notification_state == "pending"
        if _FORK_SENSITIVE_PROXIES.get(id(self)) is self:
            _FORK_SENSITIVE_PROXIES.pop(id(self), None)
        return True, should_notify

    def _deliver_close_notification(self) -> bool:
        with self._close_notification_lock:
            with self._lock:
                if self._close_notification_state == "complete":
                    return True
            try:
                self._on_closed(self)
            except BaseException:
                return False
            with self._lock:
                object.__setattr__(self, "_close_notification_state", "complete")
            return True

    def _claim_readiness_restart(self) -> _ComputerSupervisorLaunchSpecification:
        """Atomically consume readiness so an operation freeze cannot interleave."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            raise ComputerProviderSupervisorUnavailableError from None
        with self._lock:
            if self._state != "ready":
                raise ComputerProviderSupervisorUnavailableError from None
            object.__setattr__(self, "_state", "restarting")
            return self._specification

    def _matches_ready_specification(
        self,
        specification: _ComputerSupervisorLaunchSpecification,
    ) -> bool:
        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        with self._lock:
            process_alive = False
            with suppress(BaseException):
                process_alive = self._custody.observe_nohang().is_observed_alive
            return (
                self._state == "ready"
                and process_alive
                and _launch_specification_identity(self._specification)
                == _launch_specification_identity(specification)
            )

    def _launch_nonce_for_recognition(self) -> str:
        return self._identity.launch_nonce

    def _is_creator_process(self) -> bool:
        return self._creator_pid == _CURRENT_PROCESS_ID()

    def _invalidate_after_fork_without_locks(self) -> None:
        control = object.__getattribute__(self, "_control")
        liveness_writer = object.__getattribute__(self, "_liveness_writer")
        custody = object.__getattribute__(self, "_custody")
        object.__setattr__(self, "_state", "fork_invalid")
        with suppress(BaseException):
            control.close()
        with suppress(BaseException):
            liveness_writer.close()
        with suppress(BaseException):
            custody.invalidate_after_fork_without_locks()

    def __repr__(self) -> str:
        return "<Computer provider supervisor proxy redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer provider supervisor proxies are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer provider supervisor proxies are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer provider supervisor proxies are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer provider supervisor proxies are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer provider supervisor proxies are process-local.")


@final
class ComputerProviderSupervisorLease:
    """One exact operation/generation frozen before T1 and consumed once."""

    __slots__ = ("_lock", "_operation_id", "_proxy", "_state")

    def __init__(self) -> None:
        raise TypeError("computer provider supervisor leases must be host-created.")

    def invoke(
        self,
        *,
        request: ComputerExecutionRequest,
        deadline_monotonic_ns: int,
        limits: ComputerExecutionLimits,
    ) -> ComputerExecutionResponse:
        if not self._proxy._is_creator_process():
            self._proxy._invalidate_after_fork_without_locks()
            object.__setattr__(self, "_state", "consumed")
            raise ComputerProviderSupervisorOutcomeUnknownError from None
        with self._lock:
            if self._state != "frozen":
                raise ComputerProviderSupervisorOutcomeUnknownError from None
            object.__setattr__(self, "_state", "consumed")

        response: ComputerExecutionResponse | None = None
        invocation_failed = False
        request_snapshot: ComputerExecutionRequest | None = None
        limits_snapshot: ComputerExecutionLimits | None = None
        try:
            request_snapshot = _snapshot_request(request)
            limits_snapshot = _snapshot_limits(limits)
            _require_request_matches_specification(
                request=request_snapshot,
                limits=limits_snapshot,
                deadline_monotonic_ns=deadline_monotonic_ns,
                specification=self._proxy._specification,
            )
            response = self._proxy._invoke_frozen(
                self,
                operation_id=self._operation_id,
                request=request_snapshot,
                deadline_monotonic_ns=deadline_monotonic_ns,
                limits=limits_snapshot,
            )
        except BaseException:
            invocation_failed = True
        finally:
            request = None  # type: ignore[assignment]
            request_snapshot = None
            limits = None  # type: ignore[assignment]
            limits_snapshot = None
            deadline_monotonic_ns = 0
            if invocation_failed:
                response = None
                with suppress(BaseException):
                    self._proxy.close()
        if invocation_failed or response is None:
            raise ComputerProviderSupervisorOutcomeUnknownError from None
        return response

    __call__ = invoke

    def close(self) -> None:
        """Close an uninvoked lease only on a caller-proven pre-T1 rollback."""

        if not self._proxy._is_creator_process():
            self._proxy._invalidate_after_fork_without_locks()
            object.__setattr__(self, "_state", "closed")
            return
        with self._lock:
            if self._state == "closed":
                return
            object.__setattr__(self, "_state", "closed")
        self._proxy.close()

    def _fence_invocation_admission(self) -> None:
        with self._lock:
            if self._state == "frozen":
                object.__setattr__(self, "_state", "closed")

    def _owns_proxy(self, proxy: ComputerProviderSupervisorProxy) -> bool:
        return self._proxy is proxy

    def _matches_frozen_specification(
        self,
        specification: _ComputerSupervisorLaunchSpecification,
        *,
        operation_id: str,
    ) -> bool:
        if not self._proxy._is_creator_process():
            self._proxy._invalidate_after_fork_without_locks()
            return False
        with self._lock, self._proxy._lock:
            process_alive = False
            with suppress(BaseException):
                process_alive = self._proxy._custody.observe_nohang().is_observed_alive
            return (
                self._state == "frozen"
                and self._operation_id == operation_id
                and self._proxy._state == "frozen"
                and process_alive
                and _launch_specification_identity(self._proxy._specification)
                == _launch_specification_identity(specification)
            )

    def _launch_nonce_for_recognition(self) -> str:
        return self._proxy._identity.launch_nonce

    def __repr__(self) -> str:
        return "<Computer provider supervisor operation lease redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer provider supervisor leases are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer provider supervisor leases are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer provider supervisor leases are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer provider supervisor leases are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer provider supervisor leases are process-local.")


def _new_operation_lease(
    *,
    proxy: ComputerProviderSupervisorProxy,
    operation_id: str,
) -> ComputerProviderSupervisorLease:
    lease = object.__new__(ComputerProviderSupervisorLease)
    object.__setattr__(lease, "_lock", threading.RLock())
    object.__setattr__(lease, "_operation_id", operation_id)
    object.__setattr__(lease, "_proxy", proxy)
    object.__setattr__(lease, "_state", "frozen")
    return lease


def _launch_worker(
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    on_closed: Any,
    on_frozen: Any,
) -> ComputerProviderSupervisorProxy:
    if type(launch_control) is not _ComputerSupervisorInFlightLaunchControl:
        raise ComputerProviderSupervisorUnavailableError from None
    with _FORK_REGISTRY_LOCK:
        return _launch_worker_with_fork_gate_held(
            specification,
            launch_control=launch_control,
            on_closed=on_closed,
            on_frozen=on_frozen,
        )


def _launch_worker_with_fork_gate_held(
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    on_closed: Any,
    on_frozen: Any,
) -> ComputerProviderSupervisorProxy:
    """Launch and register while the caller holds the process-fork gate."""
    if os.name != "posix":
        raise ComputerProviderSupervisorUnavailableError from None
    parent_control: socket.socket | None = None
    child_control: socket.socket | None = None
    parent_liveness: socket.socket | None = None
    child_liveness: socket.socket | None = None
    process: subprocess.Popen[bytes] | None = None
    custody: _ExactChildCustody | None = None
    identity: _ComputerSupervisorHandshakeIdentity | None = None
    proxy: ComputerProviderSupervisorProxy | None = None
    launch_failed = False
    try:
        if type(launch_control) is not _ComputerSupervisorInFlightLaunchControl:
            raise ValueError("computer supervisor launch was cancelled.")
        _FORK_SENSITIVE_PROXIES[id(launch_control)] = launch_control
        custody = _ExactChildCustody()
        if not launch_control.attach_exact_custody(custody):
            raise ValueError("computer supervisor launch was cancelled.")
        parent_control, child_control = socket.socketpair()
        parent_liveness, child_liveness = socket.socketpair()
        os.set_inheritable(parent_control.fileno(), False)
        os.set_inheritable(child_control.fileno(), False)
        os.set_inheritable(parent_liveness.fileno(), False)
        os.set_inheritable(child_liveness.fileno(), False)
        if not launch_control.attach_parent_endpoints(parent_control, parent_liveness):
            raise ValueError("computer supervisor launch was cancelled.")
        process = _spawn_and_adopt_exact_process(
            launch_control=launch_control,
            custody=custody,
            arguments=(
                sys.executable,
                "-I",
                "-m",
                _WORKER_MODULE,
                str(child_control.fileno()),
                str(child_liveness.fileno()),
                str(_CURRENT_PROCESS_ID()),
            ),
            passed_descriptors=(child_control.fileno(), child_liveness.fileno()),
        )
        process = None
        child_control.close()
        child_control = None
        child_liveness.close()
        child_liveness = None
        proxy = _new_launching_supervisor_proxy(
            specification=specification,
            launch_control=launch_control,
            on_closed=on_closed,
            on_frozen=on_frozen,
        )
        handshake_deadline = time.monotonic_ns() + _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS
        _send_launch(
            proxy._control,
            specification,
            deadline_monotonic_ns=handshake_deadline,
            cancellation_requested=launch_control.cancellation_requested,
        )
        actual_identity = _receive_computer_supervisor_handshake(
            proxy._control,
            deadline_monotonic_ns=handshake_deadline,
            cancellation_requested=launch_control.cancellation_requested,
        )
        expected_identity = _handshake_identity_for_specification(
            specification,
            worker_generation_id=actual_identity.worker_generation_id,
        )
        _require_expected_computer_supervisor_handshake(
            actual_identity,
            expected_identity,
        )
        declaration = _receive_ready(
            proxy._control,
            expected_identity=actual_identity,
            deadline_monotonic_ns=handshake_deadline,
            cancellation_requested=launch_control.cancellation_requested,
        )
        if (
            declaration != specification.declaration
            or not custody.observe_nohang().is_observed_alive
            or launch_control.cancellation_requested()
        ):
            raise ValueError("computer supervisor declaration drifted.")
        identity = actual_identity
        with proxy._lock:
            if proxy._state != "launching" or launch_control.cancellation_requested():
                raise ValueError("computer supervisor launch was cancelled.")
            object.__setattr__(proxy, "_identity", identity)
            object.__setattr__(proxy, "_state", "ready")
    except BaseException:
        launch_failed = True
    if proxy is None:
        with suppress(BaseException):
            proxy = launch_control.snapshot_proxy()
    if custody is None:
        with suppress(BaseException):
            custody = launch_control.snapshot_custody()
    if process is not None:
        with suppress(BaseException):
            launch_control.retain_spawned_process(process)
    if custody is not None:
        with suppress(BaseException):
            launch_control.resolve_exact_custody_after_launch()
    if launch_failed or proxy is None or custody is None or identity is None:
        if child_control is not None:
            with suppress(BaseException):
                child_control.close()
        if child_liveness is not None:
            with suppress(BaseException):
                child_liveness.close()
        with suppress(BaseException):
            launch_control.request_parent_endpoint_close()
        if parent_control is not None:
            with suppress(BaseException):
                parent_control.close()
        if parent_liveness is not None:
            with suppress(BaseException):
                parent_liveness.close()
        if proxy is not None:
            with suppress(BaseException):
                proxy._request_close_with_fork_gate_held()
            try:
                _bounded_reap_exact_process(proxy._custody)
            except BaseException:
                with suppress(BaseException):
                    _force_reap_exact_process(proxy._custody)
            terminal = False
            should_notify = False
            with suppress(BaseException):
                terminal, should_notify = proxy._finish_close_with_fork_gate_held()
            if terminal and should_notify:
                with proxy._lock:
                    if proxy._close_notification_state == "pending":
                        object.__setattr__(
                            proxy,
                            "_close_notification_state",
                            "complete",
                        )
        elif custody is not None:
            try:
                _bounded_reap_exact_process(custody)
            except BaseException:
                with suppress(BaseException):
                    _force_reap_exact_process(custody)
        raise ComputerProviderSupervisorUnavailableError from None
    return proxy


def _spawn_and_adopt_exact_process(
    *,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    custody: _ExactChildCustody,
    arguments: tuple[str, ...],
    passed_descriptors: tuple[int, int],
) -> subprocess.Popen[bytes]:
    """Publish exact custody before an interruptible launch caller may continue."""

    abort_spawn = threading.Event()
    complete = threading.Event()
    release_spawn = threading.Event()
    outcomes: list[tuple[str, object]] = []

    def acquire() -> None:
        try:
            release_spawn.wait()
            if abort_spawn.is_set():
                outcomes.append(("aborted", None))
                return
            process = subprocess.Popen(
                arguments,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                pass_fds=passed_descriptors,
                env={"LANG": "C", "LC_ALL": "C"},
                restore_signals=True,
                start_new_session=True,
            )
            launch_control.retain_spawned_process(process)
            custody.adopt_exact_process(process)
            outcomes.append(("acquired", process))
        except BaseException as exception:
            outcomes.append(("failed", exception))
        finally:
            complete.set()

    acquisition_thread = threading.Thread(
        target=acquire,
        name="branespace-computer-supervisor-spawn",
        daemon=True,
    )
    interrupted = False
    try:
        acquisition_thread.start()
    except BaseException as exception:
        abort_spawn.set()
        release_spawn.set()
        raise RuntimeError("computer supervisor exact child acquisition failed.") from exception
    while True:
        try:
            release_spawn.set()
            if complete.is_set():
                break
            complete.wait(_WORKER_POLL_SECONDS)
        except BaseException:
            interrupted = True
    if interrupted:
        raise RuntimeError("computer supervisor exact child acquisition was interrupted.")
    if len(outcomes) != 1 or outcomes[0][0] != "acquired":
        raise RuntimeError("computer supervisor exact child acquisition failed.")
    process = outcomes[0][1]
    if not hasattr(process, "pid"):
        raise RuntimeError("computer supervisor exact child acquisition failed.")
    return process


def _new_launching_supervisor_proxy(
    *,
    specification: _ComputerSupervisorLaunchSpecification,
    launch_control: _ComputerSupervisorInFlightLaunchControl,
    on_closed: Any,
    on_frozen: Any,
) -> ComputerProviderSupervisorProxy:
    control, liveness_writer = launch_control.snapshot_parent_endpoints()
    custody = launch_control.snapshot_custody()
    if custody is None:
        raise RuntimeError("computer supervisor launch custody is unavailable.")
    proxy = object.__new__(ComputerProviderSupervisorProxy)
    object.__setattr__(proxy, "_cleanup_complete", threading.Event())
    object.__setattr__(proxy, "_close_notification_lock", threading.Lock())
    object.__setattr__(proxy, "_close_notification_state", "pending")
    object.__setattr__(proxy, "_close_requested", threading.Event())
    object.__setattr__(proxy, "_control", control)
    object.__setattr__(proxy, "_creator_pid", _CURRENT_PROCESS_ID())
    object.__setattr__(proxy, "_custody", custody)
    object.__setattr__(proxy, "_identity", None)
    object.__setattr__(proxy, "_liveness_writer", liveness_writer)
    object.__setattr__(proxy, "_lock", threading.RLock())
    object.__setattr__(proxy, "_on_closed", on_closed)
    object.__setattr__(proxy, "_on_frozen", on_frozen)
    object.__setattr__(proxy, "_specification", specification)
    object.__setattr__(proxy, "_state", "launching")
    accepted = launch_control.attach_exact_proxy(proxy)
    _FORK_SENSITIVE_PROXIES[id(proxy)] = proxy
    if not accepted:
        raise ValueError("computer supervisor launch was cancelled.")
    return proxy


def _seal_launch_specification(
    *,
    app_home: Path,
    recipe: ComputerSupervisorLaunchRecipe,
    mounted_resource: ComputerResourceMountedSeal,
    binding: ComputerExecutionBinding,
    declaration: ComputerResourceDescriptorDeclaration,
    launch_nonce: str,
) -> _ComputerSupervisorLaunchSpecification:
    exact_recipe = rematerialize_computer_supervisor_launch_recipe(recipe)
    revalidate_computer_execution_binding_against_mounted_resource(
        binding,
        mounted_resource=mounted_resource,
        declaration=declaration,
    )
    exact_binding = parse_computer_execution_binding(binding.payload)
    revalidate_computer_resource_descriptor_declaration(declaration)
    exact_declaration = parse_computer_resource_descriptor_declaration(declaration.payload)
    launch_nonce = _require_canonical_uuid(launch_nonce)
    if (
        exact_binding.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME
        or exact_recipe.capability_name != exact_binding.capability_name
        or exact_recipe.provider_id != exact_binding.provider_id
        or exact_recipe.provider_plugin_id != exact_binding.provider_plugin_id
        or exact_recipe.activated_manifest_digest != exact_binding.activated_manifest_digest
        or exact_recipe.runtime_artifact_revision != exact_binding.runtime_artifact_revision
        or exact_recipe.contract_sidecar_identity
        != (
            exact_binding.runtime_sidecar_steward_plugin_id,
            exact_binding.runtime_sidecar_contract_id,
            exact_binding.runtime_sidecar_contract_digest,
        )
        or exact_recipe.contract_sidecar_identity
        != (
            exact_binding.contract_steward_plugin_id,
            exact_binding.contract_id,
            exact_binding.contract_digest,
        )
    ):
        raise ValueError("computer supervisor launch identity does not match its binding.")
    return _ComputerSupervisorLaunchSpecification(
        app_home=_require_absolute_app_home(app_home),
        recipe=exact_recipe,
        mounted_resource=mounted_resource,
        binding=exact_binding,
        declaration=exact_declaration,
        launch_nonce=launch_nonce,
    )


def _launch_body(specification: _ComputerSupervisorLaunchSpecification) -> dict[str, Any]:
    recipe = specification.recipe
    binding = specification.binding
    return {
        "activated_manifest_digest": recipe.activated_manifest_digest,
        "app_home": str(specification.app_home),
        "binding_digest": binding.binding_digest,
        "capability_name": recipe.capability_name,
        "contract_digest": recipe.contract_digest,
        "contract_id": recipe.contract_id,
        "launch_nonce": specification.launch_nonce,
        "provider_id": recipe.provider_id,
        "provider_plugin_id": recipe.provider_plugin_id,
        "resource_descriptor_revision": binding.resource_descriptor_revision,
        "runtime_artifact_paths": list(recipe.runtime_artifact_paths),
        "runtime_artifact_revision": recipe.runtime_artifact_revision,
        "runtime_entrypoint": recipe.runtime_entrypoint,
        "steward_plugin_id": recipe.steward_plugin_id,
    }


def _send_launch(
    stream: socket.socket,
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    deadline_monotonic_ns: int,
    cancellation_requested: Callable[[], bool] | None = None,
) -> None:
    _send_envelope(
        stream,
        kind=_LAUNCH_FRAME_KIND,
        body=_launch_body(specification),
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
        cancellation_requested=cancellation_requested,
    )


def _receive_worker_launch(
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int,
) -> _ComputerSupervisorWorkerLaunch:
    body = _receive_envelope(
        stream,
        expected_kind=_LAUNCH_FRAME_KIND,
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    )
    _require_exact_fields(body, _LAUNCH_FIELDS)
    app_home = _require_absolute_app_home_text(body["app_home"])
    runtime_paths = body["runtime_artifact_paths"]
    if type(runtime_paths) is not list or any(type(path) is not str for path in runtime_paths):
        raise ValueError("computer supervisor launch artifact paths are malformed.")
    recipe = ComputerSupervisorLaunchRecipe(
        provider_id=body["provider_id"],
        provider_plugin_id=body["provider_plugin_id"],
        capability_name=body["capability_name"],
        activated_manifest_digest=body["activated_manifest_digest"],
        runtime_artifact_revision=body["runtime_artifact_revision"],
        runtime_artifact_paths=tuple(runtime_paths),
        runtime_entrypoint=_require_bounded_text(
            body["runtime_entrypoint"],
            maximum_utf8_bytes=_MAX_ENTRYPOINT_UTF8_BYTES,
        ),
        steward_plugin_id=body["steward_plugin_id"],
        contract_id=body["contract_id"],
        contract_digest=body["contract_digest"],
    )
    placeholder = _ComputerSupervisorHandshakeIdentity(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        capability_name=recipe.capability_name,
        activated_manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
        contract_steward_plugin_id=recipe.steward_plugin_id,
        contract_id=recipe.contract_id,
        contract_digest=recipe.contract_digest,
        resource_descriptor_revision=body["resource_descriptor_revision"],
        binding_digest=body["binding_digest"],
        launch_nonce=body["launch_nonce"],
        worker_generation_id="00000000-0000-4000-8000-000000000000",
    )
    return _ComputerSupervisorWorkerLaunch(
        app_home=app_home,
        recipe=recipe,
        resource_descriptor_revision=placeholder.resource_descriptor_revision,
        binding_digest=placeholder.binding_digest,
        launch_nonce=placeholder.launch_nonce,
    )


def _handshake_identity_for_worker_launch(
    launch: _ComputerSupervisorWorkerLaunch,
    *,
    worker_generation_id: str,
) -> _ComputerSupervisorHandshakeIdentity:
    recipe = launch.recipe
    return _ComputerSupervisorHandshakeIdentity(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        capability_name=recipe.capability_name,
        activated_manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
        contract_steward_plugin_id=recipe.steward_plugin_id,
        contract_id=recipe.contract_id,
        contract_digest=recipe.contract_digest,
        resource_descriptor_revision=launch.resource_descriptor_revision,
        binding_digest=launch.binding_digest,
        launch_nonce=launch.launch_nonce,
        worker_generation_id=worker_generation_id,
    )


def _handshake_identity_for_specification(
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    worker_generation_id: str,
) -> _ComputerSupervisorHandshakeIdentity:
    return _handshake_identity_for_worker_launch(
        _ComputerSupervisorWorkerLaunch(
            app_home=specification.app_home,
            recipe=specification.recipe,
            resource_descriptor_revision=specification.binding.resource_descriptor_revision,
            binding_digest=specification.binding.binding_digest,
            launch_nonce=specification.launch_nonce,
        ),
        worker_generation_id=worker_generation_id,
    )


def _ready_body(
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    declaration: ComputerResourceDescriptorDeclaration,
) -> dict[str, Any]:
    declaration = parse_computer_resource_descriptor_declaration(declaration.payload)
    return {
        "declaration": to_json_compatible(declaration.payload),
        "launch_nonce": identity.launch_nonce,
        "worker_generation_id": identity.worker_generation_id,
    }


def _send_ready(
    stream: socket.socket,
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    declaration: ComputerResourceDescriptorDeclaration,
    deadline_monotonic_ns: int,
) -> None:
    _send_envelope(
        stream,
        kind=_READY_FRAME_KIND,
        body=_ready_body(identity=identity, declaration=declaration),
        maximum_frame_bytes=_READY_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    )


def _receive_ready(
    stream: socket.socket,
    *,
    expected_identity: _ComputerSupervisorHandshakeIdentity,
    deadline_monotonic_ns: int,
    cancellation_requested: Callable[[], bool] | None = None,
) -> ComputerResourceDescriptorDeclaration:
    body = _receive_envelope(
        stream,
        expected_kind=_READY_FRAME_KIND,
        maximum_frame_bytes=_READY_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
        cancellation_requested=cancellation_requested,
    )
    _require_exact_fields(body, _READY_FIELDS)
    if (
        body["launch_nonce"] != expected_identity.launch_nonce
        or body["worker_generation_id"] != expected_identity.worker_generation_id
    ):
        raise ValueError("computer supervisor ready identity drifted.")
    return parse_computer_resource_descriptor_declaration(body["declaration"])


def _execution_request_body(
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    operation_id: str,
    request: ComputerExecutionRequest,
    deadline_monotonic_ns: int,
    limits: ComputerExecutionLimits,
) -> dict[str, Any]:
    return {
        "binding_digest": identity.binding_digest,
        "contract_id": identity.contract_id,
        "deadline_monotonic_ns": deadline_monotonic_ns,
        "launch_nonce": identity.launch_nonce,
        "limits": to_json_compatible(limits.payload),
        "operation_id": operation_id,
        "request": to_json_compatible(request.payload),
        "worker_generation_id": identity.worker_generation_id,
    }


def _receive_execution_request(
    stream: socket.socket,
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    expected_limits: ComputerExecutionLimits,
    deadline_monotonic_ns: int,
) -> tuple[str, ComputerExecutionRequest, int, ComputerExecutionLimits]:
    body = _receive_envelope(
        stream,
        expected_kind=_EXECUTION_REQUEST_FRAME_KIND,
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )
    _require_exact_fields(body, _EXECUTION_REQUEST_FIELDS)
    if (
        body["binding_digest"] != identity.binding_digest
        or body["contract_id"] != identity.contract_id
        or body["launch_nonce"] != identity.launch_nonce
        or body["worker_generation_id"] != identity.worker_generation_id
    ):
        raise ValueError("computer supervisor execution identity drifted.")
    operation_id = _require_canonical_uuid(body["operation_id"])
    limits = parse_computer_execution_limits(body["limits"])
    if limits != expected_limits:
        raise ValueError("computer supervisor execution limits drifted.")
    request = ComputerExecutionRequest.from_payload(
        body["request"],
        contract_id=identity.contract_id,
    )
    deadline = _require_live_operation_deadline(
        body["deadline_monotonic_ns"],
        limits=limits,
    )
    _validate_request_against_limits(request, limits=limits)
    return operation_id, request, deadline, limits


def _execution_response_body(
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    operation_id: str,
    response: ComputerExecutionResponse,
) -> dict[str, Any]:
    return {
        "binding_digest": identity.binding_digest,
        "contract_id": identity.contract_id,
        "launch_nonce": identity.launch_nonce,
        "operation_id": operation_id,
        "response": to_json_compatible(response.payload),
        "worker_generation_id": identity.worker_generation_id,
    }


def _send_execution_response(
    stream: socket.socket,
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    operation_id: str,
    response: ComputerExecutionResponse,
    limits: ComputerExecutionLimits,
    deadline_monotonic_ns: int,
) -> None:
    response = _snapshot_response(response, contract_id=identity.contract_id)
    _validate_response_against_limits(response, limits=limits)
    _send_envelope(
        stream,
        kind=_EXECUTION_RESPONSE_FRAME_KIND,
        body=_execution_response_body(
            identity=identity,
            operation_id=operation_id,
            response=response,
        ),
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _parse_execution_response_body(
    body: object,
    *,
    expected_identity: _ComputerSupervisorHandshakeIdentity,
    expected_operation_id: str,
    limits: ComputerExecutionLimits,
) -> ComputerExecutionResponse:
    if type(body) is not dict:
        raise ValueError("computer supervisor response frame is malformed.")
    _require_exact_fields(body, _EXECUTION_RESPONSE_FIELDS)
    if (
        body["binding_digest"] != expected_identity.binding_digest
        or body["contract_id"] != expected_identity.contract_id
        or body["launch_nonce"] != expected_identity.launch_nonce
        or body["operation_id"] != expected_operation_id
        or body["worker_generation_id"] != expected_identity.worker_generation_id
    ):
        raise ValueError("computer supervisor response identity drifted.")
    response = ComputerExecutionResponse.from_payload(
        body["response"],
        contract_id=expected_identity.contract_id,
    )
    _validate_response_against_limits(response, limits=limits)
    return response


def _require_request_matches_specification(
    *,
    request: ComputerExecutionRequest,
    limits: ComputerExecutionLimits,
    deadline_monotonic_ns: int,
    specification: _ComputerSupervisorLaunchSpecification,
) -> None:
    if (
        request.contract_id != specification.recipe.contract_id
        or limits != specification.declaration.limits
    ):
        raise ValueError("computer supervisor execution does not match its sealed identity.")
    _require_live_operation_deadline(deadline_monotonic_ns, limits=limits)
    _validate_request_against_limits(request, limits=limits)


def _validate_request_against_limits(
    request: ComputerExecutionRequest,
    *,
    limits: ComputerExecutionLimits,
) -> None:
    arguments = request.arguments
    argument_sizes = tuple(len(argument.encode("utf-8")) for argument in arguments)
    if (
        len(arguments) > limits.argument_count
        or any(size > limits.argument_bytes for size in argument_sizes)
        or sum(argument_sizes) > limits.aggregate_argument_bytes
    ):
        raise ValueError("computer execution request exceeds sealed argument limits.")
    if request.contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        if limits.command_line_limit is None:
            raise ValueError("Windows computer execution requires a command-line limit.")
        render_windows_msvcrt_command_line(
            request,
            maximum_utf16_code_units=limits.command_line_limit,
        )


def _validate_response_against_limits(
    response: ComputerExecutionResponse,
    *,
    limits: ComputerExecutionLimits,
) -> None:
    payload = response.payload
    stdout = payload.get("stdout")
    stderr = payload.get("stderr")
    if stdout is not None and stdout["byte_count"] > limits.stdout_bytes:
        raise ValueError("computer execution response exceeds sealed stdout limit.")
    if stderr is not None and stderr["byte_count"] > limits.stderr_bytes:
        raise ValueError("computer execution response exceeds sealed stderr limit.")


def _snapshot_request(value: Any) -> ComputerExecutionRequest:
    if type(value) is not ComputerExecutionRequest:
        raise TypeError("computer supervisor request must be a ComputerExecutionRequest.")
    snapshot = ComputerExecutionRequest.from_payload(value.payload, contract_id=value.contract_id)
    if snapshot != value:
        raise ValueError("computer supervisor request is invalid.")
    return snapshot


def _snapshot_response(value: Any, *, contract_id: str) -> ComputerExecutionResponse:
    if type(value) is not ComputerExecutionResponse:
        raise TypeError("computer supervisor response must be a ComputerExecutionResponse.")
    snapshot = ComputerExecutionResponse.from_payload(value.payload, contract_id=contract_id)
    if snapshot != value:
        raise ValueError("computer supervisor response is invalid.")
    return snapshot


def _snapshot_limits(value: Any) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise TypeError("computer supervisor limits must be ComputerExecutionLimits.")
    snapshot = parse_computer_execution_limits(value.payload)
    if snapshot != value:
        raise ValueError("computer supervisor limits are invalid.")
    return snapshot


def _require_live_operation_deadline(
    value: object,
    *,
    limits: ComputerExecutionLimits,
) -> int:
    now = time.monotonic_ns()
    maximum_delta = limits.deadline_milliseconds * 1_000_000
    if (
        type(value) is not int
        or value <= now
        or value > _MAX_SIGNED_64_BIT_INTEGER
        or value - now > maximum_delta
    ):
        raise ValueError("computer supervisor operation deadline is unavailable.")
    return value


def _response_transport_deadline(operation_deadline_monotonic_ns: int) -> int:
    value = operation_deadline_monotonic_ns + _PROVIDER_MAX_CLEANUP_NS + _RESPONSE_IPC_MARGIN_NS
    if value > _MAX_SIGNED_64_BIT_INTEGER:
        raise ValueError("computer supervisor response transport deadline is unavailable.")
    return value


def _require_exact_fields(value: object, expected: frozenset[str]) -> None:
    if (
        type(value) is not dict
        or len(value) != len(expected)
        or any(type(key) is not str or key not in expected for key in value)
    ):
        raise ValueError("computer supervisor private frame is malformed.")


def _require_absolute_app_home(value: Path) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ValueError("computer supervisor app home must be an absolute Path.")
    return _require_absolute_app_home_text(str(value))


def _require_absolute_app_home_text(value: object) -> Path:
    text = _require_bounded_text(value, maximum_utf8_bytes=_MAX_APP_HOME_UTF8_BYTES)
    path = Path(text)
    if not path.is_absolute():
        raise ValueError("computer supervisor app home must be absolute.")
    return path


def _require_bounded_text(value: object, *, maximum_utf8_bytes: int) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or len(value.encode("utf-8")) > maximum_utf8_bytes
    ):
        raise ValueError("computer supervisor private text is malformed.")
    return value


def _require_canonical_uuid(value: object) -> str:
    parsed: UUID | None = None
    if type(value) is str:
        with suppress(ValueError, AttributeError):
            parsed = UUID(value)
    if parsed is None or parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("computer supervisor UUID is malformed.")
    return value


def _launch_specification_identity(
    specification: _ComputerSupervisorLaunchSpecification,
) -> tuple[Any, ...]:
    return (
        specification.app_home,
        specification.recipe.runtime_artifact_snapshot_identity,
        specification.recipe.provider_id,
        specification.recipe.capability_name,
        specification.recipe.activated_manifest_digest,
        specification.recipe.runtime_entrypoint,
        specification.recipe.contract_sidecar_identity,
        specification.mounted_resource,
        specification.binding.payload,
        specification.declaration.payload,
        specification.launch_nonce,
    )


def _launch_ownership_identity(
    specification: _ComputerSupervisorLaunchSpecification,
) -> tuple[Any, ...]:
    """Stable exact launch identity excluding only the per-generation nonce."""

    return _launch_specification_identity(specification)[:-1]


def _manager_close_timeout_seconds() -> float:
    return (
        _WORKER_GRACEFUL_EXIT_SECONDS
        + _WORKER_TERMINATE_SECONDS
        + _WORKER_KILL_SECONDS
        + _MANAGER_CLOSE_MARGIN_SECONDS
    )


def _unique_exact_proxies(
    values: tuple[ComputerProviderSupervisorProxy, ...],
) -> tuple[ComputerProviderSupervisorProxy, ...]:
    unique: dict[int, ComputerProviderSupervisorProxy] = {}
    for value in values:
        if type(value) is ComputerProviderSupervisorProxy:
            unique[id(value)] = value
    return tuple(unique.values())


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


def _bounded_reap_exact_proxy_group(
    proxies: tuple[ComputerProviderSupervisorProxy, ...],
    *,
    aggregate_deadline: float | None = None,
) -> None:
    """Reap all signalled children under one aggregate shutdown bound."""

    _bounded_reap_exact_custody_group(
        _unique_exact_custodies(tuple(proxy._custody for proxy in proxies)),
        aggregate_deadline=aggregate_deadline,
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


def _force_reap_exact_proxy_group(
    proxies: tuple[ComputerProviderSupervisorProxy, ...],
    *,
    aggregate_deadline: float,
) -> None:
    """Resume an interrupted group cleanup without repeating its grace phase."""

    _force_reap_exact_custody_group(
        _unique_exact_custodies(tuple(proxy._custody for proxy in proxies)),
        aggregate_deadline=aggregate_deadline,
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
