"""Retry-safe lower-owner settlement for the selected-v2 local CLI fence."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from branespace.app.services.computer_executions.process_gate_primitives import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.plugin_runtime.mount import (
    MountedPluginRuntime,
    _MountedPluginRuntimeStopBinding,
    _require_mounted_plugin_runtime_stop_evidence,
    _require_mounted_plugin_runtime_stop_scope,
)
from branespace.app.services.plugin_runtime.scopes import (
    PluginRuntimeOperationScope,
    _PluginRuntimeStopEvidence,
)

_GATE_SHUTDOWN_TIMEOUT_SECONDS = 5.0


def _finish_exact_process_gates(
    process_gates: ComputerExecutionProcessGates,
) -> ComputerExecutionProcessGateShutdownResult | None:
    with suppress(BaseException):
        process_gates.begin_shutdown()
    try:
        shutdown = process_gates.finish_shutdown(
            timeout_seconds=_GATE_SHUTDOWN_TIMEOUT_SECONDS,
        )
    except BaseException:
        return None
    return shutdown if _shutdown_complete(shutdown) else None


def _shutdown_complete(shutdown: object) -> bool:
    return (
        type(shutdown) is ComputerExecutionProcessGateShutdownResult
        and shutdown.state is ComputerExecutionProcessGateShutdownState.COMPLETE
        and shutdown.active_http_leases == 0
        and shutdown.active_physical_leases == 0
    )


def _revoke_scope(runtime_scope: PluginRuntimeOperationScope) -> bool:
    try:
        runtime_scope.revoke()
        return runtime_scope.active is False
    except BaseException:
        return False


def _stop_exact_runtime(
    mounted_runtime: MountedPluginRuntime,
    *,
    runtime_stop_binding: _MountedPluginRuntimeStopBinding,
) -> _PluginRuntimeStopEvidence | None:
    coroutine = None
    try:
        coroutine = mounted_runtime._stop_with_evidence(
            binding=runtime_stop_binding,
        )
        evidence = asyncio.run(coroutine)
    except BaseException:
        close = getattr(coroutine, "close", None)
        if callable(close):
            with suppress(BaseException):
                close()
        return None
    if evidence is None:
        return None
    try:
        _require_mounted_plugin_runtime_stop_evidence(
            mounted_runtime=mounted_runtime,
            binding=runtime_stop_binding,
            evidence=evidence,
        )
    except BaseException:
        return None
    return evidence


def _require_local_cli_sequential_response_construction_runtime_scope(
    binding: object,
    *,
    destination_binding: object,
    mounted_runtime: object,
    process_gates: object,
) -> PluginRuntimeOperationScope:
    owner = _owner_for_bound_destination(
        binding=binding,
        destination_binding=destination_binding,
    )
    owner._require_exact_inputs(
        binding=binding,
        destination_binding=destination_binding,
        mounted_runtime=mounted_runtime,
        runtime_scope=binding._runtime_scope,
        process_gates=process_gates,
    )
    return _require_mounted_plugin_runtime_stop_scope(
        mounted_runtime=mounted_runtime,
        binding=binding._runtime_stop_binding,
    )


def _require_local_cli_sequential_response_construction_process_gates(
    binding: object,
    *,
    destination_binding: object,
) -> ComputerExecutionProcessGates:
    owner = _owner_for_bound_destination(
        binding=binding,
        destination_binding=destination_binding,
    )
    owner._require_exact_inputs(
        binding=binding,
        destination_binding=destination_binding,
        mounted_runtime=binding._mounted_runtime,
        runtime_scope=binding._runtime_scope,
        process_gates=binding._process_gates,
    )
    return binding._process_gates


def _owner_for_bound_destination(*, binding: object, destination_binding: object):
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
        _LocalCliSequentialResponseConstructionResultDestinationBinding,
        _LocalCliSequentialResponseConstructionRuntimeBinding,
        _LocalCliSequentialResponseConstructionRuntimeFenceOwner,
    )

    if (
        type(binding) is not _LocalCliSequentialResponseConstructionRuntimeBinding
        or type(destination_binding)
        is not _LocalCliSequentialResponseConstructionResultDestinationBinding
    ):
        raise TypeError("selected v2 local.cli runtime fence is unavailable.") from None
    owner = binding._owner
    if type(owner) is not _LocalCliSequentialResponseConstructionRuntimeFenceOwner:
        raise RuntimeError("selected v2 local.cli runtime fence is unavailable.") from None
    owner._require_owner()
    if destination_binding is not owner._destination_binding:
        raise RuntimeError("selected v2 local.cli runtime fence is unavailable.") from None
    return owner


__all__: tuple[str, ...] = ()
