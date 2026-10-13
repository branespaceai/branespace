"""Process-local proxy, lease, and launch-control ownership."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import Any, NoReturn, final

from branespace.app.runtime.computer import process as _process
from branespace.app.runtime.computer.process import (
    _CURRENT_PROCESS_ID,
    _WORKER_GRACEFUL_EXIT_SECONDS,
    _bounded_reap_exact_custody_group,
    _bounded_reap_exact_process,
    _close_socket_endpoint,
    _ExactChildCustody,
    _ExactChildObservation,
    _force_reap_exact_custody_group,
    _force_reap_exact_process,
    _require_exact_control_eof,
    _unique_exact_custodies,
    _wait_for_exact_clean_exit,
)
from branespace.app.runtime.computer.protocol import (
    _EXECUTION_REQUEST_FRAME_KIND,
    _EXECUTION_RESPONSE_FRAME_KIND,
    _ComputerSupervisorLaunchSpecification,
    _execution_request_body,
    _launch_specification_identity,
    _parse_execution_response_body,
    _require_canonical_uuid,
    _require_request_matches_specification,
    _response_transport_deadline,
    _snapshot_limits,
)
from branespace.app.runtime.computer.wire import (
    _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
    _receive_envelope,
    _send_envelope,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    ComputerArtifactAcquisitionRequest,
    ComputerArtifactAcquisitionResponse,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)

_OPERATION_CANCELLATION_SIGNAL = (
    int(signal.SIGUSR1) if os.name == "posix" and hasattr(signal, "SIGUSR1") else None
)


class ComputerProviderSupervisorUnavailableError(RuntimeError):
    """The exact provider supervisor did not become or remain ready."""

    def __init__(self) -> None:
        super().__init__("computer provider supervisor is unavailable.")


class ComputerProviderSupervisorOutcomeUnknownError(RuntimeError):
    """Dispatch may have reached the provider and can never be retried here."""

    def __init__(self) -> None:
        super().__init__("computer provider execution outcome is unknown.")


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
            if os.name == "posix":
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

    def _request_operation_cancellation(
        self,
        lease: ComputerProviderSupervisorLease,
        *,
        operation_id: str,
    ) -> bool:
        """Best-effort signal one exact frozen or dispatched worker operation."""

        if not self._is_creator_process():
            self._invalidate_after_fork_without_locks()
            return False
        signal_number = _OPERATION_CANCELLATION_SIGNAL
        if type(signal_number) is not int and os.name != "nt":
            return False
        with self._lock:
            if (
                self._state not in {"frozen", "dispatched"}
                or self._close_requested.is_set()
                or not lease._owns_proxy(self)
                or lease._operation_id != operation_id
            ):
                return False
            try:
                if os.name == "nt":
                    observation = self._custody.observe_nohang()
                    if observation.is_observed_alive and self._liveness_writer.send(b"C") != 1:
                        return False
                else:
                    observation = self._custody.signal_exact(signal_number)
            except BaseException:
                return False
            return observation.is_observed_alive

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
        with _process._FORK_REGISTRY_LOCK:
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
        with _process._FORK_REGISTRY_LOCK:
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
        if _process._FORK_SENSITIVE_PROXIES.get(id(self)) is self:
            _process._FORK_SENSITIVE_PROXIES.pop(id(self), None)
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

    __slots__ = (
        "_cancellation_request_result",
        "_lock",
        "_operation_id",
        "_proxy",
        "_state",
    )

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
            limits_snapshot = _snapshot_limits(limits)
            request_snapshot = _require_request_matches_specification(
                request=request,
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

    def acquire_artifact(
        self,
        *,
        request: ComputerArtifactAcquisitionRequest,
        maximum_bytes: int,
        deadline_monotonic_ns: int,
        cancellation_requested: Callable[[], bool] | None = None,
    ) -> ComputerArtifactAcquisitionResponse:
        from .acquisition_protocol import invoke_acquisition

        return invoke_acquisition(
            self,
            request=request,
            maximum_bytes=maximum_bytes,
            deadline_monotonic_ns=deadline_monotonic_ns,
            cancellation_requested=cancellation_requested,
        )

    def request_cancellation(self, operation_id: str) -> bool:
        """Best-effort, idempotent cancellation of this exact operation only."""

        try:
            exact_operation_id = _require_canonical_uuid(operation_id)
        except TypeError, ValueError:
            return False
        if not self._proxy._is_creator_process():
            self._proxy._invalidate_after_fork_without_locks()
            object.__setattr__(self, "_state", "consumed")
            return False
        with self._lock:
            if exact_operation_id != self._operation_id:
                return False
            result = self._cancellation_request_result
            if type(result) is bool:
                return result
            if self._state not in {"frozen", "consumed"}:
                object.__setattr__(self, "_cancellation_request_result", False)
                return False
            result = self._proxy._request_operation_cancellation(
                self,
                operation_id=exact_operation_id,
            )
            object.__setattr__(self, "_cancellation_request_result", result is True)
            return result is True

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
    object.__setattr__(lease, "_cancellation_request_result", None)
    object.__setattr__(lease, "_lock", threading.RLock())
    object.__setattr__(lease, "_operation_id", operation_id)
    object.__setattr__(lease, "_proxy", proxy)
    object.__setattr__(lease, "_state", "frozen")
    return lease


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
    _process._FORK_SENSITIVE_PROXIES[id(proxy)] = proxy
    if not accepted:
        raise ValueError("computer supervisor launch was cancelled.")
    return proxy


def _unique_exact_proxies(
    values: tuple[ComputerProviderSupervisorProxy, ...],
) -> tuple[ComputerProviderSupervisorProxy, ...]:
    unique: dict[int, ComputerProviderSupervisorProxy] = {}
    for value in values:
        if type(value) is ComputerProviderSupervisorProxy:
            unique[id(value)] = value
    return tuple(unique.values())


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
