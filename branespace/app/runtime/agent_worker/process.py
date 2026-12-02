"""Clean-exec bootstrap and semantic pump for one sequential agent worker."""

from __future__ import annotations

import builtins
import importlib
import inspect
import os
import select
import socket
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from types import FunctionType
from typing import Any
from uuid import uuid4

from branespace.app.runtime.agent_worker.context import (
    _build_agent_run_sequential_worker_context,
)
from branespace.app.runtime.agent_worker.diagnostics import capture_worker_failure
from branespace.app.runtime.agent_worker.protocol import (
    _CLOSE_KIND,
    _HANDSHAKE_MAX_WAIT_NS,
    _MAX_SEMANTIC_FRAME_BYTES,
    _AgentRunSequentialWorkerIdentity,
    _identity_for_launch,
    _receive_any_frame,
    _receive_close,
    _receive_launch,
    _require_close_body,
    _require_exact_fields,
    _send_closed,
    _send_handshake,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _START_FIELDS,
    _START_KIND,
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerSemanticAffinity,
    _receive_operation_result,
    _require_identity_fields,
    _require_semantic_profile,
    _send_final_result,
    _send_operation_request,
    _send_worker_failure,
)
from branespace.app.runtime.plugins.artifacts import (
    snapshot_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactModuleFinder,
    runtime_artifact_module_records,
    runtime_import_scope,
)
from branespace.app.services.agents.tools.execution.worker_context import (
    _build_function_tool_worker_context,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunProviderResult,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

__all__: tuple[str, ...] = ()

_MISSING = object()
_MAX_PROVIDER_RESULT_BYTES = 1_048_576
_PARENT_LIVENESS_POLL_SECONDS = 0.05
_FORBIDDEN_CODE_FLAGS = (
    inspect.CO_VARARGS
    | inspect.CO_VARKEYWORDS
    | inspect.CO_COROUTINE
    | inspect.CO_GENERATOR
    | inspect.CO_ASYNC_GENERATOR
)

# Capture exact host operations before staged provider code is imported.
_ARTIFACT_PROVENANCE = RuntimeArtifactModuleFinder.provenance
_GETPPID = os.getppid
_IMPORT_MODULE = importlib.import_module
_MONOTONIC_NS = time.monotonic_ns
_ORIGINAL_IMPORT = builtins.__import__
_PARAMETER_EMPTY = inspect.Parameter.empty
_PARAMETER_POSITIONAL_ONLY = inspect.Parameter.POSITIONAL_ONLY
_PARAMETER_POSITIONAL_OR_KEYWORD = inspect.Parameter.POSITIONAL_OR_KEYWORD
_PROCESS_EXIT = os._exit
_RESOLVE_NAME = importlib.util.resolve_name
_SELECT = select.select
_SIGNATURE = inspect.signature
_SNAPSHOT_STAGE = snapshot_plugin_runtime_artifact_stage
_FUNCTION_WORKER_API_LEAVES = frozenset(
    {
        "branespace.plugin_api.contracts.agent_tools_v1",
        "branespace.plugin_api.contracts.model_infer_tools_v1",
        "branespace.plugin_api.runtime.agent_run_provider_context_v2",
    }
)
_INSTRUCTION_WORKER_API_LEAF = "branespace.plugin_api.runtime.agent_model_input_v2"
_UNIFIED_WORKER_API_LEAF = "branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified"


def _worker_main(
    control_descriptor: int,
    liveness_descriptor: int,
    expected_parent_pid: int,
) -> int:
    if control_descriptor == liveness_descriptor or expected_parent_pid <= 0:
        return 70
    try:
        if os.name == "posix":
            os.set_inheritable(control_descriptor, False)
            os.set_inheritable(liveness_descriptor, False)
        control = socket.socket(fileno=control_descriptor)
        liveness = socket.socket(fileno=liveness_descriptor)
        control.set_inheritable(False)
        liveness.set_inheritable(False)
    except OSError:
        return 70

    monitor_stop = threading.Event()
    monitor = threading.Thread(
        target=_monitor_parent,
        args=(liveness, expected_parent_pid, monitor_stop),
        name="branespace-agent-worker-parent-liveness",
        daemon=True,
    )
    try:
        monitor.start()
        if _GETPPID() != expected_parent_pid:
            raise ValueError("sequential agent worker parent identity drifted.")
        deadline = _MONOTONIC_NS() + _HANDSHAKE_MAX_WAIT_NS
        launch = _receive_launch(control, deadline_monotonic_ns=deadline)
        if launch.parent_pid != expected_parent_pid or _GETPPID() != expected_parent_pid:
            raise ValueError("sequential agent worker parent identity drifted.")

        snapshot = _SNAPSHOT_STAGE(
            app_home=launch.app_home,
            plugin_id=launch.recipe.provider_plugin_id,
            runtime_artifact_revision=launch.recipe.runtime_artifact_revision,
        )
        _require_snapshot_identity(snapshot, launch.recipe.runtime_artifact_snapshot_identity)
        allowed_modules = tuple(runtime_artifact_module_records(snapshot))
        if launch.recipe.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
            for leaf in sorted(_FUNCTION_WORKER_API_LEAVES):
                _IMPORT_MODULE(leaf)
        if launch.recipe.execution_profile in (
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        ):
            _IMPORT_MODULE(_INSTRUCTION_WORKER_API_LEAF)
        if launch.recipe.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE:
            _IMPORT_MODULE(_UNIFIED_WORKER_API_LEAF)
        manifest_path = str(snapshot.root_path / "plugin.json")
        with runtime_import_scope(
            launch.recipe.staged_module_name,
            manifest_path=manifest_path,
            runtime_artifact_snapshot=snapshot,
        ) as finder:
            if type(finder) is not RuntimeArtifactModuleFinder:
                raise ValueError("sequential agent worker provenance is unavailable.")
            with _restricted_plugin_imports(
                allowed_modules, execution_profile=launch.recipe.execution_profile
            ):
                module = _IMPORT_MODULE(launch.recipe.staged_module_name)
            handler = module.__dict__.get(launch.recipe.handler_name, _MISSING)
            _require_exact_handler(
                handler,
                staged_module_name=launch.recipe.staged_module_name,
                finder=finder,
            )
            repeated = _SNAPSHOT_STAGE(
                app_home=launch.app_home,
                plugin_id=launch.recipe.provider_plugin_id,
                runtime_artifact_revision=launch.recipe.runtime_artifact_revision,
            )
            _require_snapshot_identity(
                repeated,
                launch.recipe.runtime_artifact_snapshot_identity,
            )
            if _GETPPID() != expected_parent_pid:
                raise ValueError("sequential agent worker parent identity drifted.")

            identity = _identity_for_launch(
                launch,
                worker_generation_id=str(uuid4()),
            )
            deadline = _MONOTONIC_NS() + _HANDSHAKE_MAX_WAIT_NS
            _send_handshake(control, identity, deadline_monotonic_ns=deadline)
            _run_ready_session(
                control=control,
                identity=identity,
                handler=handler,
                allowed_modules=allowed_modules,
                provenance=lambda: _ARTIFACT_PROVENANCE(finder),
            )
        return 0
    except BaseException:
        return 71
    finally:
        monitor_stop.set()
        with suppress(BaseException):
            monitor.join(_PARENT_LIVENESS_POLL_SECONDS * 2)
        with suppress(OSError):
            control.close()
        with suppress(OSError):
            liveness.close()


def _run_ready_session(
    *,
    control: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    handler: FunctionType,
    allowed_modules: tuple[str, ...],
    provenance=None,
) -> None:
    semantic_input = _receive_semantic_start_or_close(control, identity)
    if semantic_input is None:
        deadline = _MONOTONIC_NS() + _HANDSHAKE_MAX_WAIT_NS
        _send_closed(control, identity, deadline_monotonic_ns=deadline)
        return
    _invoke_semantic_handler(
        control=control,
        identity=identity,
        semantic_input=semantic_input,
        handler=handler,
        allowed_modules=allowed_modules,
        provenance=provenance,
    )
    _receive_close(control, identity, deadline_monotonic_ns=None)
    deadline = _MONOTONIC_NS() + _HANDSHAKE_MAX_WAIT_NS
    _send_closed(control, identity, deadline_monotonic_ns=deadline)


def _receive_semantic_start_or_close(
    control: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
) -> AgentRunSequentialWorkerSemanticInput | None:
    kind, body = _receive_any_frame(
        control,
        allowed_kinds=frozenset((_CLOSE_KIND, _START_KIND)),
        deadline_monotonic_ns=None,
        max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
    )
    if kind == _CLOSE_KIND:
        _require_close_body(body, identity)
        return None
    _require_exact_fields(body, _START_FIELDS)
    affinity = _AgentRunSequentialWorkerSemanticAffinity(
        run_id=body["run_id"],
        session_id=body["session_id"],
    )
    _require_identity_fields(body, identity, affinity)
    semantic_input = AgentRunSequentialWorkerSemanticInput(
        request=body["request"],
        provider_context=body["provider_context"],
        run_id=affinity.run_id,
        session_id=affinity.session_id,
    )
    _require_semantic_profile(identity, semantic_input)
    return semantic_input


def _invoke_semantic_handler(
    *,
    control: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    semantic_input: AgentRunSequentialWorkerSemanticInput,
    handler: FunctionType,
    allowed_modules: tuple[str, ...],
    provenance=None,
) -> None:
    affinity = semantic_input.affinity
    operation_ordinal = 0
    protocol_invalid = False

    def exchange(operation: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        nonlocal operation_ordinal, protocol_invalid
        try:
            operation_ordinal += 1
            request = _AgentRunSequentialWorkerOperationRequest(
                operation=operation,
                operation_ordinal=operation_ordinal,
                payload=_wire_value(payload),
            )
            _send_operation_request(
                control,
                identity,
                affinity,
                request,
                deadline_monotonic_ns=None,
            )
            result = _receive_operation_result(
                control,
                identity,
                affinity,
                operation=operation,
                operation_ordinal=operation_ordinal,
                deadline_monotonic_ns=None,
            )
            return to_json_compatible(result.result)
        except BaseException:
            protocol_invalid = True
            raise RuntimeError("sequential agent worker protocol is invalid.") from None

    context: Any = None

    def fail(reason: str, error=None) -> None:
        diagnostics = None
        with suppress(BaseException):
            if error is not None:
                diagnostics = capture_worker_failure(
                    error,
                    artifact_paths=identity.runtime_artifact_paths,
                    code_artifact_paths=()
                    if provenance is None
                    else provenance().code_artifact_paths,
                )
        if context is not None:
            with suppress(BaseException):
                context._revoke()
        _send_worker_failure(
            control,
            identity,
            affinity,
            reason=reason,
            diagnostics=diagnostics,
            deadline_monotonic_ns=None,
        )

    try:
        provider_context = semantic_input.provider_context
        builder = _build_agent_run_sequential_worker_context
        tool_arguments = {}
        if provider_context["schema_id"] == "agent.run.sequential.provider_context.v2":
            builder = _build_function_tool_worker_context
            tool_arguments = {
                "tool_definitions": provider_context["tool_definitions"],
                "tool_binding_set_digest": provider_context["tool_binding_set_digest"],
                "maximum_model_rounds": provider_context["maximum_model_rounds"],
                "computer_artifact_acquisition_available": provider_context.get(
                    "computer_artifact_acquisition_available", False
                ),
            }
        request, context = builder(
            request=to_json_compatible(semantic_input.request),
            execution_profile=provider_context["execution_profile"],
            binding_digest=provider_context["binding_digest"],
            memory_mode=provider_context["memory_mode"],
            plugin_settings=to_json_compatible(provider_context["plugin_settings"]),
            computer_plan=to_json_compatible(provider_context["computer_plan"]),
            image_generation_available=provider_context.get(
                "image_generation_available",
                False,
            ),
            web_search_available=provider_context.get("web_search_available", False),
            exchange=exchange,
            **tool_arguments,
        )
    except BaseException as error:
        fail("worker_protocol_invalid", error)
        return
    try:
        with _restricted_plugin_imports(
            allowed_modules, execution_profile=identity.execution_profile
        ):
            raw_result = handler(request, context)
    except BaseException as error:
        fail("worker_protocol_invalid" if protocol_invalid else "worker_failed", error)
        return
    if protocol_invalid:
        fail("worker_protocol_invalid")
        return
    try:
        snapshot = context._freeze_after_handler_return()
        if not snapshot.frozen or snapshot.in_flight or snapshot.live_handle_count:
            raise ValueError("sequential agent worker context did not freeze.")
    except BaseException as error:
        fail("worker_protocol_invalid", error)
        return
    try:
        provider_result = _validated_provider_result(raw_result)
    except BaseException as error:
        fail("agent_result_invalid", error)
        return
    _send_final_result(
        control,
        identity,
        affinity,
        provider_result,
        deadline_monotonic_ns=None,
    )


def _validated_provider_result(value: Any) -> AgentRunProviderResult:
    compatible = to_json_compatible(value)
    if type(compatible) is not dict:
        raise ValueError("sequential agent worker provider result is invalid.")
    if len(canonical_json_bytes(compatible)) > _MAX_PROVIDER_RESULT_BYTES:
        raise ValueError("sequential agent worker provider result is out of bounds.")
    return AgentRunProviderResult.from_payload(compatible)


def _wire_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _wire_value(nested) for key, nested in value.items()}
    if type(value) is tuple:
        return [_wire_value(item) for item in value]
    return value


def _monitor_parent(
    liveness: socket.socket,
    expected_parent_pid: int,
    stop: threading.Event,
) -> None:
    while not stop.is_set():
        try:
            readable, _, _ = _SELECT(
                (liveness,),
                (),
                (),
                _PARENT_LIVENESS_POLL_SECONDS,
            )
            if stop.is_set():
                return
            if readable or _GETPPID() != expected_parent_pid:
                _PROCESS_EXIT(72)
        except BaseException:
            if stop.is_set():
                return
            _PROCESS_EXIT(72)


def _require_snapshot_identity(snapshot: Any, expected: Any) -> None:
    actual = (
        snapshot.plugin_id,
        snapshot.runtime_artifact_revision,
        tuple(artifact.path for artifact in snapshot.artifacts),
    )
    if actual != expected:
        raise ValueError("sequential agent worker artifact identity drifted.")


def _require_exact_handler(
    handler: Any,
    *,
    staged_module_name: str,
    finder: RuntimeArtifactModuleFinder,
) -> None:
    if type(handler) is not FunctionType or handler.__module__ != staged_module_name:
        raise ValueError("sequential agent worker handler is not one exact plain function.")
    if handler.__dict__.get("__signature__", _MISSING) is not _MISSING:
        raise ValueError("sequential agent worker handler has a synthetic signature.")
    code = handler.__code__
    if code.co_flags & _FORBIDDEN_CODE_FLAGS:
        raise ValueError("sequential agent worker handler must be synchronous.")
    signature = _SIGNATURE(handler, follow_wrapped=False)
    parameters = tuple(signature.parameters.values())
    if len(parameters) != 2 or tuple(parameter.name for parameter in parameters) != (
        "request",
        "context",
    ):
        raise ValueError("sequential agent worker handler signature is invalid.")
    permitted_kinds = (
        _PARAMETER_POSITIONAL_ONLY,
        _PARAMETER_POSITIONAL_OR_KEYWORD,
    )
    if any(
        parameter.kind not in permitted_kinds or parameter.default is not _PARAMETER_EMPTY
        for parameter in parameters
    ):
        raise ValueError("sequential agent worker handler signature is invalid.")
    provenance = _ARTIFACT_PROVENANCE(finder)
    if not any(candidate is code for candidate in provenance.code_objects):
        raise ValueError("sequential agent worker handler provenance is invalid.")


@contextmanager
def _restricted_plugin_imports(
    module_names: tuple[str, ...], *, execution_profile: str | None = None
) -> Iterator[None]:
    staged_names = {
        ".".join(parts[:index])
        for module_name in module_names
        for parts in (module_name.split("."),)
        for index in range(1, len(parts) + 1)
    }
    stdlib_names = frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names)

    def restricted_import(
        name: str,
        globals: dict[str, Any] | None = None,
        locals: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        resolved = name
        if level:
            package = None if globals is None else globals.get("__package__")
            if type(package) is not str or not package:
                raise ImportError("sequential agent worker import is unavailable.")
            resolved = _RESOLVE_NAME("." * level + name, package)
        root = resolved.partition(".")[0]
        public_leaf = (
            (
                execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
                and resolved in _FUNCTION_WORKER_API_LEAVES
            )
            or (
                execution_profile
                in (INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, UNIFIED_FUNCTION_TOOLS_PROFILE)
                and resolved == _INSTRUCTION_WORKER_API_LEAF
            )
            or (
                execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
                and resolved == _UNIFIED_WORKER_API_LEAF
            )
        )
        if (
            not public_leaf
            and root not in stdlib_names
            and not any(
                resolved == candidate
                or resolved.startswith(candidate + ".")
                or candidate.startswith(resolved + ".")
                for candidate in staged_names
            )
        ):
            raise ImportError("sequential agent worker import is unavailable.")
        return _ORIGINAL_IMPORT(name, globals, locals, fromlist, level)

    builtins.__import__ = restricted_import
    try:
        yield
    finally:
        builtins.__import__ = _ORIGINAL_IMPORT


def _main(arguments: list[str]) -> int:
    if len(arguments) != 4:
        return 70
    try:
        control_descriptor = int(arguments[1], 10)
        liveness_descriptor = int(arguments[2], 10)
        expected_parent_pid = int(arguments[3], 10)
    except ValueError:
        return 70
    if control_descriptor < 0 or liveness_descriptor < 0:
        return 70
    return _worker_main(
        control_descriptor,
        liveness_descriptor,
        expected_parent_pid,
    )


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
