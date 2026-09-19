from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_contracts.observations import (
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _AdmittedMemoryObservePlan,
    _AdmittedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory.operation_invocations.fanout_types import (
    _is_canonical_uuid,
    _MemoryObserveFanoutLaneResult,
    _MemoryObserveFanoutResult,
    _MemoryPlanFlowGate,
    _MemoryProfileOuterFlowGate,
    _MemoryRecallAttributedItem,
    _MemoryRecallFanoutLaneResult,
    _MemoryRecallFanoutResult,
)
from branespace.app.services.memory.operation_invocations.fanout_validation import (
    _append_unattempted_observe_lanes,
    _append_unattempted_recall_lanes,
    _attributed_recall_items,
    _observe_attempted_lane,
    _observe_participant_omits_persistence,
    _observe_result,
    _profile_lane_owner_is_live,
    _recall_attempted_lane,
    _recall_result,
    _required_recall_failure_state,
    _validate_profile_structural_inputs,
    _validate_structural_inputs,
    _validated_observe_invocation_result,
    _validated_recall_invocation_result,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _invoke_memory_observe_participant,
    _invoke_memory_observe_profile_participant,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_participant,
    _invoke_memory_recall_profile_participant,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

__all__: tuple[str, ...] = ()


def _invoke_memory_recall_plan(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    plan: _AdmittedMemoryRecallPlan,
    text_inputs: tuple[str, ...],
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryRecallFanoutResult:
    """Invoke one exact ordered recall plan without selecting or ranking content."""

    cleanup_plan = plan if type(plan) is _AdmittedMemoryRecallPlan else None
    try:
        try:
            if cleanup_plan is None:
                raise ValueError
            cleanup_plan._claim_for_fanout()
            resolved_home, source_roots, final_plan = _validate_structural_inputs(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                plan=plan,
                command_origin=command_origin,
                revalidate_outer_flow=revalidate_outer_flow,
            )
            if type(text_inputs) is not tuple or not _is_canonical_uuid(parent_operation_id):
                raise ValueError
        except Exception:
            return _recall_result("unavailable", lanes=(), items=())
        if not final_plan.participants:
            return _recall_result("succeeded", lanes=(), items=())

        gate = _MemoryPlanFlowGate(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            plan=final_plan,
            outer_revalidation=revalidate_outer_flow,
        )
        lanes: list[_MemoryRecallFanoutLaneResult] = []
        items: list[_MemoryRecallAttributedItem] = []

        for index, admitted_lane in enumerate(plan.lanes):
            participant = admitted_lane.participant
            operation_id = admitted_lane.operation_nonce
            gate_state = gate()
            if gate_state is not None:
                _append_unattempted_recall_lanes(lanes, final_plan.participants[index:])
                return _recall_result(gate_state, lanes=tuple(lanes), items=())

            try:
                result = _invoke_memory_recall_participant(
                    app_home=resolved_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    participant=admitted_lane,
                    text_inputs=text_inputs,
                    operation_id=operation_id,
                    parent_operation_id=parent_operation_id,
                    command_origin=command_origin,
                    vault=vault,
                    revalidate_outer_flow=gate,
                )
                invocation_state, text_items = _validated_recall_invocation_result(result)
            except Exception:
                invocation_state, text_items = "unavailable", ()

            lane = _recall_attempted_lane(
                participant=participant,
                operation_id=operation_id,
                invocation_state=invocation_state,
                text_items=text_items,
            )
            lanes.append(lane)

            if invocation_state == "succeeded":
                gate_state = gate()
                if gate_state is not None:
                    _append_unattempted_recall_lanes(
                        lanes,
                        final_plan.participants[index + 1 :],
                    )
                    return _recall_result(gate_state, lanes=tuple(lanes), items=())
                items.extend(
                    _attributed_recall_items(
                        participant=participant,
                        operation_id=operation_id,
                        text_items=text_items,
                    )
                )
                continue

            if gate.failure_state is not None:
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _recall_result(gate.failure_state, lanes=tuple(lanes), items=())
            if participant.selection.participant_required:
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _recall_result(
                    _required_recall_failure_state(invocation_state),
                    lanes=tuple(lanes),
                    items=(),
                )

        gate_state = gate()
        if gate_state is not None:
            return _recall_result(gate_state, lanes=tuple(lanes), items=())
        return _recall_result("succeeded", lanes=tuple(lanes), items=tuple(items))
    finally:
        if cleanup_plan is not None:
            cleanup_plan._revoke()


def _invoke_memory_observe_plan(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    plan: _AdmittedMemoryObservePlan,
    envelope: _SealedMemoryObserveEnvelope,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveFanoutResult:
    """Attempt every exact observer unless the owning plan or flow is revoked."""

    cleanup_plan = plan if type(plan) is _AdmittedMemoryObservePlan else None
    try:
        try:
            if cleanup_plan is None:
                raise ValueError
            cleanup_plan._claim_for_fanout()
            resolved_home, source_roots, final_plan = _validate_structural_inputs(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                plan=plan,
                command_origin=command_origin,
                revalidate_outer_flow=revalidate_outer_flow,
            )
            if type(envelope) is not _SealedMemoryObserveEnvelope:
                raise ValueError
            envelope.__post_init__()
        except Exception:
            return _observe_result("unavailable", lanes=())
        if not final_plan.participants:
            return _observe_result("completed", lanes=())

        gate = _MemoryPlanFlowGate(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            plan=final_plan,
            outer_revalidation=revalidate_outer_flow,
        )
        lanes: list[_MemoryObserveFanoutLaneResult] = []
        outcome_unknown = False

        for index, admitted_lane in enumerate(plan.lanes):
            participant = admitted_lane.participant
            operation_id = admitted_lane.operation_nonce
            persistence_denied = _observe_participant_omits_persistence(participant)
            if not persistence_denied:
                gate_state = gate()
                if gate_state is not None:
                    _append_unattempted_observe_lanes(
                        lanes,
                        final_plan.participants[index:],
                    )
                    return _observe_result(
                        "outcome_unknown" if outcome_unknown else gate_state,
                        lanes=tuple(lanes),
                    )

            try:
                result = _invoke_memory_observe_participant(
                    app_home=resolved_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    participant=admitted_lane,
                    envelope=envelope,
                    operation_id=operation_id,
                    command_origin=command_origin,
                    vault=vault,
                    revalidate_outer_flow=gate,
                )
                invocation_state, disposition = _validated_observe_invocation_result(result)
            except Exception:
                invocation_state, disposition = (
                    ("unavailable", None) if persistence_denied else ("outcome_unknown", None)
                )
            if persistence_denied and invocation_state not in {
                "persistence_denied",
                "outcome_unknown",
                "unavailable",
            }:
                invocation_state, disposition = "unavailable", None

            lane = _observe_attempted_lane(
                participant=participant,
                operation_id=operation_id,
                invocation_state=invocation_state,
                disposition=disposition,
            )
            lanes.append(lane)
            outcome_unknown = outcome_unknown or invocation_state == "outcome_unknown"
            if gate.failure_state is not None:
                _append_unattempted_observe_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _observe_result(
                    "outcome_unknown" if outcome_unknown else gate.failure_state,
                    lanes=tuple(lanes),
                )

        return _observe_result(
            "outcome_unknown" if outcome_unknown else "completed",
            lanes=tuple(lanes),
        )
    finally:
        if cleanup_plan is not None:
            cleanup_plan._revoke()


def _invoke_memory_recall_profile_plan(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryRecallProfileCoordination,
    text_inputs: tuple[str, ...],
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryRecallFanoutResult:
    """Invoke one exact profile Recall plan without generic caller admission."""

    cleanup_owner = (
        prepared_owner if type(prepared_owner) is _PreparedMemoryRecallProfileCoordination else None
    )
    try:
        try:
            if cleanup_owner is None:
                raise ValueError
            cleanup_owner._claim_for_fanout()
            resolved_home, source_roots, final_plan, lane_custodies, lane_identities = (
                _validate_profile_structural_inputs(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=cleanup_owner,
                    command_origin=command_origin,
                    revalidate_outer_flow=revalidate_outer_flow,
                )
            )
            if type(text_inputs) is not tuple or not _is_canonical_uuid(parent_operation_id):
                raise ValueError
        except Exception:
            return _recall_result("unavailable", lanes=(), items=())
        if not final_plan.participants:
            return _recall_result("succeeded", lanes=(), items=())

        gate = _MemoryProfileOuterFlowGate(revalidate_outer_flow)
        lanes: list[_MemoryRecallFanoutLaneResult] = []
        items: list[_MemoryRecallAttributedItem] = []

        for index, (lane_custody, lane_identity) in enumerate(
            zip(lane_custodies, lane_identities, strict=True)
        ):
            participant_token, operation_id = lane_identity
            participant = final_plan.participants[index]
            if not _profile_lane_owner_is_live(cleanup_owner, lane_custody):
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index:],
                )
                return _recall_result("unavailable", lanes=tuple(lanes), items=())
            gate_state = gate()
            if gate_state is not None:
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index:],
                )
                return _recall_result(gate_state, lanes=tuple(lanes), items=())

            try:
                result = _invoke_memory_recall_profile_participant(
                    app_home=resolved_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=cleanup_owner,
                    lane_custody=lane_custody,
                    participant=participant_token,
                    operation_id=operation_id,
                    text_inputs=text_inputs,
                    parent_operation_id=parent_operation_id,
                    command_origin=command_origin,
                    vault=vault,
                    revalidate_outer_flow=gate,
                )
                invocation_state, text_items = _validated_recall_invocation_result(result)
            except Exception:
                invocation_state, text_items = "unavailable", ()

            lane = _recall_attempted_lane(
                participant=participant,
                operation_id=operation_id,
                invocation_state=invocation_state,
                text_items=text_items,
            )
            lanes.append(lane)
            if not _profile_lane_owner_is_live(cleanup_owner, lane_custody):
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _recall_result(
                    "outcome_unknown" if invocation_state == "outcome_unknown" else "unavailable",
                    lanes=tuple(lanes),
                    items=(),
                )

            if invocation_state == "succeeded":
                gate_state = gate()
                if gate_state is not None:
                    _append_unattempted_recall_lanes(
                        lanes,
                        final_plan.participants[index + 1 :],
                    )
                    return _recall_result(
                        gate_state,
                        lanes=tuple(lanes),
                        items=(),
                    )
                if not _profile_lane_owner_is_live(cleanup_owner, lane_custody):
                    _append_unattempted_recall_lanes(
                        lanes,
                        final_plan.participants[index + 1 :],
                    )
                    return _recall_result(
                        "unavailable",
                        lanes=tuple(lanes),
                        items=(),
                    )
                items.extend(
                    _attributed_recall_items(
                        participant=participant,
                        operation_id=operation_id,
                        text_items=text_items,
                    )
                )
                continue

            if gate.failure_state is not None:
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _recall_result(
                    gate.failure_state,
                    lanes=tuple(lanes),
                    items=(),
                )
            if participant.selection.participant_required:
                _append_unattempted_recall_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _recall_result(
                    _required_recall_failure_state(invocation_state),
                    lanes=tuple(lanes),
                    items=(),
                )

        gate_state = gate()
        if gate_state is not None:
            return _recall_result(gate_state, lanes=tuple(lanes), items=())
        if not _profile_lane_owner_is_live(cleanup_owner, lane_custodies[-1]):
            return _recall_result("unavailable", lanes=tuple(lanes), items=())
        return _recall_result(
            "succeeded",
            lanes=tuple(lanes),
            items=tuple(items),
        )
    finally:
        if cleanup_owner is not None:
            cleanup_owner._revoke()


def _invoke_memory_observe_profile_plan(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    envelope: _SealedMemoryObserveEnvelope,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveFanoutResult:
    """Invoke every exact profile Observe lane unless the owning flow fails."""

    cleanup_owner = (
        prepared_owner
        if type(prepared_owner) is _PreparedMemoryObserveProfileCoordination
        else None
    )
    try:
        try:
            if cleanup_owner is None:
                raise ValueError
            cleanup_owner._claim_for_fanout()
            resolved_home, source_roots, final_plan, lane_custodies, lane_identities = (
                _validate_profile_structural_inputs(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=cleanup_owner,
                    command_origin=command_origin,
                    revalidate_outer_flow=revalidate_outer_flow,
                )
            )
            if type(envelope) is not _SealedMemoryObserveEnvelope:
                raise ValueError
            envelope.__post_init__()
        except Exception:
            return _observe_result("unavailable", lanes=())
        if not final_plan.participants:
            return _observe_result("completed", lanes=())

        gate = _MemoryProfileOuterFlowGate(revalidate_outer_flow)
        lanes: list[_MemoryObserveFanoutLaneResult] = []
        outcome_unknown = False

        for index, (lane_custody, lane_identity) in enumerate(
            zip(lane_custodies, lane_identities, strict=True)
        ):
            participant_token, operation_id = lane_identity
            participant = final_plan.participants[index]
            if not _profile_lane_owner_is_live(cleanup_owner, lane_custody):
                _append_unattempted_observe_lanes(
                    lanes,
                    final_plan.participants[index:],
                )
                return _observe_result(
                    "outcome_unknown" if outcome_unknown else "unavailable",
                    lanes=tuple(lanes),
                )
            persistence_denied = _observe_participant_omits_persistence(participant)
            if not persistence_denied:
                gate_state = gate()
                if gate_state is not None:
                    _append_unattempted_observe_lanes(
                        lanes,
                        final_plan.participants[index:],
                    )
                    return _observe_result(
                        "outcome_unknown" if outcome_unknown else gate_state,
                        lanes=tuple(lanes),
                    )

            try:
                result = _invoke_memory_observe_profile_participant(
                    app_home=resolved_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=cleanup_owner,
                    lane_custody=lane_custody,
                    participant=participant_token,
                    operation_id=operation_id,
                    envelope=envelope,
                    command_origin=command_origin,
                    vault=vault,
                    revalidate_outer_flow=gate,
                )
                invocation_state, disposition = _validated_observe_invocation_result(result)
            except Exception:
                invocation_state, disposition = (
                    ("unavailable", None) if persistence_denied else ("outcome_unknown", None)
                )
            if persistence_denied and invocation_state not in {
                "persistence_denied",
                "outcome_unknown",
                "unavailable",
            }:
                invocation_state, disposition = "unavailable", None

            lane = _observe_attempted_lane(
                participant=participant,
                operation_id=operation_id,
                invocation_state=invocation_state,
                disposition=disposition,
            )
            lanes.append(lane)
            outcome_unknown = outcome_unknown or invocation_state == "outcome_unknown"
            if not _profile_lane_owner_is_live(cleanup_owner, lane_custody):
                _append_unattempted_observe_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _observe_result(
                    "outcome_unknown" if outcome_unknown else "unavailable",
                    lanes=tuple(lanes),
                )
            if gate.failure_state is not None:
                _append_unattempted_observe_lanes(
                    lanes,
                    final_plan.participants[index + 1 :],
                )
                return _observe_result(
                    "outcome_unknown" if outcome_unknown else gate.failure_state,
                    lanes=tuple(lanes),
                )

        return _observe_result(
            "outcome_unknown" if outcome_unknown else "completed",
            lanes=tuple(lanes),
        )
    finally:
        if cleanup_owner is not None:
            cleanup_owner._revoke()
