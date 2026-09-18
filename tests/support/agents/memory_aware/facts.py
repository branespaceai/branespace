from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    agent_run_memory_aware_failure_closure_payload,
    agent_run_memory_aware_job_metadata_payload,
    agent_run_memory_aware_model_inference_intent_payload,
    agent_run_memory_aware_move_metadata_payload,
    agent_run_memory_selection_recorded_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_relation_participants,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_JOB_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
    AGENT_RUN_MOVE_TYPE,
    AGENT_RUN_RISK_CLASS,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
    memory_operation_intent_payload,
    memory_operation_outcome_payload,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    Relation,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs.facts import (
    AGENT_RUN_COMPLETED_REASON,
    validate_agent_run_facts,
)
from tests.support.agents.runs.bindings import _profile

_CALLER_PLUGIN_ID = "ai.example.caller"
_CREATED_AT = "2026-07-22T00:00:00Z"


@dataclass
class _Runtime:
    job: Job
    run: Run
    move: Move

    def get_job(self, job_id: str) -> Job | None:
        return self.job if job_id == self.job.id else None

    def list_jobs(self) -> tuple[Job, ...]:
        return (self.job,)

    def list_runs_for_job(self, job_id: str) -> tuple[Run, ...]:
        return (self.run,) if job_id == self.job.id else ()

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]:
        return (self.move,) if run_id == self.run.id else ()


@dataclass
class _Events:
    values: list[Event]

    def list_events_by_type(self, *, event_types: tuple[str, ...]) -> tuple[Event, ...]:
        accepted = frozenset(event_types)
        return tuple(event for event in self.values if event.event_type in accepted)

    def get_event(self, event_id: str) -> Event | None:
        return next((event for event in self.values if event.id == event_id), None)


@dataclass
class _Relations:
    values: list[Relation]

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]:
        del limit
        accepted = frozenset(relation_types)
        return tuple(
            relation
            for relation in self.values
            if relation.relation_type in accepted
            and any(
                participant.target_type.value == target_type and participant.target_id == target_id
                for participant in relation.participants
            )
        )


@dataclass
class _Fixture:
    binding: AgentRunMemoryAwareBinding
    authority: AgentRunMemoryAwareAuthorityScope
    initiator: AgentRunInitiator
    invocation_id: str
    job: Job
    run: Run
    move: Move
    events: list[Event]
    relations: list[Relation] = field(default_factory=list)
    recall_operation_ids: dict[int, str] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        *,
        recall_required: tuple[bool, ...],
        observe_count: int = 0,
    ) -> _Fixture:
        binding, authority = _profile(
            recall_required=recall_required,
            observe_count=observe_count,
        )
        initiator = AgentRunInitiator.for_plugin(_CALLER_PLUGIN_ID)
        invocation_id = str(uuid.uuid4())
        job_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        move_id = str(uuid.uuid4())
        job_payload = agent_run_memory_aware_job_metadata_payload(
            agent_run_invocation_id=invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority,
        )
        move_payload = agent_run_memory_aware_move_metadata_payload(
            agent_run_invocation_id=invocation_id,
            binding=binding,
            authority_scope=authority,
        )
        job = Job(
            id=job_id,
            job_type=AGENT_RUN_JOB_TYPE,
            state=JobState.RUNNING,
            payload=job_payload,
            created_at=_CREATED_AT,
            updated_at=_CREATED_AT,
        )
        run = Run(
            id=run_id,
            job_id=job_id,
            state=RunState.RUNNING,
            created_at=_CREATED_AT,
            updated_at=_CREATED_AT,
        )
        move = Move(
            id=move_id,
            run_id=run_id,
            sequence=1,
            move_type=AGENT_RUN_MOVE_TYPE,
            state=MoveState.RUNNING,
            payload=move_payload,
            created_at=_CREATED_AT,
            updated_at=_CREATED_AT,
        )
        agent = job_payload["agent_provider_plugin_id"]
        lifecycle = [
            _event(
                1,
                JOB_CREATED_EVENT_TYPE,
                initiator.actor_id,
                RUNTIME_EVENT_SOURCE,
                {
                    "job_id": job_id,
                    "job_type": AGENT_RUN_JOB_TYPE,
                    "state": "queued",
                    "payload": dict(job_payload),
                },
            ),
            _event(
                2,
                JOB_STATE_CHANGED_EVENT_TYPE,
                initiator.actor_id,
                RUNTIME_EVENT_SOURCE,
                {"job_id": job_id, "from_state": "queued", "to_state": "running"},
            ),
            _event(
                3,
                RUN_CREATED_EVENT_TYPE,
                agent,
                RUNTIME_EVENT_SOURCE,
                {"run_id": run_id, "job_id": job_id, "state": "queued"},
            ),
            _event(
                4,
                RUN_STATE_CHANGED_EVENT_TYPE,
                agent,
                RUNTIME_EVENT_SOURCE,
                {
                    "run_id": run_id,
                    "job_id": job_id,
                    "from_state": "queued",
                    "to_state": "running",
                },
            ),
            _event(
                5,
                MOVE_CREATED_EVENT_TYPE,
                agent,
                RUNTIME_EVENT_SOURCE,
                {
                    "move_id": move_id,
                    "run_id": run_id,
                    "sequence": 1,
                    "move_type": AGENT_RUN_MOVE_TYPE,
                    "state": "pending",
                    "payload": dict(move_payload),
                },
            ),
            _event(
                6,
                MOVE_STATE_CHANGED_EVENT_TYPE,
                agent,
                RUNTIME_EVENT_SOURCE,
                {
                    "move_id": move_id,
                    "run_id": run_id,
                    "from_state": "pending",
                    "to_state": "running",
                },
            ),
        ]
        return cls(
            binding=binding,
            authority=authority,
            initiator=initiator,
            invocation_id=invocation_id,
            job=job,
            run=run,
            move=move,
            events=lifecycle,
        )

    @property
    def identity(self):
        from branespace.kernel.services.agent_runs.facts import AgentRunLifecycleIdentity

        return AgentRunLifecycleIdentity(
            agent_run_invocation_id=self.invocation_id,
            job_id=self.job.id,
            run_id=self.run.id,
            move_id=self.move.id,
        )

    def validate(self):
        return validate_agent_run_facts(
            runtime=_Runtime(self.job, self.run, self.move),
            events=_Events(self.events),
            relations=_Relations(self.relations),
            job_id=self.job.id,
        )

    def append(
        self,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        event = _event(len(self.events) + 1, event_type, actor_id, source, payload)
        self.events.append(event)
        return event

    def recall_binding(self, ordinal: int) -> MemoryRecallBinding:
        entry = self.binding.payload["memory_recall_providers"][ordinal]
        return MemoryRecallBinding.from_payload(entry["binding"])

    def append_recall_intent(self, ordinal: int, *, actor_id: str | None = None) -> Event:
        binding = self.recall_binding(ordinal)
        scope = MemoryRecallAuthorityScope.from_binding(binding)
        operation_id = self.recall_operation_ids.setdefault(ordinal, str(uuid.uuid4()))
        return self.append(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"] if actor_id is None else actor_id,
            MEMORY_OPERATION_EVENT_SOURCE,
            memory_operation_intent_payload(
                operation_id=operation_id,
                parent_operation_id=self.invocation_id,
                binding=binding,
                authority_scope=scope,
            ),
        )

    def append_recall_outcome(
        self,
        ordinal: int,
        *,
        outcome_state: str,
        recall_item_count: int | None = None,
    ) -> Event:
        binding = self.recall_binding(ordinal)
        scope = MemoryRecallAuthorityScope.from_binding(binding)
        reason = (
            MEMORY_RECALL_SUCCEEDED_REASON
            if outcome_state == "success"
            else (
                MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON
                if outcome_state == "outcome_unknown"
                else MEMORY_OPERATION_PROVIDER_FAILED_REASON
            )
        )
        return self.append(
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            memory_operation_outcome_payload(
                operation_id=self.recall_operation_ids[ordinal],
                parent_operation_id=self.invocation_id,
                binding=binding,
                authority_scope=scope,
                outcome_state=outcome_state,
                outcome_reason=reason,
                recall_item_count=recall_item_count,
                observe_disposition=None,
            ),
        )

    def selection_slot(
        self,
        ordinal: int,
        state: str,
        *,
        recalled: int = 0,
        selected: int = 0,
    ) -> Mapping[str, Any]:
        nested = self.binding.payload["memory_recall_providers"][ordinal]["binding"]
        provider = nested["provider"]
        participant = nested["participant"]
        return {
            "provider_id": provider["provider_id"],
            "provider_plugin_id": provider["provider_plugin_id"],
            "participant_ordinal": ordinal,
            "participant_required": participant["required"],
            "slot_state": state,
            "recalled_item_count": recalled,
            "selected_item_count": selected,
        }

    def append_selection(
        self,
        *,
        recall_attempted: bool,
        slots: tuple[Mapping[str, Any], ...],
    ) -> Event:
        return self.append(
            AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            AGENT_RUN_EVENT_SOURCE,
            agent_run_memory_selection_recorded_payload(
                agent_run_invocation_id=self.invocation_id,
                job_id=self.job.id,
                run_id=self.run.id,
                move_id=self.move.id,
                binding=self.binding,
                authority_scope=self.authority,
                recall_attempted=recall_attempted,
                base_block_count=1,
                selected_base_block_count=1,
                memory_recall_slots=slots,
            ),
        )

    def append_model_intent(self, *, selection_event_id: str) -> Event:
        return self.append(
            AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            AGENT_RUN_EVENT_SOURCE,
            agent_run_memory_aware_model_inference_intent_payload(
                agent_run_invocation_id=self.invocation_id,
                child_model_invocation_id=str(uuid.uuid4()),
                job_id=self.job.id,
                run_id=self.run.id,
                move_id=self.move.id,
                memory_selection_event_id=selection_event_id,
                initiator=self.initiator,
                binding=self.binding,
                authority_scope=self.authority,
            ),
        )

    def append_successful_model_chain(self, *, selection_event_id: str) -> None:
        intent = self.append_model_intent(selection_event_id=selection_event_id)
        child_id = intent.payload["child_model_invocation_id"]
        model = self.binding.payload["model_provider"]
        common = {
            "invocation_id": child_id,
            "caller_plugin_id": self.job.payload["agent_provider_plugin_id"],
            "capability_name": MODEL_INFER_CAPABILITY_NAME,
            "selected_provider_id": model["provider_id"],
            "selected_provider_plugin_id": model["provider_plugin_id"],
            "selected_model_id": self.binding.payload["selected_model_id"],
            "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
            "provider_class": model["provider_class"],
            "data_egress_class": model["data_egress_class"],
            "connection_type_id": model["connection_type_id"],
            "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            "authority_scope_digest": self.move.payload["model_authority_scope_digest"],
            "payload_persisted": False,
            "response_data_persisted": False,
        }
        started = self.append(
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            MODEL_INVOCATION_EVENT_SOURCE,
            model_invocation_started_payload(
                command_name="kernel.capability_invocations.invoke",
                command_origin=self.initiator.command_origin,
                **common,
            ),
        )
        terminal = self.append(
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            MODEL_INVOCATION_EVENT_SOURCE,
            model_invocation_terminal_payload(
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                usage_summary={},
                provider_trace_summary={},
                **common,
            ),
        )
        child_trace = self.append(
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            capability_invocation_trace_payload(
                invocation_id=child_id,
                command_name="kernel.capability_invocations.invoke",
                command_origin=self.initiator.command_origin,
                caller_plugin_id=self.job.payload["agent_provider_plugin_id"],
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                requested_provider_id=model["provider_id"],
                selected_provider_id=model["provider_id"],
                selected_provider_plugin_id=model["provider_plugin_id"],
                selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
                selected_risk_class=AGENT_RUN_RISK_CLASS,
                invocation_state="succeeded",
                invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
        )
        participants = agent_run_model_inference_relation_participants(
            move_id=self.move.id,
            model_inference_intent_event_id=intent.id,
            model_invocation_started_event_id=started.id,
            model_invocation_terminal_event_id=terminal.id,
            model_inference_trace_event_id=child_trace.id,
        )
        relation_id = str(uuid.uuid4())
        source = self.append(
            RELATION_CREATED_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            RELATION_EVENT_SOURCE,
            {
                "relation_id": relation_id,
                "relation_type": AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                "weight": 1.0,
                "schema_version": AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
                "participants": relation_participants_payload(participants),
            },
        )
        self.relations.append(
            Relation(
                id=relation_id,
                relation_type=AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
                participants=participants,
                source_event_id=source.id,
                created_at=_CREATED_AT,
                weight=1.0,
                schema_version=AGENT_RUN_MODEL_INFERENCE_RELATION_SCHEMA_VERSION,
            )
        )
        self.append(
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            self.initiator.actor_id,
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            capability_invocation_trace_payload(
                invocation_id=self.invocation_id,
                command_name=AGENT_RUN_INVOKE_COMMAND,
                command_origin=self.initiator.command_origin,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                requested_provider_id=self.job.payload["agent_provider_id"],
                selected_provider_id=self.job.payload["agent_provider_id"],
                selected_provider_plugin_id=self.job.payload["agent_provider_plugin_id"],
                selected_capability_name=AGENT_RUN_CAPABILITY_NAME,
                selected_risk_class=AGENT_RUN_RISK_CLASS,
                invocation_state="succeeded",
                invocation_reason=AGENT_RUN_COMPLETED_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
        )

    def append_completed_terminal(self) -> None:
        self._append_terminal_lifecycle("completed")

    def append_failed_terminal(
        self,
        *,
        failure_reason: str,
        memory_selection_recorded: bool,
    ) -> None:
        self.append(
            AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
            self.job.payload["agent_provider_plugin_id"],
            AGENT_RUN_EVENT_SOURCE,
            agent_run_memory_aware_failure_closure_payload(
                agent_run_invocation_id=self.invocation_id,
                job_id=self.job.id,
                run_id=self.run.id,
                move_id=self.move.id,
                initiator=self.initiator,
                binding=self.binding,
                authority_scope=self.authority,
                failure_reason_code=failure_reason,
                memory_selection_recorded=memory_selection_recorded,
                model_intent_recorded=False,
                model_relation_recorded=False,
                outer_trace_recorded=False,
            ),
        )
        self._append_terminal_lifecycle("failed")

    def _append_terminal_lifecycle(self, state: str) -> None:
        agent = self.job.payload["agent_provider_plugin_id"]
        self.append(
            MOVE_STATE_CHANGED_EVENT_TYPE,
            agent,
            RUNTIME_EVENT_SOURCE,
            {
                "move_id": self.move.id,
                "run_id": self.run.id,
                "from_state": "running",
                "to_state": state,
            },
        )
        self.append(
            RUN_STATE_CHANGED_EVENT_TYPE,
            agent,
            RUNTIME_EVENT_SOURCE,
            {
                "run_id": self.run.id,
                "job_id": self.job.id,
                "from_state": "running",
                "to_state": state,
            },
        )
        self.append(
            JOB_STATE_CHANGED_EVENT_TYPE,
            self.initiator.actor_id,
            RUNTIME_EVENT_SOURCE,
            {"job_id": self.job.id, "from_state": "running", "to_state": state},
        )
        self.job = Job(
            id=self.job.id,
            job_type=self.job.job_type,
            state=JobState(state),
            payload=self.job.payload,
            created_at=self.job.created_at,
            updated_at=self.job.updated_at,
        )
        self.run = Run(
            id=self.run.id,
            job_id=self.run.job_id,
            state=RunState(state),
            created_at=self.run.created_at,
            updated_at=self.run.updated_at,
        )
        self.move = Move(
            id=self.move.id,
            run_id=self.move.run_id,
            sequence=self.move.sequence,
            move_type=self.move.move_type,
            state=MoveState(state),
            payload=self.move.payload,
            created_at=self.move.created_at,
            updated_at=self.move.updated_at,
        )


def _append_observe_facts(
    fixture: _Fixture,
    *,
    include_outcome: bool,
) -> None:
    observe_binding = MemoryObserveBinding.from_payload(
        fixture.binding.payload["memory_observe_providers"][0]["binding"]
    )
    observe_scope = MemoryObserveAuthorityScope.from_binding(observe_binding)
    operation_id = str(uuid.uuid4())
    fixture.append(
        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        fixture.job.payload["agent_provider_plugin_id"],
        MEMORY_OPERATION_EVENT_SOURCE,
        memory_operation_intent_payload(
            operation_id=operation_id,
            parent_operation_id=fixture.invocation_id,
            binding=observe_binding,
            authority_scope=observe_scope,
        ),
    )
    if include_outcome:
        fixture.append(
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            fixture.job.payload["agent_provider_plugin_id"],
            MEMORY_OPERATION_EVENT_SOURCE,
            memory_operation_outcome_payload(
                operation_id=operation_id,
                parent_operation_id=fixture.invocation_id,
                binding=observe_binding,
                authority_scope=observe_scope,
                outcome_state="success",
                outcome_reason=MEMORY_OBSERVE_SUCCEEDED_REASON,
                recall_item_count=None,
                observe_disposition="declined",
            ),
        )


def _event(
    sequence: int,
    event_type: str,
    actor_id: str | None,
    source: str,
    payload: Mapping[str, Any],
) -> Event:
    return Event(
        sequence=sequence,
        id=str(uuid.uuid4()),
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload,
        created_at=_CREATED_AT,
    )
