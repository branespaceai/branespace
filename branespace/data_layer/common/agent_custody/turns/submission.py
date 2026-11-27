"""The fixed fresh local submission: acceptance, receipt and foreground claim."""

from contextlib import contextmanager
from dataclasses import fields, replace

from branespace.data_layer.common.transactions.observations import detached, same_canonical_facts
from branespace.data_layer.common.transactions.phase import (
    _ClosedWriterExit,
    poison_failed_fragment,
    repository_write,
)
from branespace.kernel.domain.agents.sessions.personal_turns import require_turn_facts
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    turn_event_payload,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from branespace.kernel.domain.substrate.branes import (
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from branespace.kernel.ports.agents.personal_turns import (
    PersonalSubmissionCommand,
    PersonalSubmissionFacts,
    PersonalSubmissionResult,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def apply_personal_submission(session, command, *, scope, adapter):
    from branespace.data_layer.common.agent_custody.turns.submission_facts import require_phase

    phase = require_phase(session, scope)
    with poison_failed_fragment(phase):
        phase.require_unchanged(scope, phase._initial)
        facts = getattr(phase, "_personal_submission_facts", None)
        phase._personal_submission_facts = None
        if (
            type(command) is not PersonalSubmissionCommand
            or type(facts) is not PersonalSubmissionFacts
            or not _same_facts(command.facts, facts)
            or not adapter.matches(session)
        ):
            raise TransactionScopeError("Personal submission lost its exact prepared inputs.")
        command = detached(command)
        request = command.facts.request
        request.__post_init__()
        if (
            request.history != phase.observation.history
            or facts.conversation is None
            or facts.conversation.archived
            or facts.active_turn is not None
        ):
            raise TransactionScopeError("Personal submission no longer has fresh intake facts.")
        owner = (
            None
            if adapter.dialect == "sqlite"
            else _ClosedWriterExit(session.transactions, scope, command_phase=phase)
        )
        try:
            result = _write(phase, command)
            if (
                not adapter.matches(session)
                or type(result) is not PersonalSubmissionResult
                or result.request != request
                or type(result.turn) is not AgentSessionTurnRecord
                or result.turn.state is not AgentSessionTurnState.RUNNING
                or result.turn.revision != 2
                or result.turn.claimed_generation_id != request.generation_id
            ):
                raise TransactionScopeError("Personal submission has no exact native receipt.")
            session._require_read_participants()
            if owner is not None:
                owner.observe_command(phase.checkpoint(scope))
        finally:
            if owner is not None:
                owner.close()
        phase.finish()
        return result


def _relation(kind, first, second):
    return RelationDraft(
        kind,
        (
            RelationParticipant(first[0], RelationTargetType(first[1]), first[2], 1),
            RelationParticipant(second[0], RelationTargetType(second[1]), second[2], 2),
        ),
    )


def _write(phase, command):
    request, session, scope = command.facts.request, phase.session, phase.scope
    writes, registry = SubmissionWrites(phase), session.brane_commands
    reservation = writes.reserve(request)
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        raise TransactionScopeError("Prepared fresh submission could not reserve its exact key.")
    conversation_kind, turn_kind, message_kind, has_message, has_content, has_turn, submitted = (
        request.graph_kinds
    )
    conversation = registry.get_brane(request.conversation_id)
    if conversation is None or conversation.brane_type != conversation_kind:
        raise TransactionScopeError("Personal submission conversation graph changed.")
    with writes.fragment():
        turn = registry.create_brane_in_current_transaction(
            scope=scope, brane_type=turn_kind, actor_id=request.actor_id
        )
        message = registry.create_brane_in_current_transaction(
            scope=scope, brane_type=message_kind, actor_id=request.actor_id
        )
        registry.create_relations_in_current_transaction(
            scope=scope,
            actor_id=request.actor_id,
            relations=(
                _relation(
                    has_message,
                    ("conversation", "brane", request.conversation_id),
                    ("message", "brane", message.id),
                ),
                _relation(
                    has_content,
                    ("message", "brane", message.id),
                    ("content", "object", request.content_object_id.value),
                ),
            ),
        )
        stored = session.structured_content.publish(
            brane_id=message.id,
            schema_id=MESSAGE_CONTENT_SCHEMA_ID,
            content=request.content,
            scope=scope,
        )
        if stored.object_id != request.content_object_id or stored.size_bytes != len(
            request.content
        ):
            raise ObjectStoreIntegrityError("Personal submission publication identity differs.")
        registry.create_relations_in_current_transaction(
            scope=scope,
            actor_id=request.actor_id,
            relations=(
                _relation(
                    has_turn,
                    ("conversation", "brane", request.conversation_id),
                    ("turn", "brane", turn.id),
                ),
                _relation(submitted, ("turn", "brane", turn.id), ("message", "brane", message.id)),
            ),
        )
    selection = request.selection
    accepted = writes.append(
        event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
        actor_id=request.actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=accepted_turn_event_payload(
            {
                "turn_id": turn.id,
                "conversation_id": request.conversation_id,
                "submitted_message_id": message.id,
                "submitted_content_object_id": request.content_object_id.value,
                "execution_profile": request.execution_profile,
                "preset_id": selection.preset_id,
                "preset_revision": selection.preset_revision,
                "agent_provider_id": selection.agent_provider_id,
                "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "conversation_authority_agent_provider_id": selection.agent_provider_id,
                "conversation_authority_agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "web_presenter_session_id": None,
                "model_provider_id": selection.model_provider_id,
                "model_provider_plugin_id": selection.model_provider_plugin_id,
                "model_id": selection.model_id,
                "attachments": [],
                "attachment_egress_confirmed": False,
                "command_origin": "local.cli",
            }
        ),
    )
    queued = AgentSessionTurnRecord(
        turn_id=turn.id,
        conversation_id=request.conversation_id,
        submitted_message_id=message.id,
        submitted_content_object_id=request.content_object_id.value,
        selection=selection,
        execution_profile=request.execution_profile,
        state=AgentSessionTurnState.QUEUED,
        revision=1,
        command_origin="local.cli",
        accepted_event_id=accepted.id,
        accepted_event_sequence=accepted.sequence,
        latest_event_id=accepted.id,
        latest_event_sequence=accepted.sequence,
        reason_code="accepted",
        reason="Core durably accepted the turn for execution.",
        created_at=request.timestamp,
        updated_at=request.timestamp,
        conversation_authority_agent_provider_id=selection.agent_provider_id,
        conversation_authority_agent_provider_plugin_id=selection.agent_provider_plugin_id,
    )
    record = writes.insert_queued(request, queued)
    if not same_canonical_facts(record, queued):
        raise TransactionScopeError("Queued personal submission differs from acceptance.")
    require_turn_facts(record, (accepted,))
    completed = writes.complete(request, reservation, record)
    expected_receipt = replace(
        reservation.record,
        state=CommandIdempotencyRecordState.COMPLETED,
        selected_provider_id=request.selection.agent_provider_id,
        invocation_id=record.turn_id,
        trace_event_id=record.accepted_event_id,
        trace_event_sequence=record.accepted_event_sequence,
        updated_at=request.receipt_now,
    )
    if not same_canonical_facts(completed, expected_receipt):
        raise TransactionScopeError(
            "Personal submission completion receipt differs from acceptance."
        )
    started = writes.append(
        event_type=AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
        actor_id=request.actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=turn_event_payload(
            {
                "turn_id": record.turn_id,
                "conversation_id": record.conversation_id,
                "generation_id": request.generation_id,
                "previous_revision": record.revision,
            }
        ),
    )
    running = writes.mark_running(request, record, started)
    expected = replace(
        record,
        state=AgentSessionTurnState.RUNNING,
        revision=2,
        claimed_generation_id=request.generation_id,
        latest_event_id=started.id,
        latest_event_sequence=started.sequence,
        reason_code="dispatch_started",
        reason="Core started durable turn execution.",
        updated_at=request.timestamp,
        started_at=request.timestamp,
    )
    if not same_canonical_facts(running, expected):
        raise TransactionScopeError("Personal submission claim differs from its exact event.")
    require_turn_facts(running, (accepted, started))
    return PersonalSubmissionResult(request, running)


def _same_facts(actual, expected):
    if type(actual) is not PersonalSubmissionFacts or type(actual.request) is not type(
        expected.request
    ):
        return False

    def value(facts):
        request = facts.request
        return (
            tuple(
                getattr(request, field.name) for field in fields(request) if field.name != "content"
            ),
            request.content.hex(),
            facts.conversation,
            facts.active_turn,
            facts.profile,
        )

    return same_canonical_facts(value(actual), value(expected))


class SubmissionWrites:
    def __init__(self, phase):
        self.phase, self.session = phase, phase.session
        self._transactions = self.session.transactions

    @contextmanager
    def fragment(self):
        with (
            poison_failed_fragment(self.phase),
            repository_write(
                self,
                self.phase.scope,
                prompt_unchanged=("catalog", "authorization"),
            ),
        ):
            yield

    def append(self, **values):
        with self.fragment():
            return self.session.events.append(**values)

    def reserve(self, request):
        # Native reserve owns global expiry deletion as well as this exact key.
        # No idempotency observation is retained through this fragment.
        with self.fragment():
            return self.session.idempotency.reserve(
                scope=request.receipt_scope,
                idempotency_key=request.idempotency_key,
                request_digest=request.request_digest,
                selected_provider_id=request.selection.agent_provider_id,
                invocation_id=None,
                now=request.receipt_now,
                expires_at=request.expires_at,
            )

    def complete(self, request, reservation, record):
        with self.fragment():
            return self.session.idempotency.complete(
                expected_reservation=reservation.record,
                scope=request.receipt_scope,
                idempotency_key=request.idempotency_key,
                selected_provider_id=request.selection.agent_provider_id,
                invocation_id=record.turn_id,
                trace_event_id=record.accepted_event_id,
                trace_event_sequence=record.accepted_event_sequence,
                now=request.receipt_now,
            )

    def insert_queued(self, request, record):
        with self.fragment():
            return self.session.personal_turns.insert_queued(
                record,
                principal_scope=request.principal,
                allowed_profiles=(request.execution_profile,),
                scope=self.phase.scope,
                attachment_relation_ids=(),
            )

    def mark_running(self, request, record, event):
        with self.fragment():
            return self.session.personal_turns.mark_running(
                principal_scope=request.principal,
                allowed_profiles=(request.execution_profile,),
                scope=self.phase.scope,
                turn_id=record.turn_id,
                expected_revision=record.revision,
                generation_id=request.generation_id,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=request.timestamp,
            )
