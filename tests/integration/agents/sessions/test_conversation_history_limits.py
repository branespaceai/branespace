from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.sessions.context import history
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.data_layer.agent_custody.turns.candidates import conversation_candidate_query
from branespace.data_layer.sqlite.agents.conversation_turns.history import (
    ConversationHistoryTurnCandidate,
    conversation_history_before,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.substrate.message_content import message_content_bytes_from_text
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.persistence import test_personal_turn_storage as personal_contract
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_turns import prepare_personal_turns


class PersonalProjectionReadTests(unittest.TestCase):
    def setUp(self):
        from tests.support.agents.runs.session_service import configured_service, create_and_submit

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service, preset, revision = configured_service(root)
        self.addCleanup(self.service.close)
        self.submitted = create_and_submit(
            self.service, preset_id=preset, preset_revision=revision, suffix="owned-page"
        )

    def test_page_discloses_the_same_turn_without_a_second_general_lookup(self):
        from branespace.data_layer.sqlite.agents.conversation_turns.store import (
            SQLiteAgentSessionTurnStore,
        )

        expected = self.service.get_turn(
            session_id=self.submitted.session_id, turn_id=self.submitted.turn_id
        )
        with patch.object(
            SQLiteAgentSessionTurnStore,
            "get",
            autospec=True,
            side_effect=SQLiteAgentSessionTurnStore.get,
        ) as read:
            page = self.service.get_session(session_id=self.submitted.session_id)
        self.assertEqual(page.turns, (expected,))
        # SQLite's inventory and fresh owned read each use the general reader
        # internally. Rendering must not add a third standalone lookup.
        self.assertEqual(read.call_count, 2)

    def test_supplied_record_cannot_bypass_fresh_owned_facts(self):
        from branespace.app.services.agents.sessions.personal import projections
        from branespace.app.services.agents.sessions.personal.storage import personal_turn_session

        with personal_turn_session(
            self.service._execution, readonly=True, profiles=self.service._execution.view_profiles
        ) as context:
            record = context.turns.get(self.submitted.turn_id)
            for altered in (
                replace(record, latest_event_sequence=record.latest_event_sequence + 1),
                replace(record, command_origin="remote.channel"),
            ):
                with (
                    self.subTest(origin=altered.command_origin),
                    self.assertRaises(AgentSessionUnavailable),
                ):
                    projections.turn_view(self.service, context, altered)
            with (
                patch.object(context.turns, "get", return_value=None) as fresh,
                self.assertRaises(AgentSessionUnavailable),
            ):
                projections.turn_view(self.service, context, record)
            fresh.assert_called_once_with(record.turn_id)


class ConversationHistoryCoverageTests(unittest.TestCase):
    def test_scoped_active_candidates_do_not_read_unrelated_conversation_history(self):
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.execute(
            "CREATE TABLE events(id TEXT,sequence INTEGER,event_type TEXT,payload_json TEXT)"
        )
        connection.execute(
            "CREATE TABLE conversation_agent_turns("
            "turn_id TEXT PRIMARY KEY,conversation_id TEXT,state TEXT,history_transition_id TEXT)"
        )
        for field in ("turn_id", "conversation_id"):
            connection.execute(
                f"CREATE INDEX events_{field} ON events("
                f"json_extract(payload_json,'$.{field}'),event_type,sequence) "
                f"WHERE json_type(payload_json,'$.{field}')='text'"
            )
        connection.execute(
            "CREATE INDEX projected_conversation ON conversation_agent_turns(conversation_id)"
        )
        kind = "kernel.conversation.turn.cancelled"

        def append(number, turn, conversation):
            connection.execute(
                "INSERT INTO events VALUES (?,?,?,?)",
                (
                    str(number),
                    number,
                    kind,
                    json.dumps(dict(turn_id=turn, conversation_id=conversation)),
                ),
            )

        append(0, "selected-turn", "selected")
        connection.execute(
            "INSERT INTO conversation_agent_turns(turn_id,conversation_id,state) VALUES (?,?,?)",
            ("selected-turn", "selected", "cancelled"),
        )
        query = conversation_candidate_query(
            turn_key="json_extract(payload_json,'$.turn_id')",
            conversation_key="json_extract(payload_json,'$.conversation_id')",
            conversation_bind=":conversation_id",
            ordering="candidates.turn_id",
            history_column=False,
        )
        previous, costs = 0, []
        for size in (100, 1000):
            for number in range(previous + 1, size + 1):
                append(number, f"other-{number}", f"other-{number}")
            steps = [0]

            def step(steps=steps):
                steps[0] += 1
                return 0

            connection.set_progress_handler(step, 1)
            try:
                selected = connection.execute(query, {"conversation_id": "selected"}).fetchall()
            finally:
                connection.set_progress_handler(None, 0)
            self.assertEqual(len(selected), 1)
            costs.append(steps[0])
            previous = size
        self.assertLessEqual(costs[1], costs[0] * 1.1, costs)

    def test_small_and_large_bodies_keep_exact_content_without_truncation(self):
        from branespace.app.services.agents.conversations.messages.content import (
            MessageContentReader,
        )

        class Objects:
            def __init__(self, content):
                self.content, self.reads, self.metadata_reads = content, [], []

            def read(self, *, max_bytes, **_):
                self.reads.append(max_bytes)
                return self.content if len(self.content) <= max_bytes else None

            def inspect_reference(self, **_):
                self.metadata_reads.append(True)
                return StoredObject(ObjectId.from_bytes(self.content), len(self.content))

        for size in (10, 100_000):
            with self.subTest(size=size):
                content = message_content_bytes_from_text("x" * size)
                identity = ObjectId.from_bytes(content)
                store = Objects(content)
                actual = history._read_history_content(
                    MessageContentReader(store, "message"), identity
                )
                self.assertEqual(actual, content)
                self.assertEqual(len(store.reads), 1 if size == 10 else 2)
                self.assertEqual(len(store.metadata_reads), 0 if size == 10 else 1)

    def test_large_body_changed_after_metadata_is_rejected(self):
        from types import SimpleNamespace

        from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

        reader = SimpleNamespace(
            get_bounded=lambda _, max_bytes: None if max_bytes == 65_536 else b"changed",
            inspect_metadata=lambda identity: StoredObject(identity, 100_000),
        )
        identity = ObjectId("a" * 64)
        with self.assertRaises(AgentSessionUnavailable):
            history._read_history_content(reader, identity)
        reader.get_bounded = lambda _, max_bytes: b"x" * (max_bytes + 1)
        with self.assertRaises(ObjectStoreIntegrityError):
            history._read_history_content(reader, identity)

    def test_selected_candidates_include_both_witnesses_and_all_lifecycle_facts(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        connection.execute(
            "CREATE TABLE events(id TEXT, sequence INTEGER, event_type TEXT, payload_json TEXT)"
        )
        connection.execute(
            "CREATE TABLE conversation_agent_turns(turn_id TEXT, conversation_id TEXT, "
            "state TEXT, history_transition_id TEXT)"
        )
        for number, (turn, conversation) in enumerate(
            (
                ("canonical-only", "selected"),
                ("canonical-only", "other"),
                ("moved-projection", "selected"),
                ("moved-fact", "other"),
                (None, "selected"),
                ("unrelated", "other"),
            )
        ):
            connection.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?)",
                (
                    str(number),
                    number,
                    "kernel.conversation.turn.cancelled",
                    json.dumps(
                        {
                            "turn_id": turn,
                            "conversation_id": conversation,
                        }
                    ),
                ),
            )
        connection.executemany(
            "INSERT INTO conversation_agent_turns(turn_id,conversation_id,state) VALUES (?, ?, 'cancelled')",
            (
                ("projection-only", "selected"),
                ("moved-projection", "other"),
                ("moved-fact", "selected"),
                ("unrelated", "other"),
            ),
        )
        rows = connection.execute(
            conversation_candidate_query(
                turn_key="json_extract(payload_json, '$.turn_id')",
                conversation_key="json_extract(payload_json, '$.conversation_id')",
                conversation_bind=":conversation_id",
                ordering="candidates.turn_id",
                history_column=False,
            ),
            {"conversation_id": "selected"},
        ).fetchall()
        identities = {row["selected_turn_id"] for row in rows}
        self.assertEqual(
            identities,
            {
                "canonical-only",
                "projection-only",
                "moved-projection",
                "moved-fact",
                None,
            },
        )
        self.assertEqual(
            [row["id"] for row in rows if row["selected_turn_id"] == "canonical-only"],
            ["0", "1"],
        )
        projected_only = next(row for row in rows if row["selected_turn_id"] == "projection-only")
        self.assertEqual(projected_only["candidate_projected"], 1)
        self.assertIsNone(projected_only["id"])
        self.assertIsNone(next(row for row in rows if row["selected_turn_id"] is None)["id"])

    def test_all_pages_are_read_without_a_candidate_cutoff(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        connection.execute(
            "CREATE TABLE conversation_agent_turns (turn_id TEXT, conversation_id TEXT, "
            "accepted_event_sequence INTEGER, state TEXT, submitted_message_id TEXT, "
            "submitted_content_object_id TEXT, output_message_id TEXT, output_content_object_id TEXT)"
        )
        conversation = "00000000-0000-4000-8000-000000000001"
        for sequence in range(1, 206):
            connection.execute(
                "INSERT INTO conversation_agent_turns VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(sequence),
                    conversation,
                    sequence,
                    "completed",
                    str(sequence),
                    "a" * 64,
                    str(sequence + 300),
                    "b" * 64,
                ),
            )
        pages = []

        def read_page(*, conversation_id, before_sequence, limit):
            values = conversation_history_before(
                connection,
                conversation_id=conversation_id,
                accepted_event_sequence=before_sequence,
                limit=limit,
            )
            pages.append(len(values))
            return values

        values = tuple(
            history.iter_history_before(
                read_page, conversation_id=conversation, before_sequence=206
            )
        )
        self.assertEqual([row.accepted_event_sequence for row in values], list(range(205, 0, -1)))
        self.assertEqual(pages, [100, 100, 5, 0])

    def test_large_original_text_and_all_turns_survive_materialization(self):
        text = "original context " * 2000
        content = message_content_bytes_from_text(text)
        identity = ObjectId.from_bytes(content)

        class Objects:
            def inspect_reference(self, **kwargs):
                return StoredObject(identity, len(content))

            def read(self, **kwargs):
                return content

        candidates = tuple(
            ConversationHistoryTurnCandidate(
                turn_id=f"turn-{i}",
                accepted_event_sequence=i,
                submitted_message_id=f"input-{i}",
                submitted_content_object_id=str(identity),
                output_message_id=f"output-{i}",
                output_content_object_id=str(identity),
            )
            for i in range(125, 0, -1)
        )
        with patch.object(history, "_require_history_candidate_graphs"):
            source, rows = history._materialize_bounded_conversation_history(
                branes=None,
                relations=None,
                objects=Objects(),
                conversation_id="conversation",
                candidates=candidates,
            )
        self.assertFalse(source.truncated)
        self.assertEqual(len(source.messages), 250)
        self.assertEqual([row["accepted_event_sequence"] for row in rows], list(range(1, 126)))
        self.assertTrue(all(message.text_blocks == (text,) for message in source.messages))
        with patch.object(history, "_require_history_candidate_graphs"):
            deferred, deferred_rows = history._materialize_bounded_conversation_history(
                branes=None,
                relations=None,
                objects=Objects(),
                conversation_id="conversation",
                candidates=candidates,
                defer_bodies=True,
            )
        self.assertEqual(deferred_rows, rows)
        self.assertEqual(len(deferred.messages), len(source.messages))
        self.assertTrue(all(message.text_blocks == () for message in deferred.messages))
        self.assertTrue(
            all(
                message.text_metadata[:2] == (len(text), len(text.encode()))
                for message in deferred.messages
            )
        )

    def test_nonadvancing_page_is_rejected_instead_of_looping_or_skipping(self):
        from types import SimpleNamespace

        with self.assertRaises(AgentSessionUnavailable):
            tuple(
                history.iter_history_before(
                    lambda **_: (SimpleNamespace(accepted_event_sequence=3),),
                    conversation_id="conversation",
                    before_sequence=4,
                )
            )


@unittest.skipUnless(ORACLE_AVAILABLE or ORACLE_REQUIRED, "Native Oracle fixture not configured.")
class OraclePersonalTurnTests(unittest.TestCase):
    """Native private custody through the actual claim writer, with synthetic model input."""

    _shared = personal_contract.PersonalTurnContract
    setUp = prepare_personal_turns
    args = _shared.args
    create = _shared.create
    claim = _shared.claim
    _cancel_for_history = _shared._cancel_for_history
    test_missing_terminal_pages_preserve_live_order_and_validate_late_damage = (
        _shared.test_missing_terminal_pages_preserve_live_order_and_validate_late_damage
    )
    test_claim_restart_recovery_and_history_use_exact_canonical_facts = (
        _shared.test_claim_restart_recovery_and_history_use_exact_canonical_facts
    )
    test_foreign_principal_and_stale_scope_never_claim = (
        _shared.test_foreign_principal_and_stale_scope_never_claim
    )
    test_supported_work_is_not_hidden_by_an_earlier_other_profile = (
        _shared.test_supported_work_is_not_hidden_by_an_earlier_other_profile
    )
    test_active_conversation_checks_only_its_canonical_candidate_set = (
        _shared.test_active_conversation_checks_only_its_canonical_candidate_set
    )
    test_bad_dispatch_generation_rolls_back_the_actual_claim = (
        _shared.test_bad_dispatch_generation_rolls_back_the_actual_claim
    )
    test_zero_after_cursor_includes_first_canonical_turn = (
        _shared.test_zero_after_cursor_includes_first_canonical_turn
    )
    test_remote_restart_evidence_preserves_retained_actor_without_new_claim = (
        _shared.test_remote_restart_evidence_preserves_retained_actor_without_new_claim
    )
    test_remote_recovery_requires_private_principal_and_active_writer_scope = (
        _shared.test_remote_recovery_requires_private_principal_and_active_writer_scope
    )
    test_malformed_active_identity_cannot_disappear_before_profile_filtering = (
        _shared.test_malformed_active_identity_cannot_disappear_before_profile_filtering
    )

    def test_active_conversation_uses_correlation_seeks(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_turns.active_for_conversation(turn.conversation_id, **self.args()),
                turn,
            )
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT p.operation,p.options,p.object_name FROM v$sql s JOIN v$sql_plan p "
                "ON p.sql_id=s.sql_id AND p.child_number=s.child_number "
                "WHERE s.parsing_schema_name=:owner "
                "AND LTRIM(s.sql_text,CHR(10)||CHR(13)||' ') LIKE :prefix",
                owner=self.native.owner.namespace,
                prefix="WITH candidates AS (%",
            )
            plan = cursor.fetchall()
        indexes = {
            name
            for operation, options, name in plan
            if operation == "INDEX" and options == "RANGE SCAN"
        }
        self.assertTrue(
            {"EVENTS_CORRELATION_TURN_ID", "EVENTS_CORRELATION_CONVERSATION_ID"} <= indexes, plan
        )
        self.assertFalse(
            any("FULL" in (options or "") and name == "EVENTS" for _, options, name in plan), plan
        )

    @staticmethod
    def sql(session, statement, values=None):
        from branespace.data_layer.oracle.database.statements import execute

        return execute(session.connection, statement, values)

    def test_corruption_in_excluded_profile_fails_before_worker_selection(self):
        other, _ = self.create(personal_contract.DIRECT), self.create()
        with self.storage.session() as session, session.transaction():
            self.sql(
                session,
                "UPDATE conversation_agent_turns SET model_id='changed' WHERE turn_id=:turn_id",
                {"turn_id": other.turn_id},
            )
        with self.storage.session() as session, self.assertRaises(AgentSessionTurnValidationError):
            session.personal_turns.next_queued(**self.args())

    def test_terminal_shaped_facts_do_not_hide_missing_or_forged_terminal_rows(self):
        from uuid import uuid4

        faults = (
            {"source": "invalid.source"},
            {"actor_id": "invalid.actor"},
            {"previous_revision": 2},
            {"event_type": "kernel.conversation.turn.failed"},
            {"conversation_id": str(uuid4())},
        )
        for projected in (False, True):
            for fault in faults:
                with self.subTest(projected=projected, fault=fault):
                    turn = self.create()
                    # Roll back each corruption probe after checking every selector.
                    with (
                        self.storage.session() as session,
                        self.assertRaisesRegex(RuntimeError, "discard terminal probe"),
                        session.transaction() as scope,
                    ):
                        if projected:
                            self.sql(
                                session,
                                "UPDATE conversation_agent_turns SET state='cancelled',terminal_at=:time "
                                "WHERE turn_id=:turn_id",
                                {"time": personal_contract.LATER, "turn_id": turn.turn_id},
                            )
                        else:
                            self.sql(
                                session,
                                "DELETE FROM conversation_agent_turns WHERE turn_id=:turn_id",
                                {"turn_id": turn.turn_id},
                            )
                        payload = dict(
                            turn_id=turn.turn_id,
                            conversation_id=turn.conversation_id,
                            previous_revision=1,
                            reason_code="operator_cancelled",
                            dispatched=False,
                        )
                        payload.update(
                            {key: value for key, value in fault.items() if key in payload}
                        )
                        session.events.append(
                            event_type=fault.get(
                                "event_type", "kernel.conversation.turn.cancelled"
                            ),
                            source=fault.get(
                                "source", personal_contract.AGENT_SESSION_TURN_EVENT_SOURCE
                            ),
                            actor_id=fault.get("actor_id", "local.node.operator"),
                            payload=personal_contract.turn_event_payload(payload),
                        )
                        for read in (
                            lambda: session.personal_turns.next_queued(**self.args(scope)),
                            lambda: session.personal_turns.list_running(
                                limit=1, **self.args(scope)
                            ),
                            lambda turn=turn: session.personal_turns.active_for_conversation(
                                turn.conversation_id, **self.args(scope)
                            ),
                        ):
                            with self.assertRaises(AgentSessionTurnValidationError):
                                read()
                        raise RuntimeError("discard terminal probe")
                    self._cancel_for_history(turn)

    def test_valid_terminal_omission_and_canonical_history_pagination(self):
        turn = self.create()
        cancelled = self._cancel_for_history(turn)
        with self.storage.session() as session:
            self.assertEqual(
                session.personal_turns.history_before(
                    conversation_id=turn.conversation_id,
                    before_sequence=None,
                    limit=1,
                    **self.args(),
                ),
                (cancelled,),
            )
            self.assertEqual(
                session.personal_turns.list_for_conversation(
                    conversation_id=turn.conversation_id, after_sequence=0, limit=1, **self.args()
                ),
                (cancelled,),
            )
            self.assertEqual(
                session.personal_turns.history_before(
                    conversation_id=turn.conversation_id,
                    before_sequence=turn.accepted_event_sequence,
                    limit=1,
                    **self.args(),
                ),
                (),
            )
            with session.transaction():
                self.sql(
                    session,
                    "DELETE FROM conversation_agent_turns WHERE turn_id=:turn_id",
                    {"turn_id": turn.turn_id},
                )
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.history_before(
                    conversation_id=turn.conversation_id,
                    before_sequence=None,
                    limit=1,
                    **self.args(),
                )

    def test_foreign_participants_and_connection_are_rejected(self):
        turn = self.create()
        with self.storage.session() as session, self.storage.session() as other:
            store = session.personal_turns
            for name in (
                "_connection",
                "_turns",
                "_identities",
                "_ownership",
                "_history",
                "_transactions",
            ):
                with (
                    self.subTest(participant=name),
                    patch.object(store, name, getattr(other.personal_turns, name)),
                    self.assertRaises(TransactionScopeError),
                ):
                    store.require_personal_turn(turn.turn_id, **self.args())
            with session.read_snapshot(), self.assertRaises(TransactionScopeError):
                store.insert_queued(turn, **self.args(None))

    def test_cancel_request_and_terminal_use_owned_scope_and_exact_generation(self):
        turn = self.claim(self.create())
        with self.storage.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type="kernel.conversation.turn.cancellation_requested",
                source=personal_contract.AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=personal_contract.turn_event_payload(
                    dict(
                        turn_id=turn.turn_id,
                        conversation_id=turn.conversation_id,
                        previous_revision=turn.revision,
                        generation_id=turn.claimed_generation_id,
                    )
                ),
            )
            requested = session.personal_turns.mark_cancellation_requested(
                **self.args(scope),
                turn_id=turn.turn_id,
                expected_revision=turn.revision,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=personal_contract.LATER,
            )
            event = session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source=personal_contract.AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=personal_contract.turn_event_payload(
                    dict(
                        turn_id=turn.turn_id,
                        conversation_id=turn.conversation_id,
                        previous_revision=requested.revision,
                        generation_id=turn.claimed_generation_id,
                        reason_code="operator_cancelled",
                        dispatched=True,
                    )
                ),
            )
            cancelled = session.personal_turns.mark_cancelled(
                **self.args(scope),
                turn_id=turn.turn_id,
                expected_revision=requested.revision,
                expected_state=requested.state,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=personal_contract.LATER,
            )
        with self.storage.session() as session:
            self.assertEqual(
                session.personal_turns.require_personal_turn(turn.turn_id, **self.args()), cancelled
            )

    def test_cursor_closes_after_early_exit_and_domain_decode_failure(self):
        from branespace.data_layer.oracle.agents.conversations import personal_queries

        turn = self.create()
        with self.storage.session() as session, session.read_snapshot():
            current = session.history.current()
            iterator = personal_queries.active_candidates(session.connection)
            with patch.object(personal_queries, "active_candidates", return_value=iterator):
                with session.personal_turns._active_candidates(self.principal, current) as records:
                    self.assertEqual(next(records), turn)
                self.assertIsNone(iterator.gi_frame)
            iterator = personal_queries.active_candidates(session.connection)
            with (
                patch.object(personal_queries, "active_candidates", return_value=iterator),
                patch.object(
                    session.personal_turns, "_read", side_effect=RuntimeError("decode probe")
                ),
            ):
                with (
                    self.assertRaisesRegex(RuntimeError, "decode probe"),
                    session.personal_turns._active_candidates(self.principal, current) as records,
                ):
                    next(records)
                self.assertIsNone(iterator.gi_frame)

    def test_public_port_parameters_and_defaults_match(self):
        import inspect

        from branespace.data_layer.oracle.agents.conversations.personal import (
            OraclePersonalTurnStore,
        )
        from branespace.kernel.ports.agents.personal_turns import PersonalTurnStore

        for name, method in vars(PersonalTurnStore).items():
            if name.startswith("_") or not callable(method):
                continue
            expected = inspect.signature(method).parameters
            actual = inspect.signature(getattr(OraclePersonalTurnStore, name)).parameters
            self.assertEqual(tuple(expected), tuple(actual), name)
            for key, parameter in expected.items():
                self.assertEqual(
                    (parameter.kind, parameter.default),
                    (actual[key].kind, actual[key].default),
                    (name, key),
                )

    def test_settled_idle_proof_revalidates_projection_changes_and_new_work(self):
        cancelled = self._cancel_for_history(self.create())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.personal_turns,
                "_active_candidates",
                wraps=session.personal_turns._active_candidates,
            ) as scan,
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            scan.assert_not_called()
        queued = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            self.assertEqual(session.personal_turns.next_queued(**self.args(scope)), queued)
        self._cancel_for_history(queued)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        with self.storage.session() as session, session.transaction():
            self.sql(
                session,
                "UPDATE conversation_agent_turns SET state='queued',terminal_at=NULL WHERE turn_id=:turn_id",
                {"turn_id": cancelled.turn_id},
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.next_queued(**self.args())

    @staticmethod
    def close_failure():
        from branespace.data_layer.oracle.database import connection as native

        original = native.oracledb.connect

        class UnconfirmedClose:
            def __init__(self, connection):
                object.__setattr__(self, "native", connection)

            def __getattr__(self, name):
                return getattr(self.native, name)

            def __setattr__(self, name, value):
                setattr(self.native, name, value)

            def close(self):
                self.native.close()
                raise OSError("injected unconfirmed close")

        return patch.object(
            native.oracledb,
            "connect",
            side_effect=lambda *args, **kwargs: UnconfirmedClose(original(*args, **kwargs)),
        )

    def test_unconfirmed_close_cannot_publish_idle_proof_or_change_commit_acknowledgement(self):
        self._cancel_for_history(self.create())
        with (
            self.close_failure(),
            self.assertLogs("branespace.data_layer.oracle.database.connection", level="WARNING"),
        ):
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            self.assertFalse(session.cleanup_receipt.confirmed)
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.personal_turns,
                "_active_candidates",
                wraps=session.personal_turns._active_candidates,
            ) as scan,
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            scan.assert_called_once()
        self.assertTrue(session.cleanup_receipt.confirmed)
        queued = self.create()
        with (
            self.close_failure(),
            self.assertLogs("branespace.data_layer.oracle.database.connection", level="WARNING"),
        ):
            running = self.claim(queued)
        with self.storage.session() as session:
            self.assertEqual(session.personal_turns.get(queued.turn_id, **self.args()), running)

    def test_snapshot_failure_discards_pending_idle_proof(self):
        self._cancel_for_history(self.create())
        with (
            self.assertRaisesRegex(RuntimeError, "snapshot probe"),
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            raise RuntimeError("snapshot probe")
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.personal_turns,
                "_active_candidates",
                wraps=session.personal_turns._active_candidates,
            ) as scan,
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            scan.assert_called_once()

    def test_scoped_attachment_first_appearance_and_stale_record_are_verified(self):
        from tests.integration.substrate.artifacts.test_contextual_turn_storage import (
            ContextualTurnContract,
        )

        context = ContextualTurnContract()
        context.storage, context.home, context.principal = self.storage, self.home, self.principal
        first = context.create()
        with self.storage.session() as session:
            self.assertEqual(
                session.personal_turns.first_appearance_attachment_versions(
                    first, **context.args()
                ),
                frozenset({first.attachments[0].artifact_version_id}),
            )
        context.cancel(first)
        second = context.create(conversation=first.conversation_id, attachment=first.attachments[0])
        with self.storage.session() as session:
            self.assertEqual(session.personal_turns.get(second.turn_id, **context.args()), second)
            self.assertEqual(
                session.personal_turns.first_appearance_attachment_versions(
                    second, **context.args()
                ),
                frozenset(),
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.first_appearance_attachment_versions(first, **context.args())

    def test_mutable_sequence_cannot_demote_latest_canonical_history(self):
        import oracledb

        from tests.integration.substrate.artifacts.test_contextual_turn_storage import (
            ContextualTurnContract,
        )

        context = ContextualTurnContract()
        context.storage, context.home, context.principal = self.storage, self.home, self.principal
        first = context.cancel(context.create())
        second = context.cancel(context.create(conversation=first.conversation_id))
        with self.storage.session() as session, session.transaction():
            with self.assertRaises(oracledb.DatabaseError) as caught:
                self.sql(
                    session,
                    "UPDATE conversation_agent_turns SET accepted_event_sequence=:sequence WHERE turn_id=:turn_id",
                    {"sequence": first.accepted_event_sequence, "turn_id": second.turn_id},
                )
            self.assertEqual(caught.exception.args[0].code, 20012)
        with self.storage.session() as session:
            self.assertEqual(
                session.personal_turns.history_before(
                    conversation_id=first.conversation_id,
                    before_sequence=None,
                    limit=1,
                    **context.args(),
                ),
                (second,),
            )

    def test_malformed_conversation_identity_survives_page_filtering(self):
        turn = self.create()
        for invalid in (None, 1, "", turn.turn_id + "suffix"):
            with (
                self.subTest(invalid=invalid),
                self.native.without_message_projection_for_corruption(),
                self.storage.session() as session,
                self.assertRaisesRegex(RuntimeError, "discard identity probe"),
                session.transaction() as scope,
            ):
                fact = session.events.get_event(turn.accepted_event_id)
                session.events.append(
                    event_type=fact.event_type,
                    source=fact.source,
                    actor_id=fact.actor_id,
                    payload=dict(fact.payload) | {"turn_id": invalid},
                )
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.personal_turns.list_for_conversation(
                        conversation_id=turn.conversation_id,
                        after_sequence=2**62,
                        limit=1,
                        **self.args(scope),
                    )
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.personal_turns.history_before(
                        conversation_id=turn.conversation_id,
                        before_sequence=1,
                        limit=1,
                        **self.args(scope),
                    )
                raise RuntimeError("discard identity probe")
