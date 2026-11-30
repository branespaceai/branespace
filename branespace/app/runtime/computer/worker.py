"""Clean-exec worker for one exact computer provider callback.

The module intentionally has no public API.  It is entered only through
``sys.executable -I -B -m`` by :mod:`computer_supervisor`.
"""

from __future__ import annotations

import inspect
import os
import select
import signal
import socket
import sys
import threading
import time
from contextlib import suppress
from types import CodeType
from typing import Any, NoReturn
from uuid import uuid4

from branespace.app.runtime.computer.acquisition_protocol import (
    receive_computer_operation,
    send_acquisition_response,
)
from branespace.app.runtime.computer.protocol import (
    _handshake_identity_for_worker_launch,
    _receive_worker_launch,
    _response_transport_deadline,
    _send_execution_response,
    _send_ready,
)
from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.runtime.computer.wire import (
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    _send_computer_supervisor_handshake,
)
from branespace.app.runtime.plugins.artifacts import (
    snapshot_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
    RuntimeArtifactModuleFinder,
    runtime_entrypoint_target,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
    ComputerArtifactAcquisitionRequest,
    ComputerArtifactAcquisitionResponse,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition_context import (
    seal_computer_artifact_acquisition_provider_context,
)
from branespace.kernel.domain.computer.resources.computer_execution_provider_context import (
    ComputerExecutionProviderContextUnavailableError,
    seal_computer_execution_provider_context,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    parse_computer_resource_descriptor_declaration,
    revalidate_computer_resource_descriptor_declaration,
)
from branespace.kernel.domain.governance.permissions import RiskClass

_PARENT_LOSS_EXIT_SECONDS = 31.0
_PARENT_LIVENESS_POLL_SECONDS = 0.05
_THREAD_START_SECONDS = 1.0
_OPERATION_CANCELLATION_SIGNAL = (
    int(signal.SIGUSR1) if os.name == "posix" and hasattr(signal, "SIGUSR1") else None
)

_MISSING = object()
_FORBIDDEN_CALLBACK_CODE_FLAGS = (
    inspect.CO_VARARGS
    | inspect.CO_VARKEYWORDS
    | inspect.CO_COROUTINE
    | inspect.CO_GENERATOR
    | inspect.CO_ASYNC_GENERATOR
)

# Capture the exact host functions before importing the staged provider.
_CLOSE_DESCRIPTOR = os.close
_ENUMERATE_THREADS = threading.enumerate
_GETATTR_STATIC = inspect.getattr_static
_GETPPID = os.getppid
_GET_SIGNAL = signal.getsignal
_IS_ASYNCGEN_FUNCTION = inspect.isasyncgenfunction
_IS_COROUTINE_FUNCTION = inspect.iscoroutinefunction
_IS_FUNCTION = inspect.isfunction
_IS_GENERATOR_FUNCTION = inspect.isgeneratorfunction
_IS_METHOD = inspect.ismethod
_MAIN_THREAD = threading.main_thread
_MONOTONIC_NS = time.monotonic_ns
_PROCESS_EXIT = os._exit
_READ_DESCRIPTOR = os.read
_REGISTER_AT_FORK = getattr(os, "register_at_fork", None)
_SELECT_READABLE = select.select
_SET_SIGNAL = signal.signal
_SLEEP = time.sleep
_ARTIFACT_FINDER_PROVENANCE = RuntimeArtifactModuleFinder.provenance


class _ExactComputerRegistrationContext:
    """The only registration surface visible in the dedicated worker."""

    __slots__ = (
        "__contract_claimed",
        "__handler",
        "__handler_code",
        "__provider_registered",
        "__recipe",
        "__resolver",
        "__resolver_code",
        "__acquisition_handler",
    )

    def __init__(self, recipe: ComputerSupervisorLaunchRecipe) -> None:
        if type(recipe) is not ComputerSupervisorLaunchRecipe:
            raise TypeError("dedicated computer provider recipe is invalid.")
        object.__setattr__(self, "_ExactComputerRegistrationContext__recipe", recipe)
        object.__setattr__(
            self,
            "_ExactComputerRegistrationContext__provider_registered",
            False,
        )
        object.__setattr__(self, "_ExactComputerRegistrationContext__handler", None)
        object.__setattr__(self, "_ExactComputerRegistrationContext__handler_code", None)
        object.__setattr__(self, "_ExactComputerRegistrationContext__resolver", None)
        object.__setattr__(self, "_ExactComputerRegistrationContext__resolver_code", None)
        object.__setattr__(self, "_ExactComputerRegistrationContext__acquisition_handler", None)
        object.__setattr__(
            self,
            "_ExactComputerRegistrationContext__contract_claimed",
            False,
        )

    @property
    def plugin_id(self) -> str:
        return self.__recipe.provider_plugin_id

    def provide_capability(
        self,
        *,
        provider_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        handler: Any = None,
    ) -> None:
        if self.__provider_registered:
            raise ValueError("dedicated computer provider must register exactly once.")
        if (
            type(provider_id) is not str
            or provider_id != self.__recipe.provider_id
            or type(capability_name) is not str
            or capability_name != self.__recipe.capability_name
            or type(risk_class) is not RiskClass
            or risk_class is not RiskClass.CRITICAL
        ):
            raise ValueError("dedicated computer provider identity is invalid.")
        handler_code = _require_exact_python_callback(
            handler,
            positional_argument_count=2,
            subject="computer execution handler",
        )
        object.__setattr__(
            self,
            "_ExactComputerRegistrationContext__provider_registered",
            True,
        )
        object.__setattr__(self, "_ExactComputerRegistrationContext__handler", handler)
        object.__setattr__(
            self,
            "_ExactComputerRegistrationContext__handler_code",
            handler_code,
        )

    def declare_computer_resource_resolver(
        self,
        *,
        provider_id: str,
        resolver: Any,
    ) -> None:
        if (
            not self.__provider_registered
            or type(provider_id) is not str
            or provider_id != self.__recipe.provider_id
            or self.__resolver is not None
        ):
            raise ValueError("dedicated computer resource resolver identity is invalid.")
        resolver_code = _require_exact_python_callback(
            resolver,
            positional_argument_count=0,
            subject="computer resource resolver",
        )
        object.__setattr__(self, "_ExactComputerRegistrationContext__resolver", resolver)
        object.__setattr__(
            self,
            "_ExactComputerRegistrationContext__resolver_code",
            resolver_code,
        )

    def declare_provider_contract(
        self,
        *,
        provider_id: str,
        steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
    ) -> None:
        if (
            not self.__provider_registered
            or self.__contract_claimed
            or type(provider_id) is not str
            or provider_id != self.__recipe.provider_id
            or type(steward_plugin_id) is not str
            or type(contract_id) is not str
            or type(contract_digest) is not str
            or (steward_plugin_id, contract_id, contract_digest)
            != self.__recipe.contract_sidecar_identity
        ):
            raise ValueError("dedicated computer provider contract identity is invalid.")
        object.__setattr__(
            self,
            "_ExactComputerRegistrationContext__contract_claimed",
            True,
        )

    def exact_callbacks(self, *, provenance: Any) -> tuple[Any, Any]:
        if (
            not self.__provider_registered
            or self.__handler is None
            or self.__resolver is None
            or not self.__contract_claimed
        ):
            raise ValueError("dedicated computer provider registration is incomplete.")
        self.revalidate_exact_callbacks(
            provenance=provenance,
            resolver=self.__resolver,
            handler=self.__handler,
        )
        return self.__resolver, self.__handler

    def declare_computer_artifact_acquisition(
        self,
        *,
        provider_id,
        acquisition_provider_id,
        steward_plugin_id,
        contract_id,
        contract_digest,
        handler,
        confined_posix_folder_reads=False,
    ) -> None:
        if (
            any(
                type(value) is not str
                for value in (
                    provider_id,
                    acquisition_provider_id,
                    steward_plugin_id,
                    contract_id,
                    contract_digest,
                )
            )
            or provider_id != self.__recipe.provider_id
            or confined_posix_folder_reads is not self.__recipe.confined_posix_folder_reads
            or self.__recipe.artifact_acquisition_provider_id is None
            or acquisition_provider_id != self.__recipe.artifact_acquisition_provider_id
            or self.__acquisition_handler is not None
            or (steward_plugin_id, contract_id, contract_digest)
            != (
                COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
                COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
                COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
            )
        ):
            raise ValueError("computer acquisition registration is invalid.")
        _require_exact_python_callback(
            handler, positional_argument_count=2, subject="computer acquisition handler"
        )
        object.__setattr__(self, "_ExactComputerRegistrationContext__acquisition_handler", handler)

    def exact_acquisition_callback(self, *, provenance):
        handler = self.__acquisition_handler
        if (handler is None) != (self.__recipe.artifact_acquisition_provider_id is None):
            raise ValueError("computer acquisition registration is incomplete.")
        if handler is not None:
            code = _require_exact_python_callback(
                handler, positional_argument_count=2, subject="computer acquisition handler"
            )
            if not _provenance_contains_exact_code(provenance, code):
                raise ValueError("computer acquisition handler provenance is invalid.")
        return handler

    def revalidate_exact_callbacks(
        self,
        *,
        provenance: Any,
        resolver: Any,
        handler: Any,
    ) -> None:
        if (
            resolver is not self.__resolver
            or handler is not self.__handler
            or _require_exact_python_callback(
                resolver,
                positional_argument_count=0,
                subject="computer resource resolver",
            )
            is not self.__resolver_code
            or _require_exact_python_callback(
                handler,
                positional_argument_count=2,
                subject="computer execution handler",
            )
            is not self.__handler_code
            or not _provenance_contains_exact_code(provenance, self.__resolver_code)
            or not _provenance_contains_exact_code(provenance, self.__handler_code)
        ):
            raise ValueError("dedicated computer provider callback identity drifted.")

    def __repr__(self) -> str:
        return "<dedicated computer provider registration context>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("dedicated computer provider registration context is immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("dedicated computer provider registration context cannot be copied.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("dedicated computer provider registration context cannot be copied.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("dedicated computer provider registration context cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("dedicated computer provider registration context cannot be pickled.")


def _require_exact_python_callback(
    value: Any,
    *,
    positional_argument_count: int,
    subject: str,
) -> CodeType:
    """Seal the real Python calling convention, never a synthetic signature."""

    if _IS_FUNCTION(value):
        function = value
        implicit_bound_arguments = 0
    elif _IS_METHOD(value) and value.__self__ is not None and _IS_FUNCTION(value.__func__):
        function = value.__func__
        implicit_bound_arguments = 1
    else:
        raise TypeError(f"{subject} must be an exact Python function or bound method.")

    if (
        _GETATTR_STATIC(value, "__signature__", _MISSING) is not _MISSING
        or _GETATTR_STATIC(function, "__signature__", _MISSING) is not _MISSING
    ):
        raise TypeError(f"{subject} must not declare a synthetic signature.")
    if function.__defaults__ is not None or function.__kwdefaults__ is not None:
        raise TypeError(f"{subject} must not declare argument defaults.")
    if (
        _IS_COROUTINE_FUNCTION(value)
        or _IS_COROUTINE_FUNCTION(function)
        or _IS_GENERATOR_FUNCTION(value)
        or _IS_GENERATOR_FUNCTION(function)
        or _IS_ASYNCGEN_FUNCTION(value)
        or _IS_ASYNCGEN_FUNCTION(function)
    ):
        raise TypeError(f"{subject} must be a synchronous non-generator.")

    code = function.__code__
    if (
        type(code) is not CodeType
        or code.co_argcount != positional_argument_count + implicit_bound_arguments
        or code.co_kwonlyargcount != 0
        or code.co_flags & _FORBIDDEN_CALLBACK_CODE_FLAGS
    ):
        raise TypeError(
            f"{subject} must accept exactly {positional_argument_count} positional arguments."
        )
    return code


def _provenance_contains_exact_code(provenance: Any, code: Any) -> bool:
    if type(provenance) is not RuntimeArtifactImportProvenance or type(code) is not CodeType:
        return False
    code_objects = object.__getattribute__(provenance, "code_objects")
    return (
        type(code_objects) is tuple
        and all(type(candidate) is CodeType for candidate in code_objects)
        and any(code is candidate for candidate in code_objects)
    )


class _ExactComputerCallbackSeal:
    """Host-local callback identity retained independently of registration."""

    __slots__ = ("__handler", "__handler_code", "__resolver", "__resolver_code")

    def __init__(self, *, resolver: Any, handler: Any, provenance: Any) -> None:
        resolver_code = _require_exact_python_callback(
            resolver,
            positional_argument_count=0,
            subject="computer resource resolver",
        )
        handler_code = _require_exact_python_callback(
            handler,
            positional_argument_count=2,
            subject="computer execution handler",
        )
        if not _provenance_contains_exact_code(
            provenance,
            resolver_code,
        ) or not _provenance_contains_exact_code(provenance, handler_code):
            raise ValueError("dedicated computer provider callback provenance is invalid.")
        object.__setattr__(self, "_ExactComputerCallbackSeal__resolver", resolver)
        object.__setattr__(self, "_ExactComputerCallbackSeal__resolver_code", resolver_code)
        object.__setattr__(self, "_ExactComputerCallbackSeal__handler", handler)
        object.__setattr__(self, "_ExactComputerCallbackSeal__handler_code", handler_code)

    def callbacks(self) -> tuple[Any, Any]:
        return self.__resolver, self.__handler

    def revalidate(
        self,
        *,
        provenance: Any,
        resolver: Any,
        handler: Any,
    ) -> None:
        if (
            resolver is not self.__resolver
            or handler is not self.__handler
            or _require_exact_python_callback(
                resolver,
                positional_argument_count=0,
                subject="computer resource resolver",
            )
            is not self.__resolver_code
            or _require_exact_python_callback(
                handler,
                positional_argument_count=2,
                subject="computer execution handler",
            )
            is not self.__handler_code
            or not _provenance_contains_exact_code(provenance, self.__resolver_code)
            or not _provenance_contains_exact_code(provenance, self.__handler_code)
        ):
            raise ValueError("dedicated computer provider callback identity drifted.")

    def __repr__(self) -> str:
        return "<dedicated computer provider callback seal>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("dedicated computer provider callback seals are immutable.")


def _validate_worker_callback_result(
    value: Any,
    *,
    contract_id: str,
    operation_deadline_monotonic_ns: int,
    observed_monotonic_ns: int,
) -> ComputerExecutionResponse:
    """Freeze one result and prohibit a post-deadline success observation."""

    if type(value) is not ComputerExecutionResponse or type(contract_id) is not str:
        raise TypeError("dedicated computer provider response is invalid.")
    if value.contract_id != contract_id:
        raise ValueError("dedicated computer provider response identity is invalid.")
    snapshot = ComputerExecutionResponse.from_payload(
        value.payload,
        contract_id=contract_id,
    )
    if (
        type(operation_deadline_monotonic_ns) is not int
        or type(observed_monotonic_ns) is not int
        or observed_monotonic_ns < 0
        or operation_deadline_monotonic_ns < 0
    ):
        raise ValueError("dedicated computer provider timing is invalid.")
    if (
        observed_monotonic_ns >= operation_deadline_monotonic_ns
        and snapshot.outcome != COMPUTER_EXECUTION_OUTCOME_DEADLINE_EXCEEDED
    ):
        raise ValueError("dedicated computer provider returned after its deadline.")
    return snapshot


class _ParentLivenessMonitor:
    __slots__ = (
        "_callback_control",
        "_callback_lock",
        "_control",
        "_expected_parent_pid",
        "_liveness_reader",
        "_liveness_socket",
        "_operation_cancellation_handler",
        "_operation_cancellation_requested",
        "_parent_lost",
        "_started",
        "_thread",
    )

    def __init__(
        self,
        *,
        liveness_reader: int,
        control: socket.socket,
        expected_parent_pid: int,
    ) -> None:
        self._liveness_reader = liveness_reader
        self._liveness_socket = socket.socket(fileno=liveness_reader) if os.name == "nt" else None
        if self._liveness_socket is not None:
            self._liveness_socket.set_inheritable(False)
        self._control = control
        self._expected_parent_pid = expected_parent_pid
        self._callback_control: Any = None
        self._callback_lock = threading.Lock()
        self._operation_cancellation_handler: Any = None
        self._operation_cancellation_requested = threading.Event()
        self._parent_lost = threading.Event()
        self._started = threading.Event()
        self._thread = threading.Thread(
            target=self._monitor,
            name="branespace-computer-parent-liveness",
            daemon=True,
        )

    def install_operation_cancellation_handler(self) -> None:
        signal_number = _OPERATION_CANCELLATION_SIGNAL
        if type(signal_number) is not int:
            return
        if self._operation_cancellation_handler is not None:
            raise RuntimeError("computer supervisor cancellation handler is already installed.")
        requested = self._operation_cancellation_requested

        def request_operation_cancellation(
            received_signal_number: int,
            frame: Any,
        ) -> None:
            del frame
            if received_signal_number == signal_number:
                requested.set()

        self._operation_cancellation_handler = request_operation_cancellation
        _SET_SIGNAL(signal_number, request_operation_cancellation)
        if _GET_SIGNAL(signal_number) is not request_operation_cancellation:
            raise RuntimeError("computer supervisor cancellation handler is unavailable.")

    def start(self) -> None:
        self._thread.start()
        if not self._started.wait(_THREAD_START_SECONDS) or not self._thread.is_alive():
            raise RuntimeError("computer supervisor liveness monitor is unavailable.")

    def attach_callback_control(self, control: Any) -> None:
        with self._callback_lock:
            self._callback_control = control
        if self._parent_lost.is_set() or self._operation_cancellation_requested.is_set():
            self._request_callback_cancellation()

    def detach_callback_control(self) -> None:
        with self._callback_lock:
            self._callback_control = None

    def is_monitor_thread(self, thread: threading.Thread) -> bool:
        return thread is self._thread

    def has_exact_operation_cancellation_handler(self) -> bool:
        signal_number = _OPERATION_CANCELLATION_SIGNAL
        if type(signal_number) is not int:
            return self._operation_cancellation_handler is None
        handler = self._operation_cancellation_handler
        return handler is not None and _GET_SIGNAL(signal_number) is handler

    def _monitor(self) -> None:
        self._started.set()
        parent_lost = False
        try:
            while True:
                if self._operation_cancellation_requested.is_set():
                    self._request_callback_cancellation()
                if self._liveness_socket is None and _GETPPID() != self._expected_parent_pid:
                    parent_lost = True
                    break
                readable, _, _ = _SELECT_READABLE(
                    (self._liveness_reader,),
                    (),
                    (),
                    _PARENT_LIVENESS_POLL_SECONDS,
                )
                if not readable:
                    continue
                if self._liveness_socket is not None:
                    if self._liveness_socket.recv(1) == b"C":
                        self._operation_cancellation_requested.set()
                        continue
                else:
                    _READ_DESCRIPTOR(self._liveness_reader, 1)
                parent_lost = True
                break
        except OSError, ValueError:
            parent_lost = True
        finally:
            with suppress(OSError):
                if self._liveness_socket is not None:
                    self._liveness_socket.close()
                else:
                    _CLOSE_DESCRIPTOR(self._liveness_reader)
        if not parent_lost:
            return
        try:
            with suppress(BaseException):
                self._parent_lost.set()
            with suppress(BaseException):
                self._request_callback_cancellation()
            with suppress(BaseException):
                self._control.shutdown(socket.SHUT_RDWR)
        finally:
            try:
                _SLEEP(_PARENT_LOSS_EXIT_SECONDS)
            finally:
                _PROCESS_EXIT(72)

    def _request_callback_cancellation(self) -> None:
        with self._callback_lock:
            control = self._callback_control
        if control is None:
            return
        with suppress(ComputerExecutionProviderContextUnavailableError):
            control.request_cancellation()


def _worker_main(
    control_descriptor: int,
    liveness_descriptor: int,
    expected_parent_pid: int,
) -> int:
    if control_descriptor == liveness_descriptor:
        return 70
    try:
        if os.name == "posix":
            os.set_inheritable(control_descriptor, False)
            os.set_inheritable(liveness_descriptor, False)
        control = socket.socket(fileno=control_descriptor)
        control.set_inheritable(False)
    except OSError:
        return 70
    monitor = _ParentLivenessMonitor(
        liveness_reader=liveness_descriptor,
        control=control,
        expected_parent_pid=expected_parent_pid,
    )
    monitor.install_operation_cancellation_handler()
    if _REGISTER_AT_FORK is not None:
        _REGISTER_AT_FORK(
            after_in_child=lambda: _invalidate_worker_fork_child(control, monitor),
        )
    try:
        monitor.start()
        _require_worker_invariants(monitor)
        launch_deadline = _MONOTONIC_NS() + _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS
        launch = _receive_worker_launch(
            control,
            deadline_monotonic_ns=launch_deadline,
        )
        snapshot = snapshot_plugin_runtime_artifact_stage(
            app_home=launch.app_home,
            plugin_id=launch.recipe.provider_plugin_id,
            runtime_artifact_revision=launch.recipe.runtime_artifact_revision,
        )
        if (
            snapshot.plugin_id,
            snapshot.runtime_artifact_revision,
            tuple(artifact.path for artifact in snapshot.artifacts),
        ) != launch.recipe.runtime_artifact_snapshot_identity:
            raise ValueError("dedicated computer provider artifact identity drifted.")

        manifest_path = str(snapshot.root_path / "plugin.json")
        registration = _ExactComputerRegistrationContext(launch.recipe)
        with runtime_entrypoint_target(
            launch.recipe.runtime_entrypoint,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=snapshot,
        ) as (entrypoint, artifact_finder):
            if type(artifact_finder) is not RuntimeArtifactModuleFinder:
                raise ValueError("dedicated computer provider provenance is unavailable.")
            provenance = _ARTIFACT_FINDER_PROVENANCE(artifact_finder)
            entrypoint_code = _require_exact_python_callback(
                entrypoint,
                positional_argument_count=1,
                subject="computer provider entrypoint",
            )
            if not _provenance_contains_exact_code(provenance, entrypoint_code):
                raise ValueError("dedicated computer provider entrypoint provenance is invalid.")
            entrypoint(registration)
            provenance = _ARTIFACT_FINDER_PROVENANCE(artifact_finder)
            resolver, handler = registration.exact_callbacks(provenance=provenance)
            acquisition_handler = registration.exact_acquisition_callback(provenance=provenance)
            acquisition_seal = (
                None
                if acquisition_handler is None
                else _ExactComputerCallbackSeal(
                    resolver=resolver,
                    handler=acquisition_handler,
                    provenance=provenance,
                )
            )
            callback_seal = _ExactComputerCallbackSeal(
                resolver=resolver,
                handler=handler,
                provenance=provenance,
            )
            resolver, handler = callback_seal.callbacks()
            registration = None  # type: ignore[assignment]
            _require_worker_invariants(monitor)
            declaration_value = resolver()
            provenance = _ARTIFACT_FINDER_PROVENANCE(artifact_finder)
            callback_seal.revalidate(
                provenance=provenance,
                resolver=resolver,
                handler=handler,
            )
            revalidate_computer_resource_descriptor_declaration(declaration_value)
            declaration = parse_computer_resource_descriptor_declaration(declaration_value.payload)
            _require_worker_invariants(monitor)
            repeated_snapshot = snapshot_plugin_runtime_artifact_stage(
                app_home=launch.app_home,
                plugin_id=launch.recipe.provider_plugin_id,
                runtime_artifact_revision=launch.recipe.runtime_artifact_revision,
            )
            if (
                repeated_snapshot.plugin_id,
                repeated_snapshot.runtime_artifact_revision,
                tuple(artifact.path for artifact in repeated_snapshot.artifacts),
            ) != launch.recipe.runtime_artifact_snapshot_identity:
                raise ValueError("dedicated computer provider artifact identity drifted.")

            identity = _handshake_identity_for_worker_launch(
                launch,
                worker_generation_id=str(uuid4()),
            )
            ready_deadline = _MONOTONIC_NS() + _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS
            _send_computer_supervisor_handshake(
                control,
                identity,
                deadline_monotonic_ns=ready_deadline,
            )
            _send_ready(
                control,
                identity=identity,
                declaration=declaration,
                deadline_monotonic_ns=ready_deadline,
            )

            operation_id, request, operation_deadline, limits = receive_computer_operation(
                control,
                identity=identity,
                limits=declaration.limits,
                recipe=launch.recipe,
            )
            _require_worker_invariants(monitor)
            acquiring = type(request) is ComputerArtifactAcquisitionRequest
            if acquiring:
                if acquisition_seal is None:
                    raise ValueError("computer artifact acquisition is unavailable.")
                callback_seal = acquisition_seal
                resolver, handler = acquisition_seal.callbacks()
                callback_control = seal_computer_artifact_acquisition_provider_context(
                    operation_id=operation_id,
                    observed_monotonic_ns=_MONOTONIC_NS(),
                    deadline_monotonic_ns=operation_deadline,
                    maximum_bytes=limits,
                )
            else:
                callback_control = seal_computer_execution_provider_context(
                    operation_id=operation_id,
                    observed_monotonic_ns=_MONOTONIC_NS(),
                    deadline_monotonic_ns=operation_deadline,
                    limits=limits,
                )
            monitor.attach_callback_control(callback_control)
            try:
                with callback_control as provider_context:
                    provenance = _ARTIFACT_FINDER_PROVENANCE(artifact_finder)
                    callback_seal.revalidate(
                        provenance=provenance,
                        resolver=resolver,
                        handler=handler,
                    )
                    response = handler(request, provider_context)
                    provenance = _ARTIFACT_FINDER_PROVENANCE(artifact_finder)
                    callback_seal.revalidate(
                        provenance=provenance,
                        resolver=resolver,
                        handler=handler,
                    )
            finally:
                monitor.detach_callback_control()
                callback_control.revoke()
            _require_worker_invariants(monitor)
            if acquiring:
                if type(response) is not ComputerArtifactAcquisitionResponse:
                    raise ValueError("computer artifact acquisition response is invalid.")
                if _MONOTONIC_NS() > operation_deadline and (
                    response.outcome != "unavailable"
                    or response.payload["reason"] != "deadline_exceeded"
                ):
                    raise ValueError("computer acquisition response arrived after deadline.")
                send_acquisition_response(
                    control,
                    identity=identity,
                    operation_id=operation_id,
                    acquisition_provider_id=launch.recipe.artifact_acquisition_provider_id,
                    response=response,
                    maximum_bytes=limits,
                    deadline_monotonic_ns=_response_transport_deadline(operation_deadline),
                )
            else:
                response = _validate_worker_callback_result(
                    response,
                    contract_id=launch.recipe.contract_id,
                    operation_deadline_monotonic_ns=operation_deadline,
                    observed_monotonic_ns=_MONOTONIC_NS(),
                )
                _send_execution_response(
                    control,
                    identity=identity,
                    operation_id=operation_id,
                    response=response,
                    limits=limits,
                    deadline_monotonic_ns=_response_transport_deadline(operation_deadline),
                )
        # A launcher can retain another handle to this socket after the worker
        # closes its copy. Mark the end of the single response on the socket itself.
        control.shutdown(socket.SHUT_WR)
        return 0
    except BaseException:
        return 71
    finally:
        with suppress(OSError):
            control.close()


def _require_worker_invariants(monitor: _ParentLivenessMonitor) -> None:
    if not monitor.has_exact_operation_cancellation_handler():
        raise RuntimeError("dedicated computer provider cancellation handler drifted.")
    if hasattr(signal, "SIGCHLD") and _GET_SIGNAL(signal.SIGCHLD) is not signal.SIG_DFL:
        raise RuntimeError("dedicated computer provider has a competing child reaper.")
    active_threads = tuple(thread for thread in _ENUMERATE_THREADS() if thread.is_alive())
    main_thread = _MAIN_THREAD()
    if len(active_threads) != 2 or any(
        thread is not main_thread and not monitor.is_monitor_thread(thread)
        for thread in active_threads
    ):
        raise RuntimeError("dedicated computer provider has competing worker threads.")


def _invalidate_worker_fork_child(
    control: socket.socket,
    monitor: _ParentLivenessMonitor,
) -> None:
    """Drop supervisor custody descriptors in a provider-created fork child."""

    liveness_reader = object.__getattribute__(monitor, "_liveness_reader")
    object.__setattr__(monitor, "_liveness_reader", -1)
    with suppress(BaseException):
        control.close()
    if liveness_reader >= 0:
        with suppress(BaseException):
            _CLOSE_DESCRIPTOR(liveness_reader)


def _parse_worker_arguments(arguments: list[str]) -> tuple[int, int, int]:
    if len(arguments) != 3:
        raise ValueError("dedicated computer supervisor worker arguments are invalid.")
    descriptors: list[int] = []
    for value in arguments[:2]:
        if not value or not value.isascii() or not value.isdecimal():
            raise ValueError("dedicated computer supervisor worker descriptor is invalid.")
        descriptor = int(value)
        maximum = (1 << 64) - 1 if os.name == "nt" else (1 << 31) - 1
        if descriptor < 3 or descriptor > maximum:
            raise ValueError("dedicated computer supervisor worker descriptor is invalid.")
        descriptors.append(descriptor)
    parent_pid_value = arguments[2]
    if not parent_pid_value or not parent_pid_value.isascii() or not parent_pid_value.isdecimal():
        raise ValueError("dedicated computer supervisor worker parent is invalid.")
    expected_parent_pid = int(parent_pid_value)
    if not 1 <= expected_parent_pid <= (1 << 31) - 1:
        raise ValueError("dedicated computer supervisor worker parent is invalid.")
    return descriptors[0], descriptors[1], expected_parent_pid


def main() -> NoReturn:
    try:
        control_descriptor, liveness_descriptor, expected_parent_pid = _parse_worker_arguments(
            sys.argv[1:]
        )
        sys.argv[:] = [sys.argv[0]]
        status = _worker_main(
            control_descriptor,
            liveness_descriptor,
            expected_parent_pid,
        )
    except BaseException:
        status = 70
    # Terminate through the host primitive captured before any provider code was
    # imported.  A staged plugin must not be able to extend or change worker
    # teardown through process-wide ``atexit`` hooks or finalizers after its
    # response has crossed the private supervisor wire.
    _PROCESS_EXIT(status)


if __name__ == "__main__":
    main()
