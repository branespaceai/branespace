from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryObserveProfileLaneExecutionCustody,
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _AdmittedMemoryObservePlan,
    _AdmittedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory.operation_invocations.fanout_types import (
    _COMMAND_ORIGINS,
    _OBSERVE_FANOUT_REASONS,
    _RECALL_FANOUT_REASONS,
    _is_canonical_uuid,
    _MemoryObserveFanoutLaneResult,
    _MemoryObserveFanoutResult,
    _MemoryRecallAttributedItem,
    _MemoryRecallFanoutLaneResult,
    _MemoryRecallFanoutResult,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _MemoryObserveParticipantInvocationResult,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _MemoryRecallParticipantInvocationResult,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.memory.memory_operations import (
    MemoryObserveResponse,
    MemoryRecallResponse,
)

__all__: tuple[str, ...] = ()


def _validate_profile_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryRecallProfileCoordination
    | _PreparedMemoryObserveProfileCoordination,
    command_origin: str,
    revalidate_outer_flow: Callable[[], str | None],
    runtime_observation=None,
    preparing_intent=False,
) -> tuple[
    Path,
    tuple[Path, ...],
    PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    tuple[
        _MemoryRecallProfileLaneExecutionCustody | _MemoryObserveProfileLaneExecutionCustody,
        ...,
    ],
    tuple[
        tuple[PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant, str],
        ...,
    ],
]:
    if not isinstance(app_home, Path):
        raise ValueError
    resolved_home = resolve_home(app_home)
    if (
        type(plugin_source_roots) is not tuple
        or not plugin_source_roots
        or any(not isinstance(root, Path) or not root.is_dir() for root in plugin_source_roots)
        or len({root.resolve() for root in plugin_source_roots}) != len(plugin_source_roots)
        or type(mounted_runtime) is not MountedPluginRuntime
        or type(command_origin) is not str
        or command_origin not in (*_COMMAND_ORIGINS, "remote.channel")
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError

    if type(prepared_owner) is _PreparedMemoryRecallProfileCoordination:
        plan_type = PreparedMemoryRecallPlan
        participant_type = PreparedMemoryRecallParticipant
        lane_type = _MemoryRecallProfileLaneExecutionCustody
    elif type(prepared_owner) is _PreparedMemoryObserveProfileCoordination:
        plan_type = PreparedMemoryObservePlan
        participant_type = PreparedMemoryObserveParticipant
        lane_type = _MemoryObserveProfileLaneExecutionCustody
    else:
        raise ValueError
    if command_origin == "remote.channel":
        prepared_owner._require_remote_channel_origin()
    final_plan, lane_custodies, identities = prepared_owner._fanout_inputs(
        runtime_observation=runtime_observation,
        preparing_intent=preparing_intent,
    )
    snapshot = prepared_owner._plan_snapshot()
    participants = final_plan.participants if snapshot is None else snapshot.participant_tokens
    if (
        type(final_plan) is not plan_type
        or type(lane_custodies) is not tuple
        or type(identities) is not tuple
        or len(identities) != len(lane_custodies)
        or len(lane_custodies) != len(participants)
        or any(type(lane) is not lane_type for lane in lane_custodies)
    ):
        raise ValueError
    if snapshot is None:
        plan_type.__post_init__(final_plan)

    for participant, identity in zip(participants, identities, strict=True):
        if type(identity) is not tuple or len(identity) != 2:
            raise ValueError
        lane_participant, operation_id = identity
        if (
            type(lane_participant) is not participant_type
            or lane_participant is not participant
            or not _is_canonical_uuid(operation_id)
        ):
            raise ValueError
    return (
        resolved_home,
        tuple(Path(root) for root in plugin_source_roots),
        final_plan if snapshot is None else snapshot._materialize(),
        lane_custodies,
        identities,
    )


def _profile_lane_owner_is_live(
    prepared_owner: _PreparedMemoryRecallProfileCoordination
    | _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody
    | _MemoryObserveProfileLaneExecutionCustody,
) -> bool:
    """Check plan-wide static ownership without sweeping sibling currentness."""

    try:
        prepared_owner._revalidate_profile_lane_execution_owner(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            lane_custody=lane_custody,
        )
        return True
    except Exception:
        return False


def _validate_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    plan: _AdmittedMemoryRecallPlan | _AdmittedMemoryObservePlan,
    command_origin: str,
    revalidate_outer_flow: Callable[[], str | None],
) -> tuple[Path, tuple[Path, ...], PreparedMemoryRecallPlan | PreparedMemoryObservePlan]:
    if not isinstance(app_home, Path):
        raise ValueError
    resolved_home = resolve_home(app_home)
    if (
        type(plugin_source_roots) is not tuple
        or any(not isinstance(root, Path) or not root.is_dir() for root in plugin_source_roots)
        or type(mounted_runtime) is not MountedPluginRuntime
        or type(plan) not in {_AdmittedMemoryRecallPlan, _AdmittedMemoryObservePlan}
        or type(command_origin) is not str
        or command_origin not in _COMMAND_ORIGINS
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError
    plan.__post_init__()
    final_plan = plan.plan
    if type(plan) is _AdmittedMemoryRecallPlan:
        PreparedMemoryRecallPlan.__post_init__(final_plan)
    else:
        PreparedMemoryObservePlan.__post_init__(final_plan)
    return resolved_home, tuple(Path(root) for root in plugin_source_roots), final_plan


def _validated_recall_invocation_result(
    result: object,
) -> tuple[str, tuple[str, ...]]:
    if type(result) is not _MemoryRecallParticipantInvocationResult:
        raise ValueError
    _MemoryRecallParticipantInvocationResult.__post_init__(result)
    if result.invocation_state != "succeeded":
        return result.invocation_state, ()
    if type(result.response) is not MemoryRecallResponse:
        raise ValueError
    response = MemoryRecallResponse.from_payload(result.response.payload)
    return result.invocation_state, response.text_items


def _validated_observe_invocation_result(
    result: object,
) -> tuple[str, str | None]:
    if type(result) is not _MemoryObserveParticipantInvocationResult:
        raise ValueError
    _MemoryObserveParticipantInvocationResult.__post_init__(result)
    if result.invocation_state != "succeeded":
        return result.invocation_state, None
    if type(result.response) is not MemoryObserveResponse:
        raise ValueError
    response = MemoryObserveResponse.from_payload(result.response.payload)
    return result.invocation_state, response.disposition


def _observe_participant_omits_persistence(
    participant: PreparedMemoryObserveParticipant,
) -> bool:
    try:
        return not _resolve_memory_observe_execution_profile(
            participant=participant
        ).persistence_admitted
    except Exception:
        return False


def _recall_attempted_lane(
    *,
    participant: PreparedMemoryRecallParticipant,
    operation_id: str,
    invocation_state: str,
    text_items: tuple[str, ...],
) -> _MemoryRecallFanoutLaneResult:
    if invocation_state == "succeeded":
        lane_state = "contributed" if text_items else "valid_empty"
    elif participant.selection.participant_required:
        lane_state = "failed"
    else:
        lane_state = "optional_failed"
    return _MemoryRecallFanoutLaneResult(
        **_lane_identity(participant),
        lane_state=lane_state,
        invocation_state=invocation_state,
        lane_operation_id=operation_id,
        item_count=len(text_items),
    )


def _observe_attempted_lane(
    *,
    participant: PreparedMemoryObserveParticipant,
    operation_id: str,
    invocation_state: str,
    disposition: str | None,
) -> _MemoryObserveFanoutLaneResult:
    lane_state = {
        "succeeded": "observed",
        "persistence_denied": "persistence_denied",
        "outcome_unknown": "outcome_unknown",
    }.get(invocation_state, "failed")
    return _MemoryObserveFanoutLaneResult(
        **_lane_identity(participant),
        lane_state=lane_state,
        invocation_state=invocation_state,
        lane_operation_id=operation_id,
        disposition=disposition,
    )


def _attributed_recall_items(
    *,
    participant: PreparedMemoryRecallParticipant,
    operation_id: str,
    text_items: tuple[str, ...],
) -> tuple[_MemoryRecallAttributedItem, ...]:
    return tuple(
        _MemoryRecallAttributedItem(
            provider_id=participant.provider.provider_id,
            provider_plugin_id=participant.provider.provider_plugin_id,
            participant_ordinal=participant.selection.participant_ordinal,
            lane_operation_id=operation_id,
            item_ordinal=item_ordinal,
            text=text,
        )
        for item_ordinal, text in enumerate(text_items)
    )


def _append_unattempted_recall_lanes(
    lanes: list[_MemoryRecallFanoutLaneResult],
    all_participants: tuple[PreparedMemoryRecallParticipant, ...],
) -> None:
    lanes.extend(
        _MemoryRecallFanoutLaneResult(
            **_lane_identity(participant),
            lane_state="unattempted",
            invocation_state=None,
            lane_operation_id=None,
            item_count=0,
        )
        for participant in all_participants[len(lanes) :]
    )


def _append_unattempted_observe_lanes(
    lanes: list[_MemoryObserveFanoutLaneResult],
    all_participants: tuple[PreparedMemoryObserveParticipant, ...],
) -> None:
    lanes.extend(
        _MemoryObserveFanoutLaneResult(
            **_lane_identity(participant),
            lane_state="unattempted",
            invocation_state=None,
            lane_operation_id=None,
            disposition=None,
        )
        for participant in all_participants[len(lanes) :]
    )


def _lane_identity(
    participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
) -> dict[str, object]:
    return {
        "provider_id": participant.provider.provider_id,
        "provider_plugin_id": participant.provider.provider_plugin_id,
        "participant_ordinal": participant.selection.participant_ordinal,
        "participant_required": participant.selection.participant_required,
    }


def _required_recall_failure_state(invocation_state: str) -> str:
    if invocation_state == "outcome_unknown":
        return "outcome_unknown"
    if invocation_state in {"authority_denied", "reveal_denied"}:
        return "authority_denied"
    if invocation_state == "unavailable":
        return "unavailable"
    return "failed"


def _recall_result(
    state: str,
    *,
    lanes: tuple[_MemoryRecallFanoutLaneResult, ...],
    items: tuple[_MemoryRecallAttributedItem, ...],
) -> _MemoryRecallFanoutResult:
    return _MemoryRecallFanoutResult(
        fanout_state=state,
        fanout_reason=_RECALL_FANOUT_REASONS[state],
        lanes=lanes,
        items=items,
    )


def _observe_result(
    state: str,
    *,
    lanes: tuple[_MemoryObserveFanoutLaneResult, ...],
) -> _MemoryObserveFanoutResult:
    return _MemoryObserveFanoutResult(
        fanout_state=state,
        fanout_reason=_OBSERVE_FANOUT_REASONS[state],
        lanes=lanes,
    )
