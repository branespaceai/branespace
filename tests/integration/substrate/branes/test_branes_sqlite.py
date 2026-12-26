from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.substrate.relations import RelationProjection
from branespace.kernel.services.branes.service import BraneRegistryService


@contextmanager
def _temporary_database():
    with tempfile.TemporaryDirectory() as tmpdir:
        home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(home)
        yield database_path(home)


def _derived_participants(source_id: str, derived_id: str):
    return (
        RelationParticipant(
            role="source", target_type=RelationTargetType.BRANE, target_id=source_id, position=1
        ),
        RelationParticipant(
            role="derived", target_type=RelationTargetType.BRANE, target_id=derived_id, position=2
        ),
    )


def _create_artifact_derivation(connection: sqlite3.Connection):
    service = BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )
    source = service.create_brane(brane_type="core.message", actor_id=None)
    derived = service.create_brane(brane_type="core.artifact", actor_id=None)
    relation = service.create_relation(
        relation_type="derived_from",
        participants=_derived_participants(source.id, derived.id),
        actor_id=None,
    )
    return source, derived, relation


def _append_relation_event(connection: sqlite3.Connection):
    return SQLiteEventStore(connection).append(
        event_type="kernel.relation.created",
        actor_id="system",
        source="kernel.relations",
        payload={},
    )


class BraneSQLiteIntegrationTests(unittest.TestCase):
    def test_created_rows_match_database_with_only_one_verification_read_per_relation_batch(self):
        with _temporary_database() as path, closing(connect_database(path)) as connection:
            events, branes, relations = (
                SQLiteEventStore(connection),
                SQLiteBraneStore(connection),
                SQLiteRelationStore(connection),
            )
            reads = []

            def trace(sql):
                if sql.lstrip().upper().startswith(("SELECT", "WITH")):
                    reads.append(sql)

            connection.set_trace_callback(trace)
            try:
                event = events.append(
                    event_type="fixture.created",
                    actor_id=None,
                    source="fixture",
                    payload={"ordinal": 7},
                )
                first = branes.create_brane(
                    brane_id="first", brane_type="fixture", source_event_id=event.id
                )
                second = branes.create_brane(
                    brane_id="second", brane_type="fixture", source_event_id=event.id
                )
                self.assertEqual(len(reads), 0, reads)
                reads.clear()
                relation = relations.create_relation(
                    relation_id="linked",
                    relation_type="fixture.linked",
                    source_event_id=event.id,
                    participants=(
                        RelationParticipant("first", RelationTargetType.BRANE, first.id, 1),
                        RelationParticipant("second", RelationTargetType.BRANE, second.id, 2),
                    ),
                )
                self.assertEqual(len(reads), 1, reads)
                reads.clear()
                draft = RelationDraft(
                    "fixture.batch",
                    (
                        RelationParticipant("first", RelationTargetType.BRANE, first.id, 1),
                        RelationParticipant("second", RelationTargetType.BRANE, second.id, 2),
                    ),
                )
                batch = relations.create_relations(
                    tuple(
                        RelationProjection(f"batch-{index}", event.id, draft)
                        for index in range(100)
                    )
                )
                self.assertEqual(len(reads), 1, reads)
            finally:
                connection.set_trace_callback(None)
            self.assertEqual([item.id for item in batch], [f"batch-{i}" for i in range(100)])
            with self.assertRaises(BraneValidationError):
                relations.create_relations(
                    tuple(
                        RelationProjection(f"over-limit-{index}", event.id, draft)
                        for index in range(101)
                    )
                )
            self.assertEqual(events.get_event(event.id), event)
            self.assertEqual(branes.get_brane(first.id), first)
            self.assertEqual(relations.get_relation(relation.id), relation)
            adjacency = relations.read_adjacency_window(
                anchor_target_type="brane",
                anchor_target_id=first.id,
                relation_type="fixture.linked",
                limit=10,
            )
            self.assertEqual(len(adjacency), 1)
            self.assertEqual(adjacency[0].source_event_sequence, event.sequence)
            self.assertEqual(adjacency[0].relation_created_at, relation.created_at)
            self.assertEqual([p.position for p in relation.participants], [1, 2])

    def test_create_brane_and_relation_round_trip(self) -> None:
        with _temporary_database() as path:
            with closing(connect_database(path)) as connection:
                branes = SQLiteBraneStore(connection)
                relations = SQLiteRelationStore(connection)
                service = BraneRegistryService(
                    branes=branes,
                    relations=relations,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )

                source = service.create_brane(brane_type="core.message", actor_id="user")
                derived = service.create_brane(brane_type="core.memory", actor_id="system")
                relation = service.create_relation(
                    relation_type="derived_from",
                    participants=_derived_participants(source.id, derived.id),
                    actor_id="system",
                    weight=0.5,
                    schema_version=2,
                )

                loaded_source = branes.get_brane(source.id)
                loaded_relation = relations.get_relation(relation.id)
                source_relations = relations.list_relations_for_brane(source.id)
                events = SQLiteEventStore(connection).list_events()

            self.assertEqual(loaded_source, source)
            self.assertEqual(loaded_relation, relation)
            self.assertEqual(source_relations, (relation,))
            self.assertEqual(
                [event.event_type for event in events],
                [
                    "kernel.brane.created",
                    "kernel.brane.created",
                    "kernel.relation.created",
                ],
            )

    def test_relation_participants_are_stored_in_normalized_rows(self) -> None:
        with _temporary_database() as path:
            with closing(connect_database(path)) as connection:
                first, second, relation = _create_artifact_derivation(connection)

                rows = connection.execute(
                    """
                    SELECT relation_id, position, role, target_type, target_id
                    FROM relation_participants
                    ORDER BY relation_id, position
                    """
                ).fetchall()

            self.assertEqual(
                [tuple(row) for row in rows],
                [
                    (relation.id, 1, "source", "brane", first.id),
                    (relation.id, 2, "derived", "brane", second.id),
                ],
            )

    def test_relation_store_finds_exact_participants_without_target_page_limit(
        self,
    ) -> None:
        with _temporary_database() as path:
            with closing(connect_database(path)) as connection:
                source_event = _append_relation_event(connection)
                relations = SQLiteRelationStore(connection)

                def delegation_participants(child_event_id: str):
                    return (
                        RelationParticipant(
                            role="parent",
                            target_type=RelationTargetType.EVENT,
                            target_id="parent-model-terminal-event",
                            position=1,
                        ),
                        RelationParticipant(
                            role="child",
                            target_type=RelationTargetType.EVENT,
                            target_id=child_event_id,
                            position=2,
                        ),
                    )

                for index in range(101):
                    relations.create_relation(
                        relation_id=f"irrelevant-relation-{index}",
                        relation_type="fixture.delegated",
                        participants=delegation_participants(f"irrelevant-child-{index}"),
                        source_event_id=source_event.id,
                    )
                expected = relations.create_relation(
                    relation_id="expected-relation",
                    relation_type="fixture.delegated",
                    participants=delegation_participants("expected-child"),
                    source_event_id=source_event.id,
                )

                found = relations.find_relation_by_type_and_participants(
                    relation_type="fixture.delegated",
                    participants=expected.participants,
                )
                missing = relations.find_relation_by_type_and_participants(
                    relation_type="fixture.delegated",
                    participants=delegation_participants("missing-child"),
                )

            self.assertEqual(found, expected)
            self.assertIsNone(missing)

    def test_failed_direct_relation_write_rolls_back_relation_row(self) -> None:
        with _temporary_database() as path:
            with closing(connect_database(path)) as connection:
                event = _append_relation_event(connection)
                relations = SQLiteRelationStore(connection)

                with self.assertRaises(BraneValidationError):
                    relations.create_relation(
                        relation_id="relation-1",
                        relation_type="derived_from",
                        participants=_derived_participants("missing-source", "missing-derived"),
                        source_event_id=event.id,
                    )

                relation_count = connection.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
                participant_count = connection.execute(
                    "SELECT COUNT(*) FROM relation_participants"
                ).fetchone()[0]

            self.assertEqual(relation_count, 0)
            self.assertEqual(participant_count, 0)

    def test_relation_store_rejects_non_participant_items_before_write(self) -> None:
        with _temporary_database() as path:
            with closing(connect_database(path)) as connection:
                event = _append_relation_event(connection)
                relations = SQLiteRelationStore(connection)

                with self.assertRaises(BraneValidationError):
                    relations.create_relation(
                        relation_id="relation-1",
                        relation_type="derived_from",
                        participants=("source", "derived"),  # type: ignore[arg-type]
                        source_event_id=event.id,
                    )

                relation_count = connection.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
                participant_count = connection.execute(
                    "SELECT COUNT(*) FROM relation_participants"
                ).fetchone()[0]

            self.assertEqual(relation_count, 0)
            self.assertEqual(participant_count, 0)

    def test_brane_targets_cannot_be_deleted_while_referenced_by_relation(self) -> None:
        with _temporary_database() as path, closing(connect_database(path)) as connection:
            source, _, _ = _create_artifact_derivation(connection)

            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM branes WHERE id = ?", (source.id,))

    def test_brane_ids_cannot_be_changed_while_referenced_by_relation(self) -> None:
        with _temporary_database() as path:
            with closing(connect_database(path)) as connection:
                source, _, _ = _create_artifact_derivation(connection)

                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        "UPDATE branes SET id = ? WHERE id = ?",
                        ("renamed-brane", source.id),
                    )

                participant_target_id = connection.execute(
                    """
                    SELECT target_id
                    FROM relation_participants
                    WHERE target_type = 'brane' AND target_id = ?
                    """,
                    (source.id,),
                ).fetchone()[0]

            self.assertEqual(participant_target_id, source.id)


if __name__ == "__main__":
    unittest.main()
