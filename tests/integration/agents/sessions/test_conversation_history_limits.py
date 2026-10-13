from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.sessions.context import history
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.history import (
    ConversationHistoryTurnCandidate,
    conversation_history_before,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT,
    AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT,
    AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
    AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.persistence import test_personal_turn_storage as personal_contract
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_turns import prepare_personal_turns


class ConversationHistorySelectionLimitTests(unittest.TestCase):
    def test_candidate_query_fetches_only_the_newest_twenty_plus_sentinel(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        connection.execute(
            """
            CREATE TABLE conversation_agent_turns (
                turn_id TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                accepted_event_sequence INTEGER NOT NULL,
                state TEXT NOT NULL,
                submitted_message_id TEXT,
                submitted_content_object_id TEXT,
                output_message_id TEXT,
                output_content_object_id TEXT
            )
            """
        )
        conversation_id = "00000000-0000-4000-8000-000000000001"
        other_conversation_id = "00000000-0000-4000-8000-000000000002"
        for sequence in range(1, 26):
            _insert_candidate_row(
                connection,
                conversation_id=conversation_id,
                sequence=sequence,
                state="completed",
            )
        for offset, state in enumerate(
            (
                "queued",
                "running",
                "cancellation_requested",
                "cancelled",
                "failed",
                "outcome_unknown",
            ),
            start=30,
        ):
            _insert_candidate_row(
                connection,
                conversation_id=conversation_id,
                sequence=offset,
                state=state,
            )
        _insert_candidate_row(
            connection,
            conversation_id=conversation_id,
            sequence=100,
            state="completed",
        )
        _insert_candidate_row(
            connection,
            conversation_id=other_conversation_id,
            sequence=99,
            state="completed",
        )

        candidates = SQLiteAgentSessionTurnStore(connection).completed_before(
            conversation_id=conversation_id,
            accepted_event_sequence=100,
            limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
        )

        self.assertEqual(AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT, 20)
        self.assertEqual(AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT, 21)
        self.assertEqual(len(candidates), 21)
        self.assertEqual(
            tuple(candidate.accepted_event_sequence for candidate in candidates),
            tuple(range(25, 4, -1)),
        )

        current = conversation_history_before(
            connection, conversation_id=conversation_id, accepted_event_sequence=100, limit=21
        )
        self.assertEqual(
            tuple(row.accepted_event_sequence for row in current), (34, 33, *range(25, 6, -1))
        )
        self.assertEqual(tuple(row.state.value for row in current[:2]), ("failed", "cancelled"))
        with self.assertRaises(ValueError):
            conversation_history_before(
                connection, conversation_id=conversation_id, accepted_event_sequence=100, limit=22
            )

    def test_materializer_enforces_every_numeric_limit_and_stop_not_skip(self) -> None:
        self.assertEqual(AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT, 10)
        self.assertEqual(AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT, 20)
        self.assertEqual(AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT, 4 * 1024 * 1024)
        self.assertEqual(
            AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
            8 * 1024 * 1024,
        )
        self.assertEqual(AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT, 12_000)

        with (
            self.subTest("ten newest whole pairs are returned in oldest-first order"),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            root = Path(tmpdir)
            candidates = tuple(_stored_candidate(root, sequence) for sequence in range(12, 0, -1))
            source, pairs = _materialize(root, candidates)

            self.assertTrue(source.truncated)
            self.assertEqual(len(pairs), AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT)
            self.assertEqual(
                len(source.messages),
                AGENT_SESSION_HISTORY_SELECTED_MESSAGE_LIMIT,
            )
            self.assertEqual(
                tuple(pair["accepted_event_sequence"] for pair in pairs),
                tuple(range(3, 13)),
            )
            self.assertEqual(
                tuple((message.role, message.text_blocks[0]) for message in source.messages),
                tuple(
                    item
                    for sequence in range(3, 13)
                    for item in (
                        ("user", f"question-{sequence}"),
                        ("assistant", f"answer-{sequence}"),
                    )
                ),
            )

        with (
            self.subTest("an oversized newest object fails instead of skipping older"),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            root = Path(tmpdir)
            oversized = _store_message_with_size(
                root,
                "oversized-newest",
                AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT + 1,
            )
            normal = _store_message(root, "normal")
            candidates = (
                _candidate(2, oversized, normal),
                _candidate(1, normal, normal),
            )

            with self.assertRaises(AgentSessionUnavailable):
                _materialize(root, candidates)

        with (
            self.subTest("aggregate-byte overflow stops before an older substitute"),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            root = Path(tmpdir)
            per_object_size = AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT // 4 + 100
            newest_submitted = _store_message_with_size(
                root,
                "newest-user",
                per_object_size,
            )
            newest_output = _store_message_with_size(
                root,
                "newest-assistant",
                per_object_size,
            )
            overflow_submitted = _store_message_with_size(
                root,
                "overflow-user",
                per_object_size,
            )
            overflow_output = _store_message_with_size(
                root,
                "overflow-assistant",
                per_object_size,
            )
            older = _store_message(root, "older-small")
            candidates = (
                _candidate(3, newest_submitted, newest_output),
                _candidate(2, overflow_submitted, overflow_output),
                _candidate(1, older, older),
            )

            source, pairs = _materialize(root, candidates)

            self.assertTrue(source.truncated)
            self.assertEqual(
                tuple(pair["accepted_event_sequence"] for pair in pairs),
                (3,),
            )
            self.assertEqual(
                tuple(message.text_blocks[0] for message in source.messages),
                ("newest-user", "newest-assistant"),
            )

        with (
            self.subTest("an over-budget newest pair fails instead of returning empty history"),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            root = Path(tmpdir)
            submitted_text = "newest-user"
            output_text = "newest-assistant"
            newest_submitted = _store_message(root, submitted_text)
            newest_output = _store_message(root, output_text)
            turn_object_bytes = sum(
                len(message_content_bytes_from_text(text)) for text in (submitted_text, output_text)
            )
            candidates = (_candidate(1, newest_submitted, newest_output),)

            with (
                patch.object(
                    history,
                    "AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT",
                    turn_object_bytes - 1,
                ),
                self.assertRaisesRegex(
                    AgentSessionUnavailable,
                    "newest conversation history turn exceeds the aggregate object-byte",
                ),
            ):
                _materialize(root, candidates)

        with (
            self.subTest("text overflow stops before an older substitute"),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            root = Path(tmpdir)
            newest_submitted = _store_message(root, "u" * 4_000)
            newest_output = _store_message(root, "a" * 4_000)
            overflow_submitted = _store_message(root, "x" * 3_000)
            overflow_output = _store_message(root, "y" * 2_001)
            older = _store_message(root, "older-small")
            candidates = (
                _candidate(3, newest_submitted, newest_output),
                _candidate(2, overflow_submitted, overflow_output),
                _candidate(1, older, older),
            )

            source, pairs = _materialize(root, candidates)

            self.assertTrue(source.truncated)
            self.assertEqual(
                tuple(pair["accepted_event_sequence"] for pair in pairs),
                (3,),
            )
            self.assertEqual(
                sum(len(block) for message in source.messages for block in message.text_blocks),
                8_000,
            )

        with (
            self.subTest(
                "an over-budget newest decoded pair fails instead of returning empty history"
            ),
            tempfile.TemporaryDirectory() as tmpdir,
        ):
            root = Path(tmpdir)
            newest_submitted = _store_message(root, "u" * 6_000)
            newest_output = _store_message(root, "a" * 6_001)
            candidates = (_candidate(1, newest_submitted, newest_output),)

            with self.assertRaisesRegex(
                AgentSessionUnavailable,
                "newest conversation history turn exceeds the decoded-text hard limit",
            ):
                _materialize(root, candidates)


def _insert_candidate_row(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    sequence: int,
    state: str,
) -> None:
    suffix = f"{sequence:012d}"
    connection.execute(
        """
        INSERT INTO conversation_agent_turns (
            turn_id,
            conversation_id,
            accepted_event_sequence,
            state,
            submitted_message_id,
            submitted_content_object_id,
            output_message_id,
            output_content_object_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"00000000-0000-4000-8001-{suffix}",
            conversation_id,
            sequence,
            state,
            f"00000000-0000-4000-8002-{suffix}",
            f"{sequence:064x}",
            f"00000000-0000-4000-8003-{suffix}",
            f"{sequence + 1:064x}",
        ),
    )


def _stored_candidate(root: Path, sequence: int) -> ConversationHistoryTurnCandidate:
    return _candidate(
        sequence,
        _store_message(root, f"question-{sequence}"),
        _store_message(root, f"answer-{sequence}"),
    )


def _candidate(
    sequence: int,
    submitted_object_id: str,
    output_object_id: str,
) -> ConversationHistoryTurnCandidate:
    return ConversationHistoryTurnCandidate(
        turn_id=f"turn-{sequence}",
        accepted_event_sequence=sequence,
        submitted_message_id=f"submitted-{sequence}",
        submitted_content_object_id=submitted_object_id,
        output_message_id=f"output-{sequence}",
        output_content_object_id=output_object_id,
    )


def _store_message(root: Path, text: str) -> str:
    object_root = root / "objects"
    object_root.mkdir(parents=True, exist_ok=True)
    return (
        LocalObjectStore(root=object_root)
        .put(message_content_bytes_from_text(text))
        .object_id.value
    )


def _store_message_with_size(root: Path, text: str, size: int) -> str:
    encoded = message_content_bytes_from_text(text)
    if size < len(encoded):
        raise ValueError("requested object size is smaller than its message envelope.")
    content = b" " * (size - len(encoded)) + encoded
    object_root = root / "objects"
    object_root.mkdir(parents=True, exist_ok=True)
    return LocalObjectStore(root=object_root).put(content).object_id.value


def _materialize(
    root: Path,
    candidates: tuple[ConversationHistoryTurnCandidate, ...],
):
    with (
        patch.object(
            history,
            "_require_history_candidate_graph",
        ),
        closing(sqlite3.connect(":memory:")) as connection,
    ):
        return history._materialize_bounded_conversation_history(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            objects=LocalObjectStore(root=root / "objects"),
            conversation_id="conversation-under-test",
            candidates=candidates,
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
