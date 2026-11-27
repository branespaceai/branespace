"""Queue reconciliation observes immutable state before materializing command content."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal import operations
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.ports.agents.personal_pending_inputs import (
    PersonalQueueControl,
    PersonalQueueSnapshotFacts,
)
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead


class PendingSnapshotTests(unittest.TestCase):
    def test_idle_worker_hints_do_not_suppress_positive_authority_failure(self):
        provider = SimpleNamespace(
            pending_input_work_available=Mock(return_value=False),
            queued_turn_work_available=Mock(return_value=False),
        )
        execution = SimpleNamespace(provider=provider)
        pending = PendingInputs("unused", execution=execution)
        turns = SimpleNamespace(_execution=execution)
        with (
            patch.object(
                pending, "sessions", side_effect=RuntimeError("full authority")
            ) as sessions,
            patch.object(
                operations, "claim_next_turn", side_effect=RuntimeError("full authority")
            ) as claim,
        ):
            self.assertEqual(pending.poll_sessions(), ())
            self.assertIsNone(operations.poll_next_turn(turns, generation_id="inert"))
            sessions.assert_not_called()
            claim.assert_not_called()
            provider.pending_input_work_available.return_value = True
            provider.queued_turn_work_available.return_value = True
            with self.assertRaisesRegex(RuntimeError, "full authority"):
                pending.poll_sessions()
            with self.assertRaisesRegex(RuntimeError, "full authority"):
                operations.poll_next_turn(turns, generation_id="inert")
        pending.close()
        with self.assertRaisesRegex(PendingInputConflict, "closed"):
            pending.poll_sessions()

    def facts(self, state="completed", *, mode="queue", input_state="running"):
        session_id, turn_id = str(uuid4()), str(uuid4())
        record = PendingInput(
            str(uuid4()),
            session_id,
            mode,
            3,
            input_state,
            1,
            "a" * 64,
            "b" * 64,
            target_turn_id=turn_id if mode == "steer" else None,
            turn_id=turn_id if input_state in {"running", "applied"} else None,
        )
        session = AgentSessionRecord(
            session_id,
            str(uuid4()),
            "now",
            "now",
            1,
            latest_turn_id=turn_id,
            latest_turn_state=state,
        )
        return PersonalQueueSnapshotFacts(
            session,
            (record,),
            PersonalQueueControl(session_id, 0, False, None),
            None,
            ((turn_id, SimpleNamespace(state=state)),),
        )

    def test_terminal_reconciliation_preserves_unknown_and_late_steering(self):
        for state in ("completed", "failed", "cancelled", "outcome_unknown"):
            with self.subTest(state=state):
                facts = self.facts(state)
                records, changes, pause = PendingInputs._reconciliation(facts)
                self.assertEqual(records, facts.inputs)
                self.assertEqual(
                    changes,
                    [
                        (
                            facts.inputs[0],
                            dict(
                                state="completed" if state == "completed" else "held",
                                reason=None if state == "completed" else "turn_" + state,
                            ),
                        )
                    ],
                )
                self.assertEqual(pause is None, state == "completed")
                steering = self.facts(state, mode="steer", input_state="pending")
                self.assertEqual(
                    PendingInputs._reconciliation(steering)[1],
                    [(steering.inputs[0], dict(state="held", reason="update_not_delivered"))],
                )

    def test_completed_input_is_reconciled_before_its_command_is_loaded(self):
        observed = self.facts()
        final = replace(observed, inputs=(), turns=())
        store = SimpleNamespace(
            snapshot_facts=Mock(side_effect=[observed, observed, final]),
            advance=Mock(),
            set_control=Mock(),
        )
        phases = []

        @contextmanager
        def transaction(*, private_read, readonly=False):
            self.assertEqual(
                private_read,
                PersonalConversationRead(observed.session.conversation_id, queue="inventory"),
            )
            phases.append(readonly)
            yield SimpleNamespace(session=SimpleNamespace(structured_content=None)), store

        inputs = object.__new__(PendingInputs)
        inputs.content_transaction = transaction
        inputs.command = Mock(side_effect=AssertionError("Old command must not be read"))
        self.assertEqual(inputs.snapshot(observed.session.conversation_id)["items"], [])
        self.assertEqual(phases, [True, False])
        store.advance.assert_called_once_with(observed.inputs[0], state="completed", reason=None)
        inputs.command.assert_not_called()

    def test_exact_terminal_offer_requires_current_input_revision_and_receipt(self):
        facts = self.facts()
        item = facts.inputs[0]
        facts = replace(
            facts, turns=((item.turn_id, SimpleNamespace(turn_id=item.turn_id, state="completed")),)
        )
        service = object.__new__(PendingInputs)
        store = SimpleNamespace(snapshot_facts=lambda _: facts, advance=Mock(return_value=item))
        offer = item.input_id, item.revision, item.turn_id
        with self.assertRaisesRegex(PendingInputConflict, "receipt"):
            service.claim(item.session_id, store=store, _terminal_offer=offer)
        store.advance.return_value = item.advance(state="completed", reason=None)
        self.assertIsNone(service.claim(item.session_id, store=store, _terminal_offer=offer))
        self.assertEqual(store.advance.call_count, 2)

    def test_writer_rederives_the_readonly_observation(self):
        observed = self.facts("cancelled")
        fresh = replace(
            observed,
            inputs=(),
            control=replace(
                observed.control, revision=2, reviewed_turn_id=observed.session.latest_turn_id
            ),
        )
        store = SimpleNamespace(
            snapshot_facts=Mock(side_effect=[observed, fresh]), advance=Mock(), set_control=Mock()
        )

        @contextmanager
        def transaction(*, private_read, readonly=False):
            self.assertEqual(
                private_read,
                PersonalConversationRead(observed.session.conversation_id, queue="inventory"),
            )
            yield SimpleNamespace(session=SimpleNamespace(structured_content=None)), store

        inputs = object.__new__(PendingInputs)
        inputs.content_transaction = transaction
        result = inputs.snapshot(observed.session.conversation_id)
        self.assertEqual(result["control"], fresh.control.payload())
        self.assertEqual(result["items"], [])
        store.advance.assert_not_called()
        store.set_control.assert_not_called()


class AcquiredInputFactsTests(unittest.TestCase):
    def test_ten_detached_projections_decode_their_own_history_and_edges(self):
        from branespace.data_layer.common.agent_custody.inputs.personal_facts import (
            decode_input,
            relation_fields,
        )
        from branespace.kernel.domain.agents.sessions.pending_inputs import (
            INPUT_BRANE,
            INPUT_EVENT,
            INPUT_SOURCE,
        )
        from branespace.kernel.domain.substrate.events import Event

        session = str(uuid4())
        for position in range(1, 11):
            record = PendingInput(
                str(uuid4()), session, "queue", 1, "pending", position, "a" * 64, "b" * 64
            )
            event = Event(
                position,
                str(uuid4()),
                INPUT_EVENT,
                "local.node.operator",
                INPUT_SOURCE,
                record.payload(),
                "2026-11-20T12:00:00Z",
            )
            projection = {"input_" + k: v for k, v in record.payload().items()}
            row = dict(
                projection,
                input_latest_event_id=event.id,
                brane_id=record.input_id,
                brane_brane_type=INPUT_BRANE,
                brane_source_event_id=event.id,
            )
            actual = decode_input(row, event, iter(()), self.fail)
            self.assertEqual(
                actual,
                (
                    record,
                    position,
                    position,
                    [
                        relation_fields(record.input_id, "conversation", session, event.id),
                        relation_fields(
                            record.input_id, "content:1", record.command_object_id, event.id
                        ),
                    ],
                    None,
                ),
            )
            with self.assertRaises(PendingInputConflict):
                decode_input(
                    dict(row, input_latest_event_id=str(uuid4())), event, iter(()), self.fail
                )

    def test_terminal_offer_only_wakes_its_acknowledged_session_and_turn_once(self):
        from threading import Condition, Event

        from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
            AppPendingInputEndpoint,
        )

        owner = object.__new__(AppPendingInputEndpoint)
        owner._condition, owner._stop, owner._wake_after_command = Condition(), Event(), Mock()
        key = str(uuid4()), str(uuid4())
        identity = str(uuid4())
        owner._linked_turns = {key: (identity, 3)}
        owner._terminal_inputs, owner._early_terminals, owner._owned_sessions = {}, {}, set()
        owner.offer_terminal_turn(key[0], str(uuid4()))
        owner._wake_after_command.assert_not_called()
        owner.offer_terminal_turn(*key)
        owner.offer_terminal_turn(*key)
        owner._wake_after_command.assert_called_once_with(
            claim=True, session_id=key[0], terminal=(identity, 3, key[1])
        )
        self.assertEqual(owner._terminal_inputs, {key[0]: (identity, 3, key[1])})

    def test_terminal_commit_arriving_before_local_acknowledgement_wakes_the_exact_link(self):
        from threading import Condition, Event

        from branespace.app.server.features.agents.agent_sessions import pending_inputs

        owner = object.__new__(pending_inputs.AppPendingInputEndpoint)
        owner._condition, owner._stop, owner._wake_after_command = Condition(), Event(), Mock()
        session, turn, identity = str(uuid4()), str(uuid4()), str(uuid4())
        owner._owned_sessions, owner._linked_turns, owner._terminal_inputs = {session}, {}, {}
        owner._early_terminals, owner.service = {}, object()
        owner.offer_terminal_turn(session, turn)
        owner._wake_after_command.assert_not_called()
        with patch.object(pending_inputs, "acknowledge_submission", return_value=True):
            owner._acknowledge(
                SimpleNamespace(session_id=session, input_id=identity, revision=2),
                SimpleNamespace(turn=SimpleNamespace(turn_id=turn, state="queued")),
            )
        owner._wake_after_command.assert_called_once_with(
            claim=True, session_id=session, terminal=(identity, 3, turn)
        )
        self.assertEqual(owner._terminal_inputs, {session: (identity, 3, turn)})

    def test_early_committed_answer_retires_the_link_when_dispatch_acknowledges(self):
        from threading import Condition, Event
        from types import SimpleNamespace

        from branespace.app.server.features.agents.agent_sessions import pending_inputs
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput

        owner = object.__new__(pending_inputs.AppPendingInputEndpoint)
        owner._condition, owner._stop = Condition(), Event()
        owner._signal, owner._wake_after_command = Mock(), Mock()
        session, turn, identity = str(uuid4()), str(uuid4()), str(uuid4())
        owner._owned_sessions, owner._linked_turns, owner._terminal_inputs = {session}, {}, {}
        owner._early_terminals, owner._offered_sessions, owner._work_poll, owner.service = (
            {},
            {},
            object(),
            object(),
        )
        settled = PendingInput(
            identity, session, "queue", 4, "completed", 1, "a" * 64, "b" * 64, turn_id=turn
        )
        owner.offer_terminal_turn(session, turn, settled=settled)
        owner.offer_terminal_turn(session, turn)
        with patch.object(pending_inputs, "acknowledge_submission", return_value=True):
            owner._acknowledge(
                SimpleNamespace(session_id=session, input_id=identity, revision=2),
                SimpleNamespace(turn=SimpleNamespace(turn_id=turn, state="queued")),
            )
        self.assertFalse(owner._linked_turns)
        self.assertFalse(owner._early_terminals)
        owner._signal.assert_called_once_with()
        owner._wake_after_command.assert_not_called()


class RoutingReadSetTests(unittest.TestCase):
    def test_one_statement_preserves_canonical_and_graph_rejections(self):
        import json
        import sqlite3
        from types import SimpleNamespace
        from unittest.mock import patch
        from uuid import uuid4

        from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from branespace.kernel.domain.agents.routing.attempts import (
            ROUTING_ATTEMPT_EVENT,
            ROUTING_ATTEMPT_SOURCE,
            RoutingAttempt,
            RoutingAttemptConflict,
        )

        database = sqlite3.connect(":memory:")
        self.addCleanup(database.close)
        database.row_factory = sqlite3.Row
        database.executescript("""
            CREATE TABLE events(sequence INTEGER PRIMARY KEY,id,event_type,actor_id,source,payload_json,created_at);
            CREATE TABLE branes(id,brane_type,source_event_id,created_at);
            CREATE TABLE relations(id,relation_type,source_event_id,created_at,weight,schema_version);
            CREATE TABLE relation_participants(relation_id,role,target_type,target_id,position);
            CREATE TABLE conversation_routing_attempts(attempt_id,conversation_id,request_key_digest,state,
                revision,turn_id,latest_event_id,payload_json,history_transition_id);
        """)
        record = RoutingAttempt(
            str(uuid4()),
            str(uuid4()),
            "preset_" + uuid4().hex,
            "rev_" + uuid4().hex,
            "sha256:" + "1" * 64,
            "sha256:" + "2" * 64,
            "3" * 64,
        )
        event, timestamp = str(uuid4()), "2026-11-14T00:00:00.000Z"
        database.execute(
            "INSERT INTO events VALUES (1,?,?,?,?,?,?)",
            (
                event,
                ROUTING_ATTEMPT_EVENT,
                "local.node.operator",
                ROUTING_ATTEMPT_SOURCE,
                json.dumps(record.payload()),
                timestamp,
            ),
        )
        database.execute(
            "INSERT INTO branes VALUES (?,?,?,?)",
            (record.attempt_id, "core.conversation.routing_attempt.v1", event, timestamp),
        )
        database.execute(
            "INSERT INTO conversation_routing_attempts VALUES (?,?,?,?,?,?,?,?,NULL)",
            (
                record.attempt_id,
                record.session_id,
                record.request_key_digest,
                record.state,
                record.revision,
                None,
                event,
                json.dumps(record.payload()),
            ),
        )
        store = SQLiteRoutingAttemptStore(database)
        fields = store._relation_fields(record, "conversation", record.session_id, event)
        relation = fields["relation_id"]
        database.execute(
            "INSERT INTO relations VALUES (?,?,?,?,1,1)",
            (relation, fields["relation_type"], event, timestamp),
        )
        database.executemany(
            "INSERT INTO relation_participants VALUES (?,?,?,?,?)",
            [
                (relation, item.role, item.target_type.value, item.target_id, item.position)
                for item in fields["participants"]
            ],
        )
        statements = []
        database.set_trace_callback(statements.append)
        history = SimpleNamespace(transition_sequence=None, transition_event_id=None)
        with patch.object(SQLiteHistoryReader, "current", return_value=history):
            self.assertEqual(store.get(record.attempt_id), record)
            self.assertEqual(len(statements), 1)
            database.execute(
                "UPDATE relation_participants SET target_id='foreign' WHERE position=2"
            )
            with self.assertRaises(RoutingAttemptConflict):
                store.get(record.attempt_id)
            database.execute(
                "UPDATE relation_participants SET target_id=? WHERE position=2",
                (record.session_id,),
            )
            database.execute(
                "INSERT INTO events SELECT 2,?,event_type,actor_id,source,payload_json,created_at "
                "FROM events WHERE sequence=1",
                (str(uuid4()),),
            )
            with self.assertRaises(RoutingAttemptConflict):
                store.get(record.attempt_id)
