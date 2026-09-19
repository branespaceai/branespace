from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    Move,
    MoveState,
    RunState,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from tests.system.agents.runs.dynamic_callbacks.controller import (
    DynamicAgentCallbackController,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    PreparedDynamicAgentOperation,
)

PROOF_JOB_TYPE = "tests.dynamic_agent_callback.job"
PROOF_MOVE_TYPE = "tests.dynamic_agent_callback.move"
PROOF_EVENT_SOURCE = "tests.dynamic_agent_callback"
PROOF_INTENT_EVENT_TYPE = "tests.dynamic_agent_callback.model_intent"
PROOF_COMPLETION_EVENT_TYPE = "tests.dynamic_agent_callback.completed"
PROOF_FAILURE_EVENT_TYPE = "tests.dynamic_agent_callback.failed"
PROOF_RELATION_TYPE = "tests.dynamic_agent_callback.move_model_chain"

PROOF_COMPLETED_REASON = "dynamic callback proof completed."
PROOF_FAILED_REASON = "dynamic callback proof failed."
PROOF_OUTCOME_UNKNOWN_REASON = "dynamic callback proof outcome unknown."
PROOF_UNAVAILABLE_REASON = "dynamic callback proof unavailable."
PROOF_ADMISSION_DENIED_REASON = "dynamic callback proof admission denied."


class DynamicAgentProofKnownFailure(RuntimeError):
    """Classifies a test-only failure whose preceding write rolled back."""


class DynamicAgentProofOutcomeUnknown(RuntimeError):
    """Classifies a write whose durable outcome cannot be inferred safely."""


@dataclass(frozen=True, slots=True)
class DynamicAgentProofLifecycle:
    job_id: str
    run_id: str


@dataclass(frozen=True, slots=True)
class DynamicAgentProofChildAttempt:
    move: Move
    child_invocation_id: str
    intent_event: Event
    started_event: Event
    terminal_event: Event
    trace_event: Event
    provider_result: Any
    validated: bool = False
    relation_id: str | None = None


@dataclass(frozen=True, slots=True)
class DynamicAgentProofInvocationResult:
    app_home: Path
    invocation_state: str
    invocation_reason: str
    job_id: str | None
    run_id: str | None
    move_ids: tuple[str, ...]
    completed_move_count: int

    def __post_init__(self) -> None:
        if self.invocation_state not in {
            "completed",
            "failed",
            "outcome_unknown",
            "unavailable",
            "admission_denied",
        }:
            raise ValueError("invocation_state is not supported by the proof fixture.")
        if type(self.completed_move_count) is not int or self.completed_move_count < 0:
            raise ValueError("completed_move_count must be a non-negative integer.")


class _DynamicAgentProofHostReadback:
    __slots__ = ()

    def _require_initialized_readback(self) -> None:
        lifecycle = self._required_lifecycle()
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.get_job(lifecycle.job_id)
            run = runtime.get_run(lifecycle.run_id)
            moves = runtime.list_moves_for_run(lifecycle.run_id)
        if (
            job is None
            or run is None
            or job.job_type != PROOF_JOB_TYPE
            or job.state is not JobState.RUNNING
            or job.payload != _proof_job_payload(self._prepared)
            or run.job_id != job.id
            or run.state is not RunState.RUNNING
            or moves
        ):
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)

    def _require_exact_child_attempt(
        self,
        attempt: DynamicAgentProofChildAttempt,
    ) -> None:
        if not (
            attempt.intent_event.sequence
            < attempt.started_event.sequence
            < attempt.terminal_event.sequence
            < attempt.trace_event.sequence
        ):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        lifecycle = self._required_lifecycle()
        expected_terminal_event_type = {
            "succeeded": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            "provider_failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
            "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        }.get(attempt.provider_result.invocation_state)
        expected_terminal_state = {
            "succeeded": "completed",
            "provider_failed": "failed",
            "response_invalid": "response_invalid",
        }.get(attempt.provider_result.invocation_state)
        selection = self._prepared.selection
        expected_authority = {
            "authority_scope_schema_id": self._prepared.model_authority_scope.schema_id,
            "authority_scope_digest": self._prepared.model_authority_scope.digest,
            "provider_class": selection.provider_class,
            "data_egress_class": selection.data_egress_class,
            "connection_type_id": selection.connection_type_id,
        }
        if (
            attempt.intent_event.event_type != PROOF_INTENT_EVENT_TYPE
            or attempt.intent_event.source != PROOF_EVENT_SOURCE
            or attempt.intent_event.actor_id != selection.agent_plugin_id
            or attempt.intent_event.payload
            != {
                "schema_version": 1,
                "job_id": lifecycle.job_id,
                "run_id": lifecycle.run_id,
                "move_id": attempt.move.id,
                "callback_ordinal": attempt.move.sequence,
                "child_model_invocation_id": attempt.child_invocation_id,
                "payload_persisted": False,
                "response_data_persisted": False,
            }
            or attempt.intent_event.payload.get("child_model_invocation_id")
            != attempt.child_invocation_id
            or attempt.started_event.event_type != MODEL_INVOCATION_STARTED_EVENT_TYPE
            or attempt.started_event.source != MODEL_INVOCATION_EVENT_SOURCE
            or attempt.started_event.actor_id != selection.agent_plugin_id
            or attempt.started_event.payload.get("invocation_id") != attempt.child_invocation_id
            or attempt.started_event.payload.get("caller_plugin_id") != selection.agent_plugin_id
            or attempt.started_event.payload.get("capability_name") != MODEL_INFER_CAPABILITY_NAME
            or attempt.started_event.payload.get("selected_provider_id")
            != selection.model_provider_id
            or attempt.started_event.payload.get("selected_provider_plugin_id")
            != selection.model_provider_plugin_id
            or attempt.started_event.payload.get("selected_model_id") != selection.model_id
            or any(
                attempt.started_event.payload.get(key) != value
                for key, value in expected_authority.items()
            )
            or attempt.terminal_event.event_type != expected_terminal_event_type
            or attempt.terminal_event.source != MODEL_INVOCATION_EVENT_SOURCE
            or attempt.terminal_event.actor_id != selection.agent_plugin_id
            or attempt.terminal_event.payload.get("invocation_id") != attempt.child_invocation_id
            or attempt.terminal_event.payload.get("caller_plugin_id") != selection.agent_plugin_id
            or attempt.terminal_event.payload.get("terminal_state") != expected_terminal_state
            or attempt.terminal_event.payload.get("capability_name") != MODEL_INFER_CAPABILITY_NAME
            or attempt.terminal_event.payload.get("selected_provider_id")
            != selection.model_provider_id
            or attempt.terminal_event.payload.get("selected_provider_plugin_id")
            != selection.model_provider_plugin_id
            or attempt.terminal_event.payload.get("selected_model_id") != selection.model_id
            or any(
                attempt.terminal_event.payload.get(key) != value
                for key, value in expected_authority.items()
            )
            or attempt.trace_event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            or attempt.trace_event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
            or attempt.trace_event.actor_id != selection.agent_plugin_id
            or attempt.trace_event.payload.get("invocation_id") != attempt.child_invocation_id
            or attempt.trace_event.payload.get("caller_plugin_id") != selection.agent_plugin_id
            or attempt.trace_event.payload.get("capability_name") != MODEL_INFER_CAPABILITY_NAME
            or attempt.trace_event.payload.get("selected_capability_name")
            != MODEL_INFER_CAPABILITY_NAME
            or attempt.trace_event.payload.get("selected_provider_id")
            != selection.model_provider_id
            or attempt.trace_event.payload.get("selected_provider_plugin_id")
            != selection.model_provider_plugin_id
            or attempt.trace_event.payload.get("selected_risk_class") != RiskClass.HIGH.value
            or attempt.trace_event.payload.get("invocation_state")
            != attempt.provider_result.invocation_state
            or attempt.trace_event.payload.get("invocation_reason")
            != attempt.provider_result.invocation_reason
            or any(
                event.payload.get("payload_persisted", False) is not False
                or event.payload.get("response_data_persisted", False) is not False
                for event in (
                    attempt.intent_event,
                    attempt.started_event,
                    attempt.terminal_event,
                    attempt.trace_event,
                )
            )
        ):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        with closing(connect_database(database_path(self.app_home))) as connection:
            events = SQLiteEventStore(connection)
            event_types = (
                PROOF_INTENT_EVENT_TYPE,
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            )
            candidates = events.list_events_by_type(event_types=event_types)
            exact = {
                attempt.intent_event.id: attempt.intent_event,
                attempt.started_event.id: attempt.started_event,
                attempt.terminal_event.id: attempt.terminal_event,
                attempt.trace_event.id: attempt.trace_event,
            }
            if any(events.get_event(event_id) != event for event_id, event in exact.items()):
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        intents = tuple(
            event
            for event in candidates
            if event.event_type == PROOF_INTENT_EVENT_TYPE
            and event.payload.get("child_model_invocation_id") == attempt.child_invocation_id
        )
        started = tuple(
            event
            for event in candidates
            if event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
            and event.payload.get("invocation_id") == attempt.child_invocation_id
        )
        terminal = tuple(
            event
            for event in candidates
            if event.event_type
            in {
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            }
            and event.payload.get("invocation_id") == attempt.child_invocation_id
        )
        traces = tuple(
            event
            for event in candidates
            if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            and event.payload.get("invocation_id") == attempt.child_invocation_id
        )
        if (
            intents != (attempt.intent_event,)
            or started != (attempt.started_event,)
            or terminal != (attempt.terminal_event,)
            or traces != (attempt.trace_event,)
        ):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

    def _require_relation_and_move_readback(
        self,
        attempt: DynamicAgentProofChildAttempt,
        *,
        relation_id: str,
        terminal_move_state: MoveState,
    ) -> None:
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            relations = SQLiteRelationStore(connection)
            move = runtime.get_move(attempt.move.id)
            relation = relations.get_relation(relation_id)
            cardinality = relations.list_relations_for_target_by_types(
                target_type=RelationTargetType.MOVE.value,
                target_id=attempt.move.id,
                relation_types=(PROOF_RELATION_TYPE,),
                limit=2,
            )
        if (
            move is None
            or move.state is not terminal_move_state
            or relation is None
            or relation.relation_type != PROOF_RELATION_TYPE
            or relation.participants != _proof_relation_participants(attempt)
            or cardinality != (relation,)
        ):
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)

    def _require_completed_prefix(self) -> None:
        moves = self._read_moves()
        if tuple(move.sequence for move in moves) != tuple(range(1, len(moves) + 1)):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        if any(move.state is not MoveState.COMPLETED for move in moves):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        if len(moves) != len(self._attempts):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        for move, attempt in zip(moves, self._attempts, strict=True):
            if move.id != attempt.move.id or not attempt.validated or attempt.relation_id is None:
                raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
            self._require_exact_child_attempt(attempt)
            self._require_relation_and_move_readback(
                attempt,
                relation_id=attempt.relation_id,
                terminal_move_state=MoveState.COMPLETED,
            )

    def _require_failure_prefix(self) -> None:
        moves = self._read_moves()
        if tuple(move.sequence for move in moves) != tuple(range(1, len(moves) + 1)):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        non_completed = tuple(move for move in moves if move.state is not MoveState.COMPLETED)
        if len(non_completed) > 1 or (non_completed and non_completed[0] != moves[-1]):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        attempts_by_move = {attempt.move.id: attempt for attempt in self._attempts}
        if len(attempts_by_move) != len(self._attempts):
            raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
        for move in moves:
            attempt = attempts_by_move.get(move.id)
            if move.state is MoveState.COMPLETED:
                if attempt is None or not attempt.validated or attempt.relation_id is None:
                    raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                self._require_exact_child_attempt(attempt)
                self._require_relation_and_move_readback(
                    attempt,
                    relation_id=attempt.relation_id,
                    terminal_move_state=MoveState.COMPLETED,
                )
            elif attempt is not None and attempt.validated:
                self._require_exact_child_attempt(attempt)
                if move.state is MoveState.FAILED:
                    if attempt.relation_id is None:
                        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)
                    self._require_relation_and_move_readback(
                        attempt,
                        relation_id=attempt.relation_id,
                        terminal_move_state=MoveState.FAILED,
                    )

    def _require_terminal_readback(
        self,
        *,
        job_state: JobState,
        run_state: RunState,
        closure_event_type: str,
    ) -> None:
        lifecycle = self._required_lifecycle()
        with closing(connect_database(database_path(self.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            job = runtime.get_job(lifecycle.job_id)
            run = runtime.get_run(lifecycle.run_id)
            closures = tuple(
                event
                for event in events.list_events_by_type(event_types=(closure_event_type,))
                if event.payload.get("job_id") == lifecycle.job_id
                and event.payload.get("run_id") == lifecycle.run_id
            )
            opposite_event_type = (
                PROOF_FAILURE_EVENT_TYPE
                if closure_event_type == PROOF_COMPLETION_EVENT_TYPE
                else PROOF_COMPLETION_EVENT_TYPE
            )
            opposite_closures = tuple(
                event
                for event in events.list_events_by_type(event_types=(opposite_event_type,))
                if event.payload.get("job_id") == lifecycle.job_id
                and event.payload.get("run_id") == lifecycle.run_id
            )
        expected_reason = (
            PROOF_COMPLETED_REASON
            if closure_event_type == PROOF_COMPLETION_EVENT_TYPE
            else PROOF_FAILED_REASON
        )
        if (
            job is None
            or run is None
            or job.job_type != PROOF_JOB_TYPE
            or job.state is not job_state
            or run.job_id != job.id
            or run.state is not run_state
            or len(closures) != 1
            or opposite_closures
            or closures[0].event_type != closure_event_type
            or closures[0].source != PROOF_EVENT_SOURCE
            or closures[0].payload != _proof_closure_payload(lifecycle, reason=expected_reason)
        ):
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)

    def _read_move(self, move_id: str) -> Move:
        with closing(connect_database(database_path(self.app_home))) as connection:
            move = SQLiteRuntimeStore(connection).get_move(move_id)
        if move is None:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON)
        return move

    def _read_moves(self) -> tuple[Move, ...]:
        lifecycle = self._required_lifecycle()
        with closing(connect_database(database_path(self.app_home))) as connection:
            return SQLiteRuntimeStore(connection).list_moves_for_run(lifecycle.run_id)

    def _required_lifecycle(self) -> DynamicAgentProofLifecycle:
        if self.lifecycle is None:
            raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON)
        return self.lifecycle

    def _required_controller(self) -> DynamicAgentCallbackController:
        if self._controller is None:
            raise DynamicAgentProofKnownFailure(PROOF_UNAVAILABLE_REASON)
        return self._controller

    def _attempt_for_move(
        self,
        move: Move | None,
    ) -> DynamicAgentProofChildAttempt | None:
        if move is None:
            return None
        matches = tuple(attempt for attempt in self._attempts if attempt.move.id == move.id)
        return matches[0] if len(matches) == 1 else None

    def _replace_attempt_relation(
        self,
        attempt: DynamicAgentProofChildAttempt,
        relation_id: str,
    ) -> None:
        replacement = replace(attempt, relation_id=relation_id)
        for index, candidate in enumerate(self._attempts):
            if candidate is attempt:
                self._attempts[index] = replacement
                return
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

    def _mark_attempt_validated(
        self,
        attempt: DynamicAgentProofChildAttempt,
    ) -> DynamicAgentProofChildAttempt:
        replacement = replace(attempt, validated=True)
        for index, candidate in enumerate(self._attempts):
            if candidate is attempt:
                self._attempts[index] = replacement
                return replacement
        raise DynamicAgentProofKnownFailure(PROOF_FAILED_REASON)

    def _fault(self, stage: str, callback_ordinal: int | None) -> None:
        if self._fault_hook is not None:
            self._fault_hook(stage, callback_ordinal)

    def _after_commit_fault(self, stage: str, callback_ordinal: int | None) -> None:
        try:
            self._fault(stage, callback_ordinal)
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc

    def _readback_fault(self, stage: str, callback_ordinal: int | None) -> None:
        try:
            self._fault(stage, callback_ordinal)
        except Exception as exc:
            raise DynamicAgentProofOutcomeUnknown(PROOF_OUTCOME_UNKNOWN_REASON) from exc


def _proof_job_payload(prepared: PreparedDynamicAgentOperation) -> Mapping[str, Any]:
    return {
        "schema_version": 1,
        "caller_plugin_id": prepared.selection.caller_plugin_id,
        "agent_plugin_id": prepared.selection.agent_plugin_id,
        "model_provider_id": prepared.selection.model_provider_id,
        "model_provider_plugin_id": prepared.selection.model_provider_plugin_id,
        "model_id": prepared.selection.model_id,
        "steward_plugin_id": prepared.selection.steward_plugin_id,
        "contract_id": prepared.selection.contract_id,
        "contract_digest": prepared.selection.contract_digest,
        "agent_manifest_digest": prepared.selection.agent_manifest_digest,
        "model_provider_manifest_digest": (prepared.selection.model_provider_manifest_digest),
        "model_provider_runtime_artifact_revision": (
            prepared.selection.model_provider_runtime_artifact_revision
        ),
        "provider_class": prepared.selection.provider_class,
        "data_egress_class": prepared.selection.data_egress_class,
        "connection_type_id": prepared.selection.connection_type_id,
        "binding_digest": prepared.binding_digest,
        "operation_authority_scope_schema_id": (
            prepared.authority_requirements.caller_operation_grant.authority_scope_schema_id
        ),
        "operation_authority_scope_digest": (
            prepared.authority_requirements.caller_operation_grant.authority_scope_digest
        ),
        "model_authority_scope_schema_id": prepared.model_authority_scope.schema_id,
        "model_authority_scope_digest": prepared.model_authority_scope.digest,
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _proof_closure_payload(
    lifecycle: DynamicAgentProofLifecycle,
    *,
    reason: str,
) -> Mapping[str, Any]:
    return {
        "schema_version": 1,
        "job_id": lifecycle.job_id,
        "run_id": lifecycle.run_id,
        "reason": reason,
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def _proof_relation_participants(
    attempt: DynamicAgentProofChildAttempt,
) -> tuple[RelationParticipant, ...]:
    return (
        RelationParticipant(
            role="move",
            target_type=RelationTargetType.MOVE,
            target_id=attempt.move.id,
            position=1,
        ),
        RelationParticipant(
            role="intent",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.intent_event.id,
            position=2,
        ),
        RelationParticipant(
            role="started",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.started_event.id,
            position=3,
        ),
        RelationParticipant(
            role="terminal",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.terminal_event.id,
            position=4,
        ),
        RelationParticipant(
            role="trace",
            target_type=RelationTargetType.EVENT,
            target_id=attempt.trace_event.id,
            position=5,
        ),
    )
