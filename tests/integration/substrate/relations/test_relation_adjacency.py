from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import (
    RelationReadError,
    SQLiteRelationStore,
    read_relation_adjacency_before_window,
    read_relation_adjacency_latest_window,
    read_relation_adjacency_window,
    read_relation_results_by_types,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.services.branes.service import BraneRegistryService

CONVERSATION_MESSAGE_RELATION = "core.conversation.has_message"


class RelationAdjacencyProjectionTests(unittest.TestCase):
    def test_relation_creation_projects_bidirectional_adjacency_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, message, relation = create_conversation_message_relation(app_home)

            conversation_entries = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                after_sequence=0,
                limit=10,
            )
            message_entries = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=message.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                after_sequence=0,
                limit=10,
            )

        self.assertEqual(len(conversation_entries), 1)
        self.assertEqual(len(message_entries), 1)
        self.assertEqual(conversation_entries[0].relation_id, relation.id)
        self.assertEqual(conversation_entries[0].peer_role, "message")
        self.assertEqual(conversation_entries[0].peer_target_type, RelationTargetType.BRANE.value)
        self.assertEqual(conversation_entries[0].peer_target_id, message.id)
        self.assertEqual(message_entries[0].relation_id, relation.id)
        self.assertEqual(message_entries[0].peer_role, "conversation")
        self.assertEqual(message_entries[0].peer_target_type, RelationTargetType.BRANE.value)
        self.assertEqual(message_entries[0].peer_target_id, conversation.id)
        self.assertEqual(
            conversation_entries[0].source_event_sequence,
            message_entries[0].source_event_sequence,
        )

    def test_read_relation_adjacency_window_applies_strict_after_cursor_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                service = brane_service(connection)
                conversation = service.create_brane(
                    brane_type="core.conversation",
                    actor_id="user",
                )
                first_message, first_relation = append_message(service, conversation.id)
                second_message, second_relation = append_message(service, conversation.id)

            first_window = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                after_sequence=0,
                limit=1,
            )
            second_window = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                after_sequence=first_window[0].source_event_sequence,
                limit=1,
            )
            empty_window = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                after_sequence=second_window[0].source_event_sequence,
                limit=1,
            )

        self.assertEqual(len(first_window), 1)
        self.assertEqual(first_window[0].relation_id, first_relation.id)
        self.assertEqual(first_window[0].peer_target_id, first_message.id)
        self.assertEqual(len(second_window), 1)
        self.assertEqual(second_window[0].relation_id, second_relation.id)
        self.assertEqual(second_window[0].peer_target_id, second_message.id)
        self.assertGreater(
            second_window[0].source_event_sequence,
            first_window[0].source_event_sequence,
        )
        self.assertEqual(empty_window, ())

    def test_adjacency_read_rejects_non_integer_projected_source_event_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, _message, relation = create_conversation_message_relation(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE relation_adjacency
                    SET source_event_sequence = 'oops'
                    WHERE anchor_target_type = 'brane'
                        AND anchor_target_id = ?
                        AND relation_id = ?
                    """,
                    (conversation.id, relation.id),
                )

            with self.assertRaisesRegex(
                RelationReadError,
                "relation adjacency contains invalid data",
            ):
                read_relation_adjacency_window(
                    database_path(app_home),
                    anchor_target_type=RelationTargetType.BRANE.value,
                    anchor_target_id=conversation.id,
                    relation_type=CONVERSATION_MESSAGE_RELATION,
                    after_sequence=0,
                    limit=10,
                )

    def test_adjacency_read_rejects_source_event_id_mismatched_with_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, _message, relation = create_conversation_message_relation(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                other_event = SQLiteEventStore(connection).append(
                    event_type="kernel.unrelated.event",
                    actor_id="system",
                    source="test",
                    payload={},
                )
                connection.execute(
                    """
                    UPDATE relation_adjacency
                    SET source_event_id = ?
                    WHERE anchor_target_type = 'brane'
                        AND anchor_target_id = ?
                        AND relation_id = ?
                    """,
                    (other_event.id, conversation.id, relation.id),
                )

            with self.assertRaisesRegex(
                RelationReadError,
                "relation adjacency contains invalid data",
            ):
                read_relation_adjacency_window(
                    database_path(app_home),
                    anchor_target_type=RelationTargetType.BRANE.value,
                    anchor_target_id=conversation.id,
                    relation_type=CONVERSATION_MESSAGE_RELATION,
                    after_sequence=0,
                    limit=10,
                )

    def test_adjacency_read_rejects_peer_not_backed_by_relation_participant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, _message, relation = create_conversation_message_relation(app_home)
            _other_conversation, other_message, _other_relation = (
                create_conversation_message_relation(app_home)
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE relation_adjacency
                    SET peer_target_id = ?
                    WHERE anchor_target_type = 'brane'
                        AND anchor_target_id = ?
                        AND relation_id = ?
                    """,
                    (other_message.id, conversation.id, relation.id),
                )

            with self.assertRaisesRegex(
                RelationReadError,
                "relation adjacency contains invalid data",
            ):
                read_relation_adjacency_window(
                    database_path(app_home),
                    anchor_target_type=RelationTargetType.BRANE.value,
                    anchor_target_id=conversation.id,
                    relation_type=CONVERSATION_MESSAGE_RELATION,
                    after_sequence=0,
                    limit=10,
                )

    def test_adjacency_read_rejects_values_outside_sqlite_integer_range(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, _message, _relation = create_conversation_message_relation(app_home)

            with self.assertRaisesRegex(BraneValidationError, "SQLite integer range"):
                read_relation_adjacency_window(
                    database_path(app_home),
                    anchor_target_type=RelationTargetType.BRANE.value,
                    anchor_target_id=conversation.id,
                    relation_type=CONVERSATION_MESSAGE_RELATION,
                    after_sequence=2**100,
                    limit=10,
                )
            with self.assertRaisesRegex(BraneValidationError, "SQLite integer range"):
                read_relation_adjacency_latest_window(
                    database_path(app_home),
                    anchor_target_type=RelationTargetType.BRANE.value,
                    anchor_target_id=conversation.id,
                    relation_type=CONVERSATION_MESSAGE_RELATION,
                    limit=2**100,
                )

    def test_read_relation_adjacency_window_does_not_split_rows_sharing_cursor_sequence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                service = brane_service(connection)
                conversation = service.create_brane(
                    brane_type="core.conversation",
                    actor_id="user",
                )
                first_message = service.create_brane(brane_type="core.message", actor_id="user")
                second_message = service.create_brane(brane_type="core.message", actor_id="user")
                relation = service.create_relation(
                    relation_type="core.conversation.related_messages",
                    participants=(
                        RelationParticipant(
                            role="conversation",
                            target_type=RelationTargetType.BRANE,
                            target_id=conversation.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=first_message.id,
                            position=2,
                        ),
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=second_message.id,
                            position=3,
                        ),
                    ),
                    actor_id="user",
                )

            first_window = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type="core.conversation.related_messages",
                after_sequence=0,
                limit=1,
            )
            next_window = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type="core.conversation.related_messages",
                after_sequence=first_window[0].source_event_sequence,
                limit=1,
            )

        self.assertEqual(
            {entry.peer_target_id for entry in first_window},
            {first_message.id, second_message.id},
        )
        self.assertEqual({entry.relation_id for entry in first_window}, {relation.id})
        self.assertEqual(next_window, ())

    def test_relation_adjacency_window_query_uses_anchor_cursor_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, _message, _relation = create_conversation_message_relation(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                captured_connection = CapturingConnection(connection)
                with patch(
                    "branespace.data_layer.sqlite.substrate.relations.store.connect_readonly_database",
                    return_value=captured_connection,
                ):
                    read_relation_adjacency_window(
                        database_path(app_home),
                        anchor_target_type=RelationTargetType.BRANE.value,
                        anchor_target_id=conversation.id,
                        relation_type=CONVERSATION_MESSAGE_RELATION,
                        after_sequence=0,
                        limit=10,
                    )
                assert captured_connection.sql is not None
                plan_rows = connection.execute(
                    f"EXPLAIN QUERY PLAN {captured_connection.sql}",
                    captured_connection.parameters,
                ).fetchall()

            plan_detail = " ".join(row["detail"] for row in plan_rows)

        self.assertIn("relation_adjacency_anchor_cursor_idx", plan_detail)

    def test_read_relation_adjacency_latest_window_returns_descending_bounded_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                service = brane_service(connection)
                conversation = service.create_brane(
                    brane_type="core.conversation",
                    actor_id="user",
                )
                first_message, _first_relation = append_message(service, conversation.id)
                second_message, _second_relation = append_message(service, conversation.id)
                third_message, _third_relation = append_message(service, conversation.id)

            latest = read_relation_adjacency_latest_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                limit=2,
            )

        self.assertEqual(len(latest), 2)
        self.assertEqual(
            [entry.peer_target_id for entry in latest],
            [third_message.id, second_message.id],
        )
        self.assertGreater(latest[0].source_event_sequence, latest[1].source_event_sequence)
        self.assertNotIn(first_message.id, [entry.peer_target_id for entry in latest])

    def test_read_relation_adjacency_before_window_returns_rows_older_than_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                service = brane_service(connection)
                conversation = service.create_brane(
                    brane_type="core.conversation",
                    actor_id="user",
                )
                first_message, _first_relation = append_message(service, conversation.id)
                second_message, _second_relation = append_message(service, conversation.id)
                third_message, _third_relation = append_message(service, conversation.id)

            latest = read_relation_adjacency_latest_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                limit=1,
            )
            older = read_relation_adjacency_before_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                before_sequence=latest[0].source_event_sequence,
                limit=10,
            )
            bounded_older = read_relation_adjacency_before_window(
                database_path(app_home),
                anchor_target_type=RelationTargetType.BRANE.value,
                anchor_target_id=conversation.id,
                relation_type=CONVERSATION_MESSAGE_RELATION,
                before_sequence=latest[0].source_event_sequence,
                limit=1,
            )

        self.assertEqual(
            [entry.peer_target_id for entry in older],
            [second_message.id, first_message.id],
        )
        self.assertEqual([entry.peer_target_id for entry in bounded_older], [second_message.id])
        self.assertNotIn(third_message.id, [entry.peer_target_id for entry in older])
        self.assertGreater(older[0].source_event_sequence, older[1].source_event_sequence)
        self.assertLess(older[0].source_event_sequence, latest[0].source_event_sequence)

    def test_relation_adjacency_latest_and_before_queries_use_anchor_cursor_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            conversation, _message, _relation = create_conversation_message_relation(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                latest_capture = CapturingConnection(connection)
                with patch(
                    "branespace.data_layer.sqlite.substrate.relations.store.connect_readonly_database",
                    return_value=latest_capture,
                ):
                    read_relation_adjacency_latest_window(
                        database_path(app_home),
                        anchor_target_type=RelationTargetType.BRANE.value,
                        anchor_target_id=conversation.id,
                        relation_type=CONVERSATION_MESSAGE_RELATION,
                        limit=10,
                    )
                assert latest_capture.sql is not None
                latest_plan = " ".join(
                    row["detail"]
                    for row in connection.execute(
                        f"EXPLAIN QUERY PLAN {latest_capture.sql}",
                        latest_capture.parameters,
                    ).fetchall()
                )
                before_capture = CapturingConnection(connection)
                with patch(
                    "branespace.data_layer.sqlite.substrate.relations.store.connect_readonly_database",
                    return_value=before_capture,
                ):
                    read_relation_adjacency_before_window(
                        database_path(app_home),
                        anchor_target_type=RelationTargetType.BRANE.value,
                        anchor_target_id=conversation.id,
                        relation_type=CONVERSATION_MESSAGE_RELATION,
                        before_sequence=999999,
                        limit=10,
                    )
                assert before_capture.sql is not None
                before_plan = " ".join(
                    row["detail"]
                    for row in connection.execute(
                        f"EXPLAIN QUERY PLAN {before_capture.sql}",
                        before_capture.parameters,
                    ).fetchall()
                )

        self.assertIn("relation_adjacency_anchor_cursor_idx", latest_plan)
        self.assertIn("relation_adjacency_anchor_cursor_idx", before_plan)

    def test_read_relation_results_by_types_returns_bounded_type_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                service = brane_service(connection)
                conversation = service.create_brane(
                    brane_type="core.conversation",
                    actor_id="user",
                )
                _first_message, first_relation = append_message(service, conversation.id)
                _second_message, second_relation = append_message(service, conversation.id)

            results = read_relation_results_by_types(
                database_path(app_home),
                relation_types=(CONVERSATION_MESSAGE_RELATION,),
                limit=1,
            )
            all_results = read_relation_results_by_types(
                database_path(app_home),
                relation_types=(CONVERSATION_MESSAGE_RELATION,),
                limit=10,
            )

        self.assertEqual(len(results), 1)
        self.assertIn(results[0].relation_id, {first_relation.id, second_relation.id})
        self.assertIsNotNone(results[0].relation)
        self.assertIsNone(results[0].error)
        self.assertEqual(results[0].relation_id, all_results[0].relation_id)
        self.assertEqual(
            {result.relation_id for result in all_results},
            {first_relation.id, second_relation.id},
        )

    def test_relation_results_by_types_query_uses_type_created_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            create_conversation_message_relation(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                plan_rows = connection.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT
                        r.id,
                        r.relation_type,
                        r.source_event_id,
                        r.created_at,
                        r.weight,
                        r.schema_version
                    FROM relations AS r
                    WHERE r.relation_type IN (?)
                    ORDER BY r.created_at, r.id
                    LIMIT ?
                    """,
                    (CONVERSATION_MESSAGE_RELATION, 10),
                ).fetchall()

            plan_detail = " ".join(row["detail"] for row in plan_rows)

        self.assertIn("relations_type_created_idx", plan_detail)


class CapturingConnection:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self.sql: str | None = None
        self.parameters: tuple[object, ...] = ()

    def execute(
        self,
        sql: str,
        parameters: tuple[object, ...] = (),
    ) -> sqlite3.Cursor:
        self.sql = sql
        self.parameters = parameters
        return self._connection.execute(sql, parameters)

    def close(self) -> None:
        pass


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def brane_service(connection) -> BraneRegistryService:
    return BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )


def create_conversation_message_relation(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        service = brane_service(connection)
        conversation = service.create_brane(brane_type="core.conversation", actor_id="user")
        message, relation = append_message(service, conversation.id)
        return conversation, message, relation


def append_message(service: BraneRegistryService, conversation_id: str):
    message = service.create_brane(brane_type="core.message", actor_id="user")
    relation = service.create_relation(
        relation_type=CONVERSATION_MESSAGE_RELATION,
        participants=(
            RelationParticipant(
                role="conversation",
                target_type=RelationTargetType.BRANE,
                target_id=conversation_id,
                position=1,
            ),
            RelationParticipant(
                role="message",
                target_type=RelationTargetType.BRANE,
                target_id=message.id,
                position=2,
            ),
        ),
        actor_id="user",
    )
    return message, relation


if __name__ == "__main__":
    unittest.main()
