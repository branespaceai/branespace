"""Parent-owned clean-exec bootstrap session for one sequential agent worker."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, NoReturn, final
from uuid import uuid4

from branespace.app.runtime.agent_worker.diagnostics import report_host_failure
from branespace.app.runtime.agent_worker.evidence import (
    _EVIDENCE_CREATION_GUARD,
    _AgentRunSequentialWorkerCleanTerminationEvidence,
    _AgentRunSequentialWorkerLaunchCleanupEvidence,
    _AgentRunSequentialWorkerProcessTermination,
    _AgentRunSequentialWorkerTerminationEvidence,
    _launch_cleanup_evidence_for,
    _require_launch_cleanup_evidence,
)
from branespace.app.runtime.agent_worker.evidence import (
    _require_agent_run_sequential_worker_launch_cleanup_evidence as _require_launch_cleanup_evidence_for_recipe,
)
from branespace.app.runtime.agent_worker.host_protocol import (
    _admit_operation_request,
    _AgentRunSequentialWorkerDeferredResult,
    _AgentRunSequentialWorkerHostCallbacks,
    _AgentRunSequentialWorkerOperationState,
    _dispatch_host_operation,
    _HostCallbackStopped,
    _validate_and_record_operation_result,
)
from branespace.app.runtime.agent_worker.host_protocol import (
    _send_callback_result_in_delivery_window as _send_host_callback_result,
)
from branespace.app.runtime.agent_worker.protocol import (
    _GRACEFUL_CLOSE_SECONDS,
    _HANDSHAKE_MAX_WAIT_NS,
    _TERMINATION_GRACE_SECONDS,
    _AgentRunSequentialWorkerIdentity,
    _identity_for_launch,
    _receive_closed,
    _receive_handshake,
    _require_expected_identity,
    _seal_launch,
    _send_close,
    _send_launch,
)
from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.response_construction import (  # noqa: F401
    _RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE,
    _AgentRunSequentialWorkerResponseConstructionHandoff,
    _launch_agent_run_sequential_worker_into_response_construction_handoff,
    _open_agent_run_sequential_worker_response_construction_handoff,
    _retry_agent_run_sequential_worker_response_construction_cleanup,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _FINAL_RESULT_KIND,
    _OPERATION_REQUEST_KIND,
    _WORKER_FAILURE_KIND,
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
    _AgentRunSequentialWorkerSemanticAffinity,
    _receive_worker_message,
    _send_operation_result,
    _send_semantic_start,
)
from branespace.app.runtime.agent_worker.windows import WindowsAgentProcess
from branespace.app.runtime.custody.application import application_child
from branespace.app.runtime.desktop.tls import bundled_tls_environment
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunProviderResult,
)

__all__: tuple[str, ...] = ()
_WORKER_MODULE = "branespace.app.runtime.agent_worker.process"
# Includes cold native interpreter startup and verification of the staged handler.
_WINDOWS_READY_MAX_WAIT_NS = 15_000_000_000
_SHUTDOWN_SETTLEMENT_WAIT_SECONDS = (
    _HANDSHAKE_MAX_WAIT_NS / 1_000_000_000
    + _GRACEFUL_CLOSE_SECONDS
    + 2 * _TERMINATION_GRACE_SECONDS
)


class AgentRunSequentialWorkerUnavailableError(RuntimeError):
    """Raised when the exact worker cannot prove a closed launch or close."""


@final
class AgentRunSequentialWorkerLaunchFailedError(AgentRunSequentialWorkerUnavailableError):
    """Sanitized known launch failure carrying process-local cleanup proof."""

    __slots__ = ("_cleanup_evidence",)

    def __init__(
        self,
        cleanup_evidence: _AgentRunSequentialWorkerLaunchCleanupEvidence,
    ) -> None:
        _require_launch_cleanup_evidence(cleanup_evidence)
        super().__init__()
        object.__setattr__(self, "_cleanup_evidence", cleanup_evidence)

    @property
    def classification(self) -> str:
        return "worker_launch_failed"

    @property
    def cleanup_evidence(self) -> _AgentRunSequentialWorkerLaunchCleanupEvidence:
        return self._cleanup_evidence

    def __repr__(self) -> str:
        return "<sequential agent worker launch failed>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker launch failures are process-local.")


class AgentRunSequentialWorkerHandlerFailedError(RuntimeError):
    """Raised after one sanitized handler failure and proven normal worker exit."""

    @property
    def classification(self) -> str:
        return "worker_failed"


class AgentRunSequentialWorkerProtocolInvalidError(RuntimeError):
    """Raised after sanitized worker protocol failure and proven normal exit."""

    @property
    def classification(self) -> str:
        return "worker_protocol_invalid"


class AgentRunSequentialWorkerAgentResultInvalidError(RuntimeError):
    """Raised after invalid provider output and proven normal worker exit."""

    @property
    def classification(self) -> str:
        return "agent_result_invalid"


class AgentRunSequentialWorkerCallbackFailedError(RuntimeError):
    """Raised after one fatal callback result and proven normal worker exit."""


class AgentRunSequentialWorkerCallbackInvalidError(RuntimeError):
    """Raised after one unsupported callback and proven worker termination."""

    @property
    def classification(self) -> str:
        return "callback_invalid"


@final
class AgentRunSequentialWorkerBootstrapSession:
    """One exact ready child retaining no semantic request or callback authority."""

    __slots__ = (
        "_clean_termination_evidence",
        "_control",
        "_identity",
        "_liveness",
        "_lock",
        "_process",
        "_semantic_affinity",
        "_shutdown_condition",
        "_state",
        "_termination_evidence",
    )

    def __init__(
        self,
        *,
        control: socket.socket,
        liveness: socket.socket,
        process: subprocess.Popen[bytes] | WindowsAgentProcess,
        identity: _AgentRunSequentialWorkerIdentity,
    ) -> None:
        if type(control) is not socket.socket or type(liveness) is not socket.socket:
            raise TypeError("sequential agent worker endpoints are malformed.")
        if type(process) not in (subprocess.Popen, WindowsAgentProcess) or process.pid <= 0:
            raise TypeError("sequential agent worker process handle is malformed.")
        if type(identity) is not _AgentRunSequentialWorkerIdentity:
            raise TypeError("sequential agent worker identity is malformed.")
        object.__setattr__(self, "_control", control)
        object.__setattr__(self, "_liveness", liveness)
        object.__setattr__(self, "_process", process)
        object.__setattr__(self, "_identity", identity)
        object.__setattr__(self, "_lock", threading.RLock())
        object.__setattr__(self, "_shutdown_condition", threading.Condition(self._lock))
        object.__setattr__(self, "_semantic_affinity", None)
        object.__setattr__(self, "_clean_termination_evidence", None)
        object.__setattr__(self, "_termination_evidence", None)
        object.__setattr__(self, "_state", "ready")

    @property
    def exact_pid(self) -> int:
        return self._process.pid

    @property
    def worker_generation_id(self) -> str:
        return self._identity.worker_generation_id

    @property
    def provider_identity(self) -> tuple[str, str]:
        return (self._identity.provider_id, self._identity.provider_plugin_id)

    @property
    def launch_identity(self) -> tuple[str, ...]:
        identity = self._identity
        return (
            identity.activated_manifest_digest,
            identity.runtime_artifact_revision,
            identity.steward_plugin_id,
            identity.contract_id,
            identity.contract_digest,
            identity.execution_profile,
            identity.facet_id,
            identity.staged_module_name,
            identity.handler_name,
            identity.launch_nonce,
            identity.worker_generation_id,
            str(identity.parent_pid),
        )

    @property
    def is_ready(self) -> bool:
        with self._lock:
            return self._state == "ready" and self._process.poll() is None

    @property
    def is_closed(self) -> bool:
        with self._lock:
            return self._state == "closed"

    @property
    def clean_termination_evidence(
        self,
    ) -> _AgentRunSequentialWorkerCleanTerminationEvidence | None:
        with self._lock:
            return self._clean_termination_evidence

    @property
    def termination_evidence(
        self,
    ) -> _AgentRunSequentialWorkerTerminationEvidence | None:
        with self._lock:
            return self._termination_evidence

    def execute(
        self,
        *,
        semantic_input: AgentRunSequentialWorkerSemanticInput,
        host_callbacks: _AgentRunSequentialWorkerHostCallbacks,
        before_disclosure=None,
    ) -> AgentRunProviderResult:
        """Invoke the exact child handler once and pump its ordered callbacks."""

        if before_disclosure is not None and not callable(before_disclosure):
            raise TypeError("Worker disclosure admission must be callable.")
        if type(semantic_input) is not AgentRunSequentialWorkerSemanticInput:
            raise TypeError("sequential agent worker semantic input is invalid.")
        with self._lock:
            if self._state != "ready" or self._process.poll() is not None:
                raise AgentRunSequentialWorkerUnavailableError from None
            object.__setattr__(self, "_semantic_affinity", semantic_input.affinity)
            object.__setattr__(self, "_state", "executing")

        callback_failed = False
        operation_state = _AgentRunSequentialWorkerOperationState()
        operation_state.history_count = int(
            "branespace.conversation_context.v2" in semantic_input.request.get("metadata", {})
        )
        try:
            # Local affinity precedes admission, so even a denied zero-effect
            # start retains exact process cleanup evidence. No IPC precedes it.
            if before_disclosure is not None and before_disclosure() is not None:
                raise AgentRunSequentialWorkerUnavailableError
            deadline = time.monotonic_ns() + _HANDSHAKE_MAX_WAIT_NS
            _send_semantic_start(
                self._control,
                self._identity,
                semantic_input,
                deadline_monotonic_ns=deadline,
            )
            expected_ordinal = 1
            while True:
                kind, message = _receive_worker_message(
                    self._control,
                    self._identity,
                    semantic_input.affinity,
                    deadline_monotonic_ns=None,
                )
                if kind == _OPERATION_REQUEST_KIND:
                    if callback_failed or message.operation_ordinal != expected_ordinal:
                        raise ValueError("sequential agent worker operation order drifted.")
                    _admit_operation_request(
                        message,
                        semantic_input=semantic_input,
                        state=operation_state,
                    )
                    dispatched = _dispatch_host_operation(
                        host_callbacks, message, run_id=semantic_input.run_id
                    )
                    if (
                        type(dispatched) is _AgentRunSequentialWorkerOperationResult
                        and dispatched.state == "succeeded"
                    ):
                        dispatched = _validate_and_record_operation_result(
                            message,
                            dispatched,
                            semantic_input=semantic_input,
                            state=operation_state,
                        )
                    result = _send_callback_result_in_delivery_window(
                        control=self._control,
                        identity=self._identity,
                        affinity=semantic_input.affinity,
                        host_callbacks=host_callbacks,
                        request=message,
                        dispatched=dispatched,
                        semantic_input=semantic_input,
                        state=operation_state,
                    )
                    callback_failed = result.state == "failed"
                    expected_ordinal += 1
                    continue
                if kind == _FINAL_RESULT_KIND:
                    if callback_failed or type(message) is not AgentRunProviderResult:
                        raise ValueError("sequential agent worker final result is invalid.")
                    with self._lock:
                        if self._state != "executing":
                            raise AgentRunSequentialWorkerUnavailableError from None
                        object.__setattr__(self, "_state", "result_ready")
                    return message
                if kind != _WORKER_FAILURE_KIND:
                    raise ValueError("sequential agent worker terminal message is invalid.")
                with self._lock:
                    if self._state != "executing":
                        raise AgentRunSequentialWorkerUnavailableError from None
                    object.__setattr__(self, "_state", "worker_failure")
                self.close()
                if callback_failed:
                    raise AgentRunSequentialWorkerCallbackFailedError from None
                failure_type = {
                    "agent_result_invalid": AgentRunSequentialWorkerAgentResultInvalidError,
                    "worker_failed": AgentRunSequentialWorkerHandlerFailedError,
                    "worker_protocol_invalid": AgentRunSequentialWorkerProtocolInvalidError,
                }.get(message)
                if failure_type is None:
                    raise AgentRunSequentialWorkerUnavailableError from None
                raise failure_type from None
        except _HostCallbackStopped:
            # The worker is waiting for an action the host has already closed.
            self.terminate()
            raise AgentRunSequentialWorkerUnavailableError from None
        except (
            AgentRunSequentialWorkerAgentResultInvalidError,
            AgentRunSequentialWorkerCallbackFailedError,
            AgentRunSequentialWorkerHandlerFailedError,
            AgentRunSequentialWorkerProtocolInvalidError,
        ):
            raise
        except BaseException as exc:
            with suppress(BaseException):
                report_host_failure(run_id=semantic_input.run_id, error=exc)
            self.terminate()
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            raise AgentRunSequentialWorkerUnavailableError from None
        finally:
            if operation_state.function_tools is not None:
                operation_state.function_tools.close()

    def close(self) -> None:
        with self._lock:
            if self._state == "closed":
                return
            if self._state not in ("ready", "result_ready", "worker_failure"):
                raise AgentRunSequentialWorkerUnavailableError from None
            object.__setattr__(self, "_state", "closing")

        clean_protocol = False
        try:
            deadline = time.monotonic_ns() + _HANDSHAKE_MAX_WAIT_NS
            _send_close(
                self._control,
                self._identity,
                deadline_monotonic_ns=deadline,
            )
            _receive_closed(
                self._control,
                self._identity,
                deadline_monotonic_ns=deadline,
            )
            clean_protocol = type(self._process) is not WindowsAgentProcess or (
                self._process.control_closed(self._control, _GRACEFUL_CLOSE_SECONDS)
            )
        except BaseException:
            clean_protocol = False

        with suppress(OSError):
            self._control.close()
        termination = _bounded_finish_process(self._process)
        with suppress(OSError):
            self._liveness.close()
        with self._lock:
            if termination.reaped:
                object.__setattr__(
                    self,
                    "_termination_evidence",
                    _termination_evidence_for(
                        process=self._process,
                        identity=self._identity,
                        affinity=self._semantic_affinity,
                        termination=termination,
                    ),
                )
            if clean_protocol and termination.normal_exit:
                affinity = self._semantic_affinity
                identity = self._identity
                object.__setattr__(
                    self,
                    "_clean_termination_evidence",
                    _AgentRunSequentialWorkerCleanTerminationEvidence(
                        exact_pid=self._process.pid,
                        worker_generation_id=identity.worker_generation_id,
                        launch_nonce=identity.launch_nonce,
                        provider_id=identity.provider_id,
                        provider_plugin_id=identity.provider_plugin_id,
                        run_id=None if affinity is None else affinity.run_id,
                        session_id=None if affinity is None else affinity.session_id,
                        _creation_guard=_EVIDENCE_CREATION_GUARD,
                    ),
                )
            object.__setattr__(self, "_state", "closed")
            self._shutdown_condition.notify_all()
        if not clean_protocol or not termination.normal_exit:
            raise AgentRunSequentialWorkerUnavailableError from None

    def terminate(self) -> None:
        """Freeze the session, close callback transport, and reap the exact child."""

        with self._lock:
            if self._state == "closed":
                return
            if self._state in ("aborting", "closing"):
                # Another caller already owns this exact child's shutdown.
                # Join its bounded settlement instead of returning before its
                # proof exists or issuing another signal/reap attempt.
                settled = self._shutdown_condition.wait_for(
                    lambda: self._state == "closed",
                    timeout=_SHUTDOWN_SETTLEMENT_WAIT_SECONDS,
                )
                if not settled or self._termination_evidence is None:
                    raise AgentRunSequentialWorkerUnavailableError from None
                return
            object.__setattr__(self, "_state", "aborting")
        with suppress(OSError):
            self._control.shutdown(socket.SHUT_RDWR)
        with suppress(OSError):
            self._control.close()
        termination = _bounded_finish_process(self._process)
        with suppress(OSError):
            self._liveness.close()
        with self._lock:
            if termination.reaped:
                object.__setattr__(
                    self,
                    "_termination_evidence",
                    _termination_evidence_for(
                        process=self._process,
                        identity=self._identity,
                        affinity=self._semantic_affinity,
                        termination=termination,
                    ),
                )
            object.__setattr__(self, "_state", "closed")
            self._shutdown_condition.notify_all()
        if not termination.reaped:
            raise AgentRunSequentialWorkerUnavailableError from None

    def _retry_termination_for_response_construction_cleanup(self) -> None:
        _retry_agent_run_sequential_worker_response_construction_cleanup(self)

    def __enter__(self) -> AgentRunSequentialWorkerBootstrapSession:
        if not self.is_ready:
            raise AgentRunSequentialWorkerUnavailableError from None
        return self

    def __exit__(self, exception_type: Any, exception: Any, traceback: Any) -> None:
        del exception_type, exception, traceback
        self.close()

    def __repr__(self) -> str:
        return "<sequential agent worker bootstrap session>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("sequential agent worker sessions are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker sessions are process-local.")


def _send_callback_result_in_delivery_window(
    *,
    control: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity,
    host_callbacks: _AgentRunSequentialWorkerHostCallbacks,
    request: _AgentRunSequentialWorkerOperationRequest,
    dispatched: (
        _AgentRunSequentialWorkerOperationResult | _AgentRunSequentialWorkerDeferredResult
    ),
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    state: _AgentRunSequentialWorkerOperationState,
) -> _AgentRunSequentialWorkerOperationResult:
    return _send_host_callback_result(
        control=control,
        identity=identity,
        affinity=affinity,
        host_callbacks=host_callbacks,
        request=request,
        dispatched=dispatched,
        semantic_input=semantic_input,
        state=state,
        send_operation_result=_send_operation_result,
    )


def launch_agent_run_sequential_worker(
    *,
    app_home: Path,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> AgentRunSequentialWorkerBootstrapSession:
    """Resolve one exact child handler and return only after identity proof."""

    launched = _launch_agent_run_sequential_worker(
        app_home=app_home,
        recipe=recipe,
        response_construction_handoff=None,
    )
    if type(launched) is not AgentRunSequentialWorkerBootstrapSession:
        raise AgentRunSequentialWorkerUnavailableError from None
    return launched


def _launch_agent_run_sequential_worker(
    *,
    app_home: Path,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    response_construction_handoff: (_AgentRunSequentialWorkerResponseConstructionHandoff | None),
) -> AgentRunSequentialWorkerBootstrapSession | None:
    """Launch once, optionally publishing into a caller-retained destination."""

    parent_control: socket.socket | None = None
    child_control: socket.socket | None = None
    parent_liveness: socket.socket | None = None
    child_liveness: socket.socket | None = None
    process: subprocess.Popen[bytes] | WindowsAgentProcess | None = None
    session: AgentRunSequentialWorkerBootstrapSession | None = None
    spawn_attempted = False
    launch_nonce: str | None = None
    try:
        if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
            raise TypeError("sequential agent worker launch recipe is malformed.")
        if os.name not in ("posix", "nt"):
            raise ValueError("sequential agent worker process custody is unavailable.")
        if hasattr(signal, "SIGCHLD") and signal.getsignal(signal.SIGCHLD) is not signal.SIG_DFL:
            raise ValueError("sequential agent worker SIGCHLD ownership is unavailable.")
        if response_construction_handoff is not None:
            if (
                type(response_construction_handoff)
                is not _AgentRunSequentialWorkerResponseConstructionHandoff
            ):
                raise TypeError(_RESPONSE_CONSTRUCTION_WORKER_HANDOFF_UNAVAILABLE)
            response_construction_handoff._bind()
        parent_pid = os.getpid()
        launch_nonce = str(uuid4())
        launch = _seal_launch(
            app_home=app_home,
            recipe=recipe,
            launch_nonce=launch_nonce,
            parent_pid=parent_pid,
        )
        parent_control, child_control = socket.socketpair()
        parent_liveness, child_liveness = socket.socketpair()
        for endpoint in (
            parent_control,
            child_control,
            parent_liveness,
            child_liveness,
        ):
            endpoint.set_inheritable(False)
        environment = {"LANG": "C", "LC_ALL": "C", **bundled_tls_environment()}
        arguments = (sys.executable, "-I", "-B", "-m", _WORKER_MODULE)
        ready_deadline = None
        if os.name == "nt":
            ready_deadline = time.monotonic_ns() + _WINDOWS_READY_MAX_WAIT_NS
            process = WindowsAgentProcess(parent_liveness)
            spawn_attempted = True
            process.launch(
                arguments=arguments,
                control=child_control,
                liveness=child_liveness,
                parent_pid=parent_pid,
                environment=environment,
                timeout=_HANDSHAKE_MAX_WAIT_NS / 1_000_000_000,
            )
        else:
            custody = application_child(
                environment, descriptors=(child_control.fileno(), child_liveness.fileno())
            )
            spawn_attempted = True
            process = subprocess.Popen(
                (
                    *arguments,
                    str(child_control.fileno()),
                    str(child_liveness.fileno()),
                    str(parent_pid),
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                **custody,
                restore_signals=True,
                start_new_session=True,
            )
        child_control.close()
        child_control = None
        child_liveness.close()
        child_liveness = None

        if ready_deadline is None:
            ready_deadline = time.monotonic_ns() + _HANDSHAKE_MAX_WAIT_NS
        _send_launch(parent_control, launch, deadline_monotonic_ns=ready_deadline)
        actual_identity = _receive_handshake(
            parent_control,
            app_home=launch.app_home,
            deadline_monotonic_ns=ready_deadline,
        )
        expected_identity = _identity_for_launch(
            launch,
            worker_generation_id=actual_identity.worker_generation_id,
        )
        _require_expected_identity(actual_identity, expected_identity)
        if process.poll() is not None:
            raise ValueError("sequential agent worker exited during its handshake.")
        session = AgentRunSequentialWorkerBootstrapSession(
            control=parent_control,
            liveness=parent_liveness,
            process=process,
            identity=actual_identity,
        )
        if response_construction_handoff is not None:
            response_construction_handoff._deposit(session)
            response_construction_handoff._publish(session)
        parent_control = None
        parent_liveness = None
        process = None
        return session if response_construction_handoff is None else None
    except BaseException:
        if (
            response_construction_handoff is not None
            and session is not None
            and response_construction_handoff._recover_publication(session)
        ):
            parent_control = None
            parent_liveness = None
            process = None
            return None
        for endpoint in (
            parent_control,
            child_control,
            parent_liveness,
            child_liveness,
        ):
            if endpoint is not None:
                with suppress(OSError):
                    endpoint.close()
        child_control = None
        child_liveness = None
        if process is not None and (type(process) is not WindowsAgentProcess or process.owns_child):
            termination = _bounded_finish_process(process)
            if (
                type(termination) is _AgentRunSequentialWorkerProcessTermination
                and termination.reaped
            ):
                raise AgentRunSequentialWorkerLaunchFailedError(
                    _launch_cleanup_evidence_for(
                        recipe=recipe,
                        launch_nonce=launch_nonce,
                        process=process,
                        termination=termination,
                    )
                ) from None
            raise AgentRunSequentialWorkerUnavailableError from None
        if not spawn_attempted and type(recipe) is AgentRunSequentialWorkerLaunchRecipe:
            raise AgentRunSequentialWorkerLaunchFailedError(
                _launch_cleanup_evidence_for(
                    recipe=recipe,
                    launch_nonce=launch_nonce,
                    process=None,
                    termination=None,
                )
            ) from None
        raise AgentRunSequentialWorkerUnavailableError from None
    finally:
        if child_control is not None:
            with suppress(OSError):
                child_control.close()
        if child_liveness is not None:
            with suppress(OSError):
                child_liveness.close()


def _termination_evidence_for(
    *,
    process: subprocess.Popen[bytes] | WindowsAgentProcess,
    identity: _AgentRunSequentialWorkerIdentity,
    affinity: _AgentRunSequentialWorkerSemanticAffinity | None,
    termination: _AgentRunSequentialWorkerProcessTermination,
) -> _AgentRunSequentialWorkerTerminationEvidence:
    if not termination.reaped:
        raise ValueError("sequential agent worker termination was not proven.")
    return _AgentRunSequentialWorkerTerminationEvidence(
        exact_pid=process.pid,
        worker_generation_id=identity.worker_generation_id,
        launch_nonce=identity.launch_nonce,
        provider_id=identity.provider_id,
        provider_plugin_id=identity.provider_plugin_id,
        run_id=None if affinity is None else affinity.run_id,
        session_id=None if affinity is None else affinity.session_id,
        exit_status=termination.exit_status,
        normal_exit=termination.normal_exit,
        forced_termination=termination.forced_termination,
        _creation_guard=_EVIDENCE_CREATION_GUARD,
    )


def _require_agent_run_sequential_worker_termination_evidence(
    session: AgentRunSequentialWorkerBootstrapSession,
    value: Any,
) -> _AgentRunSequentialWorkerTerminationEvidence:
    """Return only the exact general proof issued by this closed session."""

    if type(session) is not AgentRunSequentialWorkerBootstrapSession:
        raise TypeError("sequential agent worker session is invalid.")
    with object.__getattribute__(session, "_lock"):
        expected = object.__getattribute__(session, "_termination_evidence")
        if (
            type(value) is not _AgentRunSequentialWorkerTerminationEvidence
            or value is not expected
            or object.__getattribute__(value, "_creation_guard") is not _EVIDENCE_CREATION_GUARD
        ):
            raise ValueError("sequential agent worker termination evidence is invalid.")
        return value


def _require_agent_run_sequential_worker_launch_cleanup_evidence(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    value: Any,
) -> _AgentRunSequentialWorkerLaunchCleanupEvidence:
    """Return only guarded cleanup evidence bound to this exact recipe."""

    return _require_launch_cleanup_evidence_for_recipe(recipe, value)


def _require_agent_run_sequential_worker_clean_termination_evidence(
    session: AgentRunSequentialWorkerBootstrapSession,
    value: Any,
) -> _AgentRunSequentialWorkerCleanTerminationEvidence:
    """Return only the exact clean-close proof issued by this closed session."""

    if type(session) is not AgentRunSequentialWorkerBootstrapSession:
        raise TypeError("sequential agent worker session is invalid.")
    with object.__getattribute__(session, "_lock"):
        expected = object.__getattribute__(session, "_clean_termination_evidence")
        if (
            type(value) is not _AgentRunSequentialWorkerCleanTerminationEvidence
            or value is not expected
            or object.__getattribute__(value, "_creation_guard") is not _EVIDENCE_CREATION_GUARD
        ):
            raise ValueError("sequential agent worker clean termination evidence is invalid.")
        return value


def _bounded_finish_process(
    process: subprocess.Popen[bytes] | WindowsAgentProcess,
) -> _AgentRunSequentialWorkerProcessTermination:
    try:
        exit_status = process.wait(timeout=_GRACEFUL_CLOSE_SECONDS)
        return _AgentRunSequentialWorkerProcessTermination(
            reaped=True,
            exit_status=exit_status,
            normal_exit=exit_status == 0,
            forced_termination=False,
        )
    except subprocess.TimeoutExpired:
        pass
    except BaseException:
        return _AgentRunSequentialWorkerProcessTermination(
            reaped=False,
            exit_status=None,
            normal_exit=False,
            forced_termination=False,
        )
    with suppress(BaseException):
        process.terminate()
    try:
        exit_status = process.wait(timeout=_TERMINATION_GRACE_SECONDS)
        return _AgentRunSequentialWorkerProcessTermination(
            reaped=True,
            exit_status=exit_status,
            normal_exit=False,
            forced_termination=True,
        )
    except subprocess.TimeoutExpired:
        pass
    except BaseException:
        return _AgentRunSequentialWorkerProcessTermination(
            reaped=False,
            exit_status=None,
            normal_exit=False,
            forced_termination=True,
        )
    with suppress(BaseException):
        process.kill()
    try:
        exit_status = process.wait(timeout=_TERMINATION_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        return _AgentRunSequentialWorkerProcessTermination(
            reaped=False,
            exit_status=None,
            normal_exit=False,
            forced_termination=True,
        )
    except BaseException:
        return _AgentRunSequentialWorkerProcessTermination(
            reaped=False,
            exit_status=None,
            normal_exit=False,
            forced_termination=True,
        )
    return _AgentRunSequentialWorkerProcessTermination(
        reaped=True,
        exit_status=exit_status,
        normal_exit=False,
        forced_termination=True,
    )
