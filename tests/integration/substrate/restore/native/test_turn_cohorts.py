"""Native turn cohorts across canonical restore history; no executor replay."""

from dataclasses import asdict
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.submission import (
    claim_turn_in_current_transaction,
)
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.substrate.restore.native import fixture

STAMP = "2026-10-05T12:00:00.000Z"
LATER = "2026-10-05T12:00:01.000Z"


class PostgreSQLTurnHistoryTests(fixture.PostgreSQLRestoreFixture):
    def test_missing_historical_active_projection_is_not_hidden_or_replaced(self):
        old = self.enroll()
        historical = self.seed(old, state="running")
        current = self.restore(old)
        with self.provider(current).session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = %s", (historical.turn_id,)
            )
        for read in (
            lambda turns: turns.get(historical.turn_id),
            lambda turns: turns.active_for_conversation(historical.conversation_id),
            lambda turns: turns.latest_for_conversation(historical.conversation_id),
        ):
            with (
                self.provider(current).session() as session,
                session.read_snapshot(),
                self.assertRaises(AgentSessionTurnValidationError),
            ):
                read(session.turns)
        with self.assertRaises(AgentSessionTurnValidationError):
            self.seed(current, conversation_id=historical.conversation_id)

    def test_historical_exact_get_rejects_stale_projection(self):
        old = self.enroll()
        historical = self.seed(old, state="running")
        current = self.restore(old)
        with self.provider(current).session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET revision = revision + 1 WHERE turn_id = %s",
                (historical.turn_id,),
            )
        with (
            self.provider(current).session() as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.turns.get(historical.turn_id)

    def restore(self, history):
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            return lease.publish_history(transition, scope=scope)

    def seed(self, history, *, conversation_id=None, state="queued", managed=True):
        # This is a native store/ledger fixture, not managed API authority. The
        # complete human/node admission workflow is exercised by its own tests.
        with self.provider(history).session() as session, session.transaction() as scope:
            graph = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )

            def brane(kind):
                return graph.create_brane_in_current_transaction(
                    scope=scope, brane_type=kind, actor_id="local.node.operator"
                ).id

            conversation_id = conversation_id or brane("core.conversation")
            turn_id, message_id = brane("core.conversation.turn"), brane("core.message")
            selection = AgentSessionTurnSelection(
                "preset_" + "a" * 32,
                "rev_" + "a" * 32,
                "Fixture",
                "fixture.agent",
                "fixture.agent",
                "fixture.model",
                "fixture.model",
                "fixture",
            )
            principal_id = str(uuid4())
            origin = ManagedAgentRunOrigin(
                history.identity.store_id,
                history.history_id,
                1,
                "work",
                principal_id,
                str(uuid4()),
                str(uuid4()),
                str(uuid4()),
                str(uuid4()),
                str(uuid4()),
                turn_id,
            )
            payload = {
                "turn_id": turn_id,
                "conversation_id": conversation_id,
                "submitted_message_id": message_id,
                "submitted_content_object_id": "a" * 64,
                "execution_profile": AGENT_SESSION_EXECUTION_PROFILE,
                "command_origin": "managed.http" if managed else "local.http",
                **asdict(selection),
            }
            if managed:
                payload["managed"] = origin.payload()
            accepted = session.events.append(
                event_type="kernel.conversation.turn.accepted",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id=principal_id if managed else "local.node.operator",
                payload=accepted_turn_event_payload(payload),
            )
            record = session.turns.insert_queued(
                AgentSessionTurnRecord(
                    turn_id=turn_id,
                    conversation_id=conversation_id,
                    submitted_message_id=message_id,
                    submitted_content_object_id="a" * 64,
                    selection=selection,
                    state="queued",
                    revision=1,
                    command_origin=payload["command_origin"],
                    accepted_event_id=accepted.id,
                    accepted_event_sequence=accepted.sequence,
                    latest_event_id=accepted.id,
                    latest_event_sequence=accepted.sequence,
                    reason_code="accepted",
                    reason="Fixture accepted.",
                    created_at=STAMP,
                    updated_at=STAMP,
                )
            )
            actor = principal_id if managed else "local.node.operator"
            if state in {"running", "cancellation_requested", "failed", "outcome_unknown"}:
                record = claim_turn_in_current_transaction(
                    turns=session.turns,
                    events=session.events,
                    record=record,
                    generation_id=origin.origin_generation_id,
                    timestamp=LATER,
                    actor_id=actor,
                )
            if state == "cancellation_requested":
                event = self.state_event(session, record, state, actor)
                record = session.turns.mark_cancellation_requested(
                    turn_id=record.turn_id,
                    expected_revision=record.revision,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    timestamp=LATER,
                )
            elif state == "cancelled":
                event = self.state_event(session, record, state, actor)
                record = session.turns.mark_cancelled(
                    turn_id=record.turn_id,
                    expected_revision=record.revision,
                    expected_state=record.state,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    timestamp=LATER,
                )
            elif state in {"failed", "outcome_unknown"}:
                event = self.state_event(session, record, state, selection.agent_provider_plugin_id)
                record = session.turns.mark_terminal(
                    turn_id=record.turn_id,
                    expected_revision=record.revision,
                    state=AgentSessionTurnState(state),
                    event_id=event.id,
                    event_sequence=event.sequence,
                    timestamp=LATER,
                    reason_code="fixture_terminal",
                    reason="Fixture terminal evidence.",
                    agent_run_invocation_id=None,
                    job_id=None,
                    run_id=None,
                    move_id=None,
                )
            return record

    def state_event(self, session, record, state, actor):
        return session.events.append(
            event_type="kernel.conversation.turn." + state,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            actor_id=actor,
            payload=turn_event_payload(
                {
                    "turn_id": record.turn_id,
                    "conversation_id": record.conversation_id,
                    "previous_revision": record.revision,
                }
            ),
        )

    def test_restored_active_turn_is_inspectable_but_not_current_capacity(self):
        old = self.enroll()
        historical = self.seed(old, state="running")
        with self.provider(old).session() as session, session.read_snapshot():
            self.assertEqual(
                session.turns.active_for_conversation(historical.conversation_id), historical
            )
        current = self.restore(old)
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertIsNone(session.turns.active_for_conversation(historical.conversation_id))
            self.assertIsNone(session.turns.latest_for_conversation(historical.conversation_id))
            self.assertEqual(session.turns.get(historical.turn_id), historical)
        fresh = self.seed(current, conversation_id=historical.conversation_id, state="running")
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertEqual(session.turns.active_for_conversation(fresh.conversation_id), fresh)
            self.assertEqual(session.turns.latest_for_conversation(fresh.conversation_id), fresh)
            self.assertEqual(
                session.turns.list_for_conversation(
                    conversation_id=fresh.conversation_id, limit=10
                ),
                (historical, fresh),
            )
        with self.assertRaises(ConversationStorageError):
            self.seed(current, conversation_id=fresh.conversation_id)

    def test_old_terminal_failure_does_not_become_current_latest(self):
        old = self.enroll()
        records = [
            self.seed(old, state=state) for state in ("failed", "outcome_unknown", "cancelled")
        ]
        current = self.restore(old)
        with self.provider(current).session() as session, session.read_snapshot():
            for record in records:
                self.assertIsNone(session.turns.latest_for_conversation(record.conversation_id))
                self.assertEqual(session.turns.get(record.turn_id), record)
            cancelled = records[-1]
            self.assertEqual(
                session.turns.history_before(
                    conversation_id=cancelled.conversation_id,
                    before_sequence=None,
                    limit=10,
                ),
                (cancelled,),
            )
        fresh = self.seed(
            current, conversation_id=records[0].conversation_id, state="outcome_unknown"
        )
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertEqual(session.turns.latest_for_conversation(fresh.conversation_id), fresh)

    def test_every_old_history_mutation_denies_without_terminal_rewrite(self):
        old = self.enroll()
        queued = self.seed(old)
        running = self.seed(old, state="running")
        cancelling = self.seed(old, state="cancellation_requested")
        current = self.restore(old)
        with self.provider(current).session() as session, session.transaction():

            def fields(record):
                return dict(
                    turn_id=record.turn_id,
                    expected_revision=record.revision,
                    event_id=record.latest_event_id,
                    event_sequence=record.latest_event_sequence,
                    timestamp=LATER,
                )

            actions = (
                lambda: session.turns.insert_queued(queued),
                lambda: session.turns.mark_running(**fields(queued), generation_id=str(uuid4())),
                lambda: session.turns.mark_cancellation_requested(**fields(running)),
                lambda: session.turns.mark_cancelled(**fields(queued), expected_state=queued.state),
                lambda: session.turns.mark_cancelled(
                    **fields(cancelling), expected_state=cancelling.state
                ),
                lambda: session.turns.mark_terminal(
                    **fields(running),
                    state=AgentSessionTurnState.FAILED,
                    reason_code="fixture_failed",
                    reason="Must not be published.",
                    agent_run_invocation_id=None,
                    job_id=None,
                    run_id=None,
                    move_id=None,
                ),
            )
            for action in actions:
                with self.assertRaisesRegex(AgentSessionTurnValidationError, "Prior-history"):
                    action()
            for record in (queued, running, cancelling):
                self.assertEqual(session.turns.get(record.turn_id), record)

    def test_local_proof_turn_belongs_only_to_initial_history(self):
        old = self.enroll()
        historical = self.seed(old, managed=False)
        current = self.restore(old)
        with self.provider(current).session() as session, session.read_snapshot():
            self.assertEqual(session.turns.get(historical.turn_id), historical)
            self.assertIsNone(session.turns.active_for_conversation(historical.conversation_id))
        with self.assertRaises(CoreStorageUnavailable):
            self.seed(current, managed=False)

    def test_current_canonical_active_and_latest_survive_no_projection_hiding(self):
        old = self.enroll()
        current = self.restore(old)
        missing, disguised, stale = (self.seed(current) for _ in range(3))
        with self.provider(current, operator=True).session() as session, session.transaction():
            connection = session._connection
            connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id=%s", (missing.turn_id,)
            )
            connection.execute(
                "UPDATE conversation_agent_turns SET state='cancelled',terminal_at=%s WHERE turn_id=%s",
                (LATER, disguised.turn_id),
            )
            event = session.events.append(
                event_type="test.unrelated", source="test", actor_id=None, payload={}
            )
            connection.execute(
                "UPDATE conversation_agent_turns SET latest_event_id=%s,latest_event_sequence=%s "
                "WHERE turn_id=%s",
                (event.id, event.sequence, stale.turn_id),
            )
        with self.provider(current).session() as session, session.read_snapshot():
            for record in (missing, disguised, stale):
                for selector in (
                    session.turns.active_for_conversation,
                    session.turns.latest_for_conversation,
                ):
                    with (
                        self.subTest(turn=record.turn_id, selector=selector.__name__),
                        self.assertRaises(AgentSessionTurnValidationError),
                    ):
                        selector(record.conversation_id)

    def test_history_column_and_accepted_pointer_cannot_be_retargeted(self):
        import psycopg

        old = self.enroll()
        historical = self.seed(old)
        current = self.restore(old)
        fresh = self.seed(current, conversation_id=historical.conversation_id)
        with self.provider(current, operator=True).session() as session, session.transaction():
            for query, arguments in (
                (
                    "UPDATE conversation_agent_turns SET history_id=%s WHERE turn_id=%s",
                    (current.history_id, historical.turn_id),
                ),
                (
                    "UPDATE conversation_agent_turns SET accepted_event_id=%s,accepted_event_sequence=%s "
                    "WHERE turn_id=%s",
                    (fresh.accepted_event_id, fresh.accepted_event_sequence, historical.turn_id),
                ),
            ):
                with self.assertRaises(psycopg.Error), session._connection.transaction():
                    session._connection.execute(query, arguments)
            self.assertEqual(session.turns.get(historical.turn_id), historical)

    def test_stale_external_history_pin_does_not_adopt_restored_cohort(self):
        old = self.enroll()
        record = self.seed(old)
        with self.provider(old).session() as session:
            self.restore(old)
            for selector in (
                session.turns.active_for_conversation,
                session.turns.latest_for_conversation,
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    selector(record.conversation_id)
            with session.transactions.transaction(), self.assertRaises(CoreStorageUnavailable):
                session.turns.mark_running(
                    turn_id=record.turn_id,
                    expected_revision=record.revision,
                    generation_id=str(uuid4()),
                    event_id=record.latest_event_id,
                    event_sequence=record.latest_event_sequence,
                    timestamp=LATER,
                )
