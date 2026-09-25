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
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text,
)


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
