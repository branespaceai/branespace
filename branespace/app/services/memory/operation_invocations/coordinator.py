from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_observe_plan_authority,
    _inspect_memory_recall_plan_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryRecallPrebindingPlan,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_plan,
    _admit_memory_recall_plan,
    _AdmittedMemoryObservePlan,
    _AdmittedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_plan,
    _invoke_memory_recall_plan,
)
from branespace.app.services.memory.operation_invocations.fanout_types import (
    _MemoryObserveFanoutResult,
    _MemoryRecallFanoutResult,
)
from branespace.app.services.memory.operation_invocations.fanout_validation import (
    _append_unattempted_observe_lanes,
    _append_unattempted_recall_lanes,
    _observe_result,
    _recall_result,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

__all__: tuple[str, ...] = ()


def _coordinate_memory_recall_plan(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryRecallPrebindingPlan,
    text_inputs: tuple[str, ...],
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryRecallFanoutResult:
    """Admit, preflight, and invoke one complete Recall plan."""

    admitted: _AdmittedMemoryRecallPlan | None = None
    try:
        try:
            admitted = _admit_memory_recall_plan(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                prebinding_plan=prebinding_plan,
            )
        except Exception:
            return _recall_result("unavailable", lanes=(), items=())

        authority = _inspect_memory_recall_plan_authority(
            app_home=app_home,
            plan=admitted.plan,
            runtime_snapshot=mounted_runtime.loading_result,
        )
        if authority is not _MemoryOperationAuthorityInspectionState.READY:
            return _unattempted_recall_result(
                admitted,
                state=(
                    "authority_denied"
                    if authority is _MemoryOperationAuthorityInspectionState.DENIED
                    else "unavailable"
                ),
            )
        return _invoke_memory_recall_plan(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            plan=admitted,
            text_inputs=text_inputs,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            vault=vault,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    finally:
        if admitted is not None:
            with suppress(BaseException):
                admitted._revoke()


def _coordinate_memory_observe_plan(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryObservePrebindingPlan,
    envelope: _SealedMemoryObserveEnvelope,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveFanoutResult:
    """Admit, preflight, and invoke one complete Observe plan."""

    admitted: _AdmittedMemoryObservePlan | None = None
    try:
        try:
            admitted = _admit_memory_observe_plan(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                prebinding_plan=prebinding_plan,
            )
        except Exception:
            return _observe_result("unavailable", lanes=())

        authority = _inspect_memory_observe_plan_authority(
            app_home=app_home,
            plan=admitted.plan,
            runtime_snapshot=mounted_runtime.loading_result,
        )
        if authority is not _MemoryOperationAuthorityInspectionState.READY:
            return _unattempted_observe_result(
                admitted,
                state=(
                    "authority_denied"
                    if authority is _MemoryOperationAuthorityInspectionState.DENIED
                    else "unavailable"
                ),
            )
        return _invoke_memory_observe_plan(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            plan=admitted,
            envelope=envelope,
            command_origin=command_origin,
            vault=vault,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    finally:
        if admitted is not None:
            with suppress(BaseException):
                admitted._revoke()


def _unattempted_recall_result(
    admitted: _AdmittedMemoryRecallPlan,
    *,
    state: str,
) -> _MemoryRecallFanoutResult:
    lanes = []
    _append_unattempted_recall_lanes(lanes, admitted.plan.participants)
    return _recall_result(state, lanes=tuple(lanes), items=())


def _unattempted_observe_result(
    admitted: _AdmittedMemoryObservePlan,
    *,
    state: str,
) -> _MemoryObserveFanoutResult:
    lanes = []
    _append_unattempted_observe_lanes(lanes, admitted.plan.participants)
    return _observe_result(state, lanes=tuple(lanes))
