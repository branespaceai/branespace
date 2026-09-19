from __future__ import annotations

import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS,
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticFocusPageStore,
    SpatialSemanticFocusPageValidationError,
    read_spatial_semantic_focus_page,
)


class SpatialSemanticFocusPageStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        _create_schema(self.connection)

    def tearDown(self) -> None:
        self.connection.close()

    def test_pages_every_eligible_completed_turn_newest_first_with_closed_bounds(self) -> None:
        session_id = _id(1)
        _insert_session(self.connection, session_id, archived=False)
        for sequence in range(1, 19):
            _insert_turn(
                self.connection,
                session_id=session_id,
                identity=100 + sequence,
                accepted_event_sequence=sequence,
                state="completed",
            )
        _insert_turn(
            self.connection,
            session_id=session_id,
            identity=200,
            accepted_event_sequence=100,
            state="failed",
        )
        _insert_turn(
            self.connection,
            session_id=session_id,
            identity=201,
            accepted_event_sequence=99,
            state="completed",
            include_output=False,
        )

        pages = []
        cursor = None
        while True:
            page = SpatialSemanticFocusPageStore(self.connection).read_page(
                focus_session_id=session_id,
                focus_turn_id=None,
                corpus_revision=500,
                cursor=cursor,
            )
            self.assertIsNotNone(page)
            assert page is not None
            pages.append(page)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor

        self.assertEqual(tuple(len(page.records) for page in pages), (8, 8, 2))
        self.assertTrue(
            all(len(page.records) <= MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS for page in pages)
        )
        self.assertTrue(
            all(
                page.message_item_count <= MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS
                for page in pages
            )
        )
        self.assertEqual(
            tuple(record.accepted_event_sequence for page in pages for record in page.records),
            tuple(range(18, 0, -1)),
        )
        self.assertTrue(all(page.corpus_revision == 500 for page in pages))

    def test_keyset_tie_break_is_deterministic_across_page_boundary(self) -> None:
        session_id = _id(1)
        _insert_session(self.connection, session_id, archived=False)
        turn_ids = []
        for identity in range(100, 110):
            turn_ids.append(_id(identity))
            _insert_turn(
                self.connection,
                session_id=session_id,
                identity=identity,
                accepted_event_sequence=50,
                state="completed",
            )

        first = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=session_id,
            focus_turn_id=None,
            corpus_revision=60,
        )
        self.assertIsNotNone(first)
        assert first is not None and first.next_cursor is not None
        second = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=session_id,
            focus_turn_id=None,
            corpus_revision=60,
            cursor=first.next_cursor,
        )
        self.assertIsNotNone(second)
        assert second is not None

        self.assertEqual(
            tuple(record.turn_id for record in (*first.records, *second.records)),
            tuple(sorted(turn_ids, reverse=True)),
        )
        self.assertIsNone(second.next_cursor)

    def test_exact_turn_returns_only_that_completed_turn(self) -> None:
        session_id = _id(1)
        _insert_session(self.connection, session_id, archived=False)
        completed_turn_id = _insert_turn(
            self.connection,
            session_id=session_id,
            identity=10,
            accepted_event_sequence=1,
            state="completed",
        )
        failed_turn_id = _insert_turn(
            self.connection,
            session_id=session_id,
            identity=20,
            accepted_event_sequence=2,
            state="failed",
        )

        completed = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=session_id,
            focus_turn_id=completed_turn_id,
            corpus_revision=3,
        )
        incomplete = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=session_id,
            focus_turn_id=failed_turn_id,
            corpus_revision=3,
        )

        self.assertIsNotNone(completed)
        self.assertIsNotNone(incomplete)
        assert completed is not None and incomplete is not None
        self.assertEqual(
            tuple(record.turn_id for record in completed.records), (completed_turn_id,)
        )
        self.assertEqual(completed.message_item_count, 2)
        self.assertIsNone(completed.next_cursor)
        self.assertEqual(incomplete.records, ())
        self.assertIsNone(incomplete.next_cursor)

    def test_archived_or_missing_focus_never_yields_turns(self) -> None:
        archived_session_id = _id(1)
        _insert_session(self.connection, archived_session_id, archived=True)
        _insert_turn(
            self.connection,
            session_id=archived_session_id,
            identity=10,
            accepted_event_sequence=1,
            state="completed",
        )

        archived = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=archived_session_id,
            focus_turn_id=None,
            corpus_revision=2,
        )
        missing = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=_id(999),
            focus_turn_id=None,
            corpus_revision=2,
        )

        self.assertIsNotNone(archived)
        assert archived is not None
        self.assertTrue(archived.focus_archived)
        self.assertEqual(archived.records, ())
        self.assertIsNone(archived.next_cursor)
        self.assertIsNone(missing)

    def test_cursor_is_bound_to_exact_focus_and_corpus_revision(self) -> None:
        first_session_id = _id(1)
        second_session_id = _id(2)
        _insert_session(self.connection, first_session_id, archived=False)
        _insert_session(self.connection, second_session_id, archived=False)
        for sequence in range(1, 10):
            _insert_turn(
                self.connection,
                session_id=first_session_id,
                identity=100 + sequence,
                accepted_event_sequence=sequence,
                state="completed",
            )
        first = SpatialSemanticFocusPageStore(self.connection).read_page(
            focus_session_id=first_session_id,
            focus_turn_id=None,
            corpus_revision=10,
        )
        self.assertIsNotNone(first)
        assert first is not None and first.next_cursor is not None

        invalid_requests = (
            {
                "focus_session_id": first_session_id,
                "focus_turn_id": None,
                "corpus_revision": 11,
            },
            {
                "focus_session_id": second_session_id,
                "focus_turn_id": None,
                "corpus_revision": 10,
            },
            {
                "focus_session_id": first_session_id,
                "focus_turn_id": first.records[0].turn_id,
                "corpus_revision": 10,
            },
        )
        for request in invalid_requests:
            with (
                self.subTest(request=request),
                self.assertRaises(SpatialSemanticFocusPageValidationError),
            ):
                SpatialSemanticFocusPageStore(self.connection).read_page(
                    **request,
                    cursor=first.next_cursor,
                )

    def test_corpus_revision_must_be_a_nonnegative_signed_integer(self) -> None:
        session_id = _id(1)
        _insert_session(self.connection, session_id, archived=False)

        for invalid in (True, -1, 1 << 63):
            with (
                self.subTest(revision=invalid),
                self.assertRaises(SpatialSemanticFocusPageValidationError),
            ):
                SpatialSemanticFocusPageStore(self.connection).read_page(
                    focus_session_id=session_id,
                    focus_turn_id=None,
                    corpus_revision=invalid,
                )

    def test_targeted_record_read_reloads_one_page_without_attachments(self) -> None:
        session_id = _id(1)
        _insert_session(self.connection, session_id, archived=False)
        for sequence in range(1, 10):
            _insert_turn(
                self.connection,
                session_id=session_id,
                identity=100 + sequence,
                accepted_event_sequence=sequence,
                state="completed",
            )
        store = SpatialSemanticFocusPageStore(self.connection)
        page = store.read_page(
            focus_session_id=session_id,
            focus_turn_id=None,
            corpus_revision=10,
        )
        self.assertIsNotNone(page)
        assert page is not None

        reread = store.read_records(
            focus_session_id=session_id,
            turn_ids=tuple(record.turn_id for record in page.records),
            corpus_revision=10,
        )

        self.assertIsNotNone(reread)
        assert reread is not None
        self.assertEqual(reread.corpus_revision, 10)
        self.assertEqual(reread.records, page.records)

    def test_targeted_record_read_is_bounded_unique_and_currently_eligible(self) -> None:
        session_id = _id(1)
        _insert_session(self.connection, session_id, archived=False)
        completed_turn_id = _insert_turn(
            self.connection,
            session_id=session_id,
            identity=10,
            accepted_event_sequence=1,
            state="completed",
        )
        failed_turn_id = _insert_turn(
            self.connection,
            session_id=session_id,
            identity=20,
            accepted_event_sequence=2,
            state="failed",
        )
        store = SpatialSemanticFocusPageStore(self.connection)

        reread = store.read_records(
            focus_session_id=session_id,
            turn_ids=(failed_turn_id, completed_turn_id),
            corpus_revision=3,
        )

        self.assertIsNotNone(reread)
        assert reread is not None
        self.assertEqual(tuple(record.turn_id for record in reread.records), (completed_turn_id,))
        invalid_turn_sets = (
            (),
            (completed_turn_id, completed_turn_id),
            tuple(_id(1_000 + index) for index in range(9)),
        )
        for turn_ids in invalid_turn_sets:
            with (
                self.subTest(turn_ids=turn_ids),
                self.assertRaises(SpatialSemanticFocusPageValidationError),
            ):
                store.read_records(
                    focus_session_id=session_id,
                    turn_ids=turn_ids,
                    corpus_revision=3,
                )


class SpatialSemanticFocusPageReaderTests(unittest.TestCase):
    def test_public_reader_opens_the_home_database_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            path = database_path(app_home)
            path.parent.mkdir(parents=True)
            connection = sqlite3.connect(path)
            connection.row_factory = sqlite3.Row
            try:
                _create_schema(connection)
                session_id = _id(1)
                _insert_session(connection, session_id, archived=False)
                turn_id = _insert_turn(
                    connection,
                    session_id=session_id,
                    identity=10,
                    accepted_event_sequence=1,
                    state="completed",
                )
                connection.commit()
            finally:
                connection.close()

            page = read_spatial_semantic_focus_page(
                app_home=app_home,
                focus_session_id=session_id,
                focus_turn_id=None,
                corpus_revision=2,
            )

        self.assertIsNotNone(page)
        assert page is not None
        self.assertEqual(tuple(record.turn_id for record in page.records), (turn_id,))


def _create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE branes (
            id TEXT PRIMARY KEY,
            brane_type TEXT NOT NULL
        );
        CREATE TABLE conversation_agent_sessions (
            conversation_id TEXT PRIMARY KEY,
            title_override TEXT,
            archived INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE conversation_agent_turns (
            turn_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            state TEXT NOT NULL,
            submitted_message_id TEXT NOT NULL,
            submitted_content_object_id TEXT NOT NULL,
            output_message_id TEXT,
            output_content_object_id TEXT,
            created_at TEXT NOT NULL,
            terminal_at TEXT,
            updated_at TEXT NOT NULL,
            accepted_event_sequence INTEGER NOT NULL,
            latest_event_sequence INTEGER NOT NULL
        );
        CREATE INDEX conversation_agent_turns_conversation_sequence_idx
        ON conversation_agent_turns (conversation_id, accepted_event_sequence);
        """
    )


def _insert_session(
    connection: sqlite3.Connection,
    session_id: str,
    *,
    archived: bool,
) -> None:
    connection.execute(
        "INSERT INTO branes (id, brane_type) VALUES (?, 'core.conversation')",
        (session_id,),
    )
    connection.execute(
        """
        INSERT INTO conversation_agent_sessions (
            conversation_id, title_override, archived, updated_at
        ) VALUES (?, ?, ?, '2026-08-31T12:00:00.000Z')
        """,
        (session_id, f"Session {session_id}", int(archived)),
    )


def _insert_turn(
    connection: sqlite3.Connection,
    *,
    session_id: str,
    identity: int,
    accepted_event_sequence: int,
    state: str,
    include_output: bool = True,
) -> str:
    turn_id = _id(identity)
    connection.execute(
        """
        INSERT INTO conversation_agent_turns (
            turn_id,
            conversation_id,
            state,
            submitted_message_id,
            submitted_content_object_id,
            output_message_id,
            output_content_object_id,
            created_at,
            terminal_at,
            updated_at,
            accepted_event_sequence,
            latest_event_sequence
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            turn_id,
            session_id,
            state,
            _id(identity + 1_000),
            f"{identity:064x}",
            _id(identity + 2_000) if include_output else None,
            f"{identity + 1:064x}" if include_output else None,
            "2026-08-31T12:00:00.000Z",
            "2026-08-31T12:00:01.000Z",
            "2026-08-31T12:00:01.000Z",
            accepted_event_sequence,
            accepted_event_sequence + 1,
        ),
    )
    return turn_id


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
