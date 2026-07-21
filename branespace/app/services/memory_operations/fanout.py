from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from branespace.app.services.memory_operations.active_generation_pins import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _AdmittedMemoryObservePlan,
    _AdmittedMemoryRecallPlan,
    _MemoryObserveProfileLaneExecutionCustody,
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory_operations.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory_operations.observations import (
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory_operations.observe_invocations import (
    _invoke_memory_observe_participant,
    _invoke_memory_observe_profile_participant,
    _MemoryObserveParticipantInvocationResult,
)
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
    revalidate_prepared_memory_observe_plan,
    revalidate_prepared_memory_recall_plan,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory_operations.recall_invocations import (
    _invoke_memory_recall_participant,
    _invoke_memory_recall_profile_participant,
    _MemoryRecallParticipantInvocationResult,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory_operations import (
    MemoryObserveResponse,
    MemoryRecallResponse,
)
from branespace.kernel.ports.secrets import SecretVault

__all__: tuple[str, ...] = ()

_RECALL_FANOUT_REASONS = {
    "succeeded": "Memory recall fan-out succeeded.",
    "failed": "Memory recall fan-out failed.",
    "authority_denied": "Memory recall fan-out authority denied.",
    "unavailable": "Memory recall fan-out unavailable.",
    "outcome_unknown": "Memory recall fan-out outcome is unknown.",
}
_OBSERVE_FANOUT_REASONS = {
    "completed": "Memory observe fan-out completed.",
    "authority_denied": "Memory observe fan-out authority denied.",
    "unavailable": "Memory observe fan-out unavailable.",
    "outcome_unknown": "Memory observe fan-out outcome is unknown.",
}
_RECALL_LANE_STATES = frozenset(
    {"contributed", "valid_empty", "optional_failed", "failed", "unattempted"}
)
_OBSERVE_LANE_STATES = frozenset(
    {"observed", "persistence_denied", "failed", "outcome_unknown", "unattempted"}
)
_RECALL_INVOCATION_STATES = frozenset(
    {
        "succeeded",
        "authority_denied",
        "unavailable",
        "request_invalid",
        "provider_failed",
        "response_invalid",
        "reveal_denied",
        "outcome_unknown",
    }
)
_OBSERVE_INVOCATION_STATES = frozenset(
    {
        "succeeded",
        "persistence_denied",
        "authority_denied",
        "unavailable",
        "request_invalid",
        "provider_failed",
        "response_invalid",
        "outcome_unknown",
    }
)
_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
_OUTER_AUTHORITY_DENIED = "authority_denied"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallAttributedItem:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    lane_operation_id: str
    item_ordinal: int
    text: str = field(repr=False)

    def __post_init__(self) -> None:
        if (
            not _valid_identity(self.provider_id)
            or not _valid_identity(self.provider_plugin_id)
            or type(self.participant_ordinal) is not int
            or self.participant_ordinal < 0
            or not _is_canonical_uuid(self.lane_operation_id)
            or type(self.item_ordinal) is not int
            or self.item_ordinal < 0
            or type(self.text) is not str
            or not self.text
        ):
            raise ValueError("Memory recall attributed item unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallFanoutLaneResult:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    lane_state: str
    invocation_state: str | None
    lane_operation_id: str | None
    item_count: int

    def __post_init__(self) -> None:
        attempted = self.lane_state != "unattempted"
        if (
            not _valid_identity(self.provider_id)
            or not _valid_identity(self.provider_plugin_id)
            or type(self.participant_ordinal) is not int
            or self.participant_ordinal < 0
            or type(self.participant_required) is not bool
            or type(self.lane_state) is not str
            or self.lane_state not in _RECALL_LANE_STATES
            or type(self.item_count) is not int
            or self.item_count < 0
            or (
                attempted
                and (
                    type(self.invocation_state) is not str
                    or self.invocation_state not in _RECALL_INVOCATION_STATES
                    or not _is_canonical_uuid(self.lane_operation_id)
                )
            )
            or (
                not attempted
                and (
                    self.invocation_state is not None
                    or self.lane_operation_id is not None
                    or self.item_count != 0
                )
            )
            or (
                self.lane_state == "contributed"
                and (self.invocation_state != "succeeded" or self.item_count < 1)
            )
            or (
                self.lane_state == "valid_empty"
                and (self.invocation_state != "succeeded" or self.item_count != 0)
            )
            or (
                self.lane_state == "optional_failed"
                and (
                    self.participant_required
                    or self.invocation_state == "succeeded"
                    or self.item_count != 0
                )
            )
            or (
                self.lane_state == "failed"
                and (self.invocation_state == "succeeded" or self.item_count != 0)
            )
        ):
            raise ValueError("Memory recall fan-out lane unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallFanoutResult:
    fanout_state: str
    fanout_reason: str
    lanes: tuple[_MemoryRecallFanoutLaneResult, ...]
    items: tuple[_MemoryRecallAttributedItem, ...] = field(repr=False)

    def __post_init__(self) -> None:
        expected_reason = (
            _RECALL_FANOUT_REASONS.get(self.fanout_state)
            if type(self.fanout_state) is str
            else None
        )
        if (
            expected_reason is None
            or type(self.fanout_reason) is not str
            or self.fanout_reason != expected_reason
            or type(self.lanes) is not tuple
            or any(type(lane) is not _MemoryRecallFanoutLaneResult for lane in self.lanes)
            or type(self.items) is not tuple
            or any(type(item) is not _MemoryRecallAttributedItem for item in self.items)
            or (self.fanout_state != "succeeded" and self.items)
            or (
                self.fanout_state == "succeeded"
                and any(lane.lane_state in {"failed", "unattempted"} for lane in self.lanes)
            )
            or (
                self.fanout_state == "succeeded"
                and not _recall_items_match_lanes(self.lanes, self.items)
            )
        ):
            raise ValueError("Memory recall fan-out unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveFanoutLaneResult:
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    lane_state: str
    invocation_state: str | None
    lane_operation_id: str | None
    disposition: str | None

    def __post_init__(self) -> None:
        attempted = self.lane_state != "unattempted"
        if (
            not _valid_identity(self.provider_id)
            or not _valid_identity(self.provider_plugin_id)
            or type(self.participant_ordinal) is not int
            or self.participant_ordinal < 0
            or type(self.participant_required) is not bool
            or type(self.lane_state) is not str
            or self.lane_state not in _OBSERVE_LANE_STATES
            or (
                attempted
                and (
                    type(self.invocation_state) is not str
                    or self.invocation_state not in _OBSERVE_INVOCATION_STATES
                    or not _is_canonical_uuid(self.lane_operation_id)
                )
            )
            or (
                not attempted
                and (
                    self.invocation_state is not None
                    or self.lane_operation_id is not None
                    or self.disposition is not None
                )
            )
            or (
                self.lane_state == "observed"
                and (
                    self.invocation_state != "succeeded"
                    or self.disposition not in {"retained", "declined"}
                )
            )
            or (
                self.lane_state == "persistence_denied"
                and (self.invocation_state != "persistence_denied" or self.disposition is not None)
            )
            or (
                self.lane_state == "outcome_unknown"
                and (self.invocation_state != "outcome_unknown" or self.disposition is not None)
            )
            or (
                self.lane_state == "failed"
                and (
                    self.invocation_state in {"succeeded", "persistence_denied", "outcome_unknown"}
                    or self.disposition is not None
                )
            )
        ):
            raise ValueError("Memory observe fan-out lane unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveFanoutResult:
    fanout_state: str
    fanout_reason: str
    lanes: tuple[_MemoryObserveFanoutLaneResult, ...]

    def __post_init__(self) -> None:
        expected_reason = (
            _OBSERVE_FANOUT_REASONS.get(self.fanout_state)
            if type(self.fanout_state) is str
            else None
        )
        if (
            expected_reason is None
            or type(self.fanout_reason) is not str
            or self.fanout_reason != expected_reason
            or type(self.lanes) is not tuple
            or any(type(lane) is not _MemoryObserveFanoutLaneResult for lane in self.lanes)
            or (
                self.fanout_state == "completed"
                and any(
                    lane.lane_state in {"outcome_unknown", "unattempted"} for lane in self.lanes
                )
            )
            or (
                self.fanout_state == "outcome_unknown"
                and not any(lane.lane_state == "outcome_unknown" for lane in self.lanes)
            )
        ):
            raise ValueError("Memory observe fan-out unavailable.")


class _MemoryPlanFlowGate:
    """Sticky exact-plan and owning-flow revalidation for one fan-out."""

    __slots__ = (
        "_app_home",
        "_failure_state",
        "_mounted_runtime",
        "_outer_revalidation",
        "_plan",
        "_plugin_source_roots",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        outer_revalidation: Callable[[], str | None],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = plugin_source_roots
        self._mounted_runtime = mounted_runtime
        self._plan = plan
        self._outer_revalidation = outer_revalidation
        self._failure_state: str | None = None

    @property
    def failure_state(self) -> str | None:
        return self._failure_state

    def __call__(self) -> str | None:
        if self._failure_state is not None:
            return self._failure_state
        try:
            self._revalidate_plan()
            outer_state = self._inspect_outer()
            if outer_state is not None:
                self._failure_state = outer_state
                return outer_state
            self._revalidate_plan()
        except Exception:
            self._failure_state = "unavailable"
        return self._failure_state

    def _revalidate_plan(self) -> None:
        runtime_snapshot = self._mounted_runtime.loading_result
        if type(self._plan) is PreparedMemoryRecallPlan:
            current = revalidate_prepared_memory_recall_plan(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                prepared=self._plan,
            )
        elif type(self._plan) is PreparedMemoryObservePlan:
            current = revalidate_prepared_memory_observe_plan(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                runtime_snapshot=runtime_snapshot,
                prepared=self._plan,
            )
        else:
            raise ValueError
        if current != self._plan:
            raise ValueError

    def _inspect_outer(self) -> str | None:
        try:
            state = self._outer_revalidation()
        except Exception:
            return "unavailable"
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callback_result(state)
            return "unavailable"
        if state is None:
            return None
        if type(state) is str and state == _OUTER_AUTHORITY_DENIED:
            return "authority_denied"
        return "unavailable"

    def __repr__(self) -> str:
        return "<Memory plan flow gate>"


class _MemoryProfileOuterFlowGate:
    """Sticky outer-flow checkpoint that never rederives a profile Memory plan."""

    __slots__ = ("_failure_state", "_outer_revalidation")

    def __init__(self, outer_revalidation: Callable[[], str | None]) -> None:
        if not callable(outer_revalidation):
            raise ValueError("Memory profile fan-out unavailable.")
        self._outer_revalidation = outer_revalidation
        self._failure_state: str | None = None

    @property
    def failure_state(self) -> str | None:
        return self._failure_state

    def __call__(self) -> str | None:
        if self._failure_state is not None:
            return self._failure_state
        try:
            state = self._outer_revalidation()
        except Exception:
            self._failure_state = "unavailable"
            return self._failure_state
        if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
            _close_escaped_callback_result(state)
            self._failure_state = "unavailable"
        elif state is None:
            return None
        elif type(state) is str and state == _OUTER_AUTHORITY_DENIED:
            self._failure_state = "authority_denied"
        else:
            self._failure_state = "unavailable"
        return self._failure_state

    def __repr__(self) -> str:
        return "<Memory profile outer-flow gate>"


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
            participant, operation_id = lane_identity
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
                    participant=participant,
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
            participant, operation_id = lane_identity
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
                    participant=participant,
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


def _validate_profile_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryRecallProfileCoordination
    | _PreparedMemoryObserveProfileCoordination,
    command_origin: str,
    revalidate_outer_flow: Callable[[], str | None],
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
        or command_origin not in _COMMAND_ORIGINS
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError

    final_plan = prepared_owner._plan_for_fanout()
    lane_custodies = prepared_owner._ordered_lane_execution_custodies_for_fanout()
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
    if (
        type(final_plan) is not plan_type
        or type(lane_custodies) is not tuple
        or len(lane_custodies) != len(final_plan.participants)
        or any(type(lane) is not lane_type for lane in lane_custodies)
    ):
        raise ValueError
    plan_type.__post_init__(final_plan)

    identities: list[
        tuple[PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant, str]
    ] = []
    for participant, lane_custody in zip(
        final_plan.participants,
        lane_custodies,
        strict=True,
    ):
        lane_participant, operation_id = lane_custody._participant_and_operation_nonce_for_fanout(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
        )
        if (
            type(lane_participant) is not participant_type
            or lane_participant is not participant
            or not _is_canonical_uuid(operation_id)
        ):
            raise ValueError
        identities.append((lane_participant, operation_id))
    return (
        resolved_home,
        tuple(Path(root) for root in plugin_source_roots),
        final_plan,
        lane_custodies,
        tuple(identities),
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
    participants: tuple[PreparedMemoryRecallParticipant, ...],
) -> None:
    lanes.extend(
        _MemoryRecallFanoutLaneResult(
            **_lane_identity(participant),
            lane_state="unattempted",
            invocation_state=None,
            lane_operation_id=None,
            item_count=0,
        )
        for participant in participants
    )


def _append_unattempted_observe_lanes(
    lanes: list[_MemoryObserveFanoutLaneResult],
    participants: tuple[PreparedMemoryObserveParticipant, ...],
) -> None:
    lanes.extend(
        _MemoryObserveFanoutLaneResult(
            **_lane_identity(participant),
            lane_state="unattempted",
            invocation_state=None,
            lane_operation_id=None,
            disposition=None,
        )
        for participant in participants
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


def _recall_items_match_lanes(
    lanes: tuple[_MemoryRecallFanoutLaneResult, ...],
    items: tuple[_MemoryRecallAttributedItem, ...],
) -> bool:
    expected = tuple(
        (
            lane.provider_id,
            lane.provider_plugin_id,
            lane.participant_ordinal,
            lane.lane_operation_id,
            item_ordinal,
        )
        for lane in lanes
        if lane.lane_state == "contributed"
        for item_ordinal in range(lane.item_count)
    )
    actual = tuple(
        (
            item.provider_id,
            item.provider_plugin_id,
            item.participant_ordinal,
            item.lane_operation_id,
            item.item_ordinal,
        )
        for item in items
    )
    return actual == expected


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


def _valid_identity(value: object) -> bool:
    return type(value) is str and bool(value) and value == value.strip()


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError, AttributeError, TypeError:
        return False


def _close_escaped_callback_result(result: object) -> None:
    if inspect.isasyncgen(result):
        pending_close = result.aclose()
        try:
            pending_close.send(None)
        except StopIteration:
            pass
        except Exception:
            pass
        finally:
            close = getattr(pending_close, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()
        return
    if inspect.iscoroutine(result) or inspect.isgenerator(result):
        with suppress(Exception):
            result.close()
