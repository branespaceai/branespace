"""Exact space lookup indexes exclude unrelated resource-participant growth."""

import importlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.data_layer.sqlite.database.manager import load_migrations
from branespace.kernel.domain.governance.identity import (
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.branes.service import BraneRegistryService

_INDEX = "identity_space_participant_idx"
_PREDICATE = "target_type='brane' AND role='space' AND position=2"


class IdentityHelperGrowthTests(unittest.TestCase):
    """Measure complete helpers, including joins after the ownership candidate lookup.

    Unrelated resource/other-space growth must not enlarge these reads. Other
    relation types with the same space role and position still require filtering;
    this is not a constant-work claim for that separate O(log N + k) candidate set.
    """

    def _grow(self, session, registry, local, count):
        def participant(role, identity, position):
            return RelationParticipant(role, RelationTargetType.BRANE, identity, position)

        with session.transactions.transaction() as transaction:
            for _ in range(count):
                resource = registry.create_brane_in_current_transaction(
                    scope=transaction, brane_type="fixture.resource", actor_id=None
                )
                registry.create_relation_in_current_transaction(
                    scope=transaction,
                    relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                    participants=(
                        participant("resource", resource.id, 1),
                        participant("owner", local.principal_id, 2),
                        participant("space", local.private_space_id, 3),
                    ),
                    actor_id=None,
                )
                principal = registry.create_brane_in_current_transaction(
                    scope=transaction, brane_type=PRINCIPAL_BRANE_TYPE, actor_id=None
                )
                space = registry.create_brane_in_current_transaction(
                    scope=transaction, brane_type=PRIVATE_SPACE_BRANE_TYPE, actor_id=None
                )
                registry.create_relation_in_current_transaction(
                    scope=transaction,
                    relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                    participants=(
                        participant("owner", principal.id, 1),
                        participant("space", space.id, 2),
                    ),
                    actor_id=None,
                )

    def _measure(self, connection, action, expected):
        statements = []
        steps = 0

        def progress():
            nonlocal steps
            steps += 1
            return 0

        connection.set_progress_handler(progress, 1)
        connection.set_trace_callback(statements.append)
        try:
            self.assertEqual(action(), expected)
        finally:
            connection.set_progress_handler(None, 0)
            connection.set_trace_callback(None)
        reads = [
            statement
            for statement in statements
            if statement.lstrip().upper().startswith(("SELECT", "WITH"))
        ]
        self.assertEqual(len(reads), 1, statements)
        plan = "\n".join(
            row["detail"] for row in connection.execute("EXPLAIN QUERY PLAN " + reads[0])
        )
        self.assertIn("SEARCH s USING INDEX " + _INDEX + " (target_id=?)", plan)
        self.assertIn("SEARCH r USING INDEX sqlite_autoindex_relations_1 (id=?)", plan)
        self.assertIn(
            "SEARCH p USING INDEX sqlite_autoindex_relation_participants_1 (relation_id=?)",
            plan,
        )
        return steps, len(connection.execute(reads[0]).fetchall())

    def test_complete_public_reads_stay_bounded_through_one_thousand_unrelated_scopes(self):
        work = {"local": [], "scope": []}
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            initialize_selected_core(home)
            provider = select_core_storage(home).conversation_storage()
            with provider.session() as session:
                local = session.local_identity.read()
                self.assertIsNotNone(local)
                scope = PrincipalScope(local.principal_id, local.private_space_id)
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                previous = 0
                for count in (1, 10, 100, 1000):
                    self._grow(session, registry, local, count - previous)
                    previous = count
                    # The profiling callbacks retire a lease from further writes.
                    with provider.session(readonly=True) as reader:
                        for name, action, expected in (
                            ("local", reader.local_identity.read, local),
                            ("scope", lambda: reader.ownership.require_private_scope(scope), None),
                        ):
                            with self.subTest(helper=name, resources_and_other_spaces=count):
                                steps, returned_rows = self._measure(
                                    reader._connection, action, expected
                                )
                                # Both public helpers validate the local identity graph here.
                                self.assertEqual(returned_rows, 10)
                                work[name].append(steps)
        self.assertEqual(work["scope"], work["local"])
        for name in ("local", "scope"):
            with self.subTest(helper=name, vm_steps=work[name]):
                self.assertEqual(len(work[name]), 4)
                self.assertLessEqual(max(work[name]), 2000)
                self.assertLessEqual(max(work[name]) - min(work[name]), 64)


class IdentityScopeIndexTests(unittest.TestCase):
    def connection(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE relation_participants (relation_id TEXT NOT NULL,position INTEGER,"
            "role TEXT,target_type TEXT,target_id TEXT,PRIMARY KEY(relation_id,position))"
        )
        connection.execute(
            "CREATE INDEX relation_participants_target_idx "
            "ON relation_participants(target_type,target_id)"
        )
        migration = next(item for item in load_migrations() if item.name == "identity_space_index")
        connection.executescript(migration.sql)
        return connection

    def test_exact_lookup_work_stays_bounded_with_resource_and_other_space_growth(self):
        work = []
        for count in (1, 10, 100, 1000):
            with self.subTest(participants=count), closing(self.connection()) as connection:
                connection.execute(
                    "INSERT INTO relation_participants VALUES('owner',2,'space','brane','Space')"
                )
                connection.executemany(
                    "INSERT INTO relation_participants VALUES(?,?,?,?,?)",
                    (
                        row
                        for number in range(count)
                        for row in (
                            (f"resource-{number}", 3, "space", "brane", "Space"),
                            (f"other-owner-{number}", 2, "space", "brane", f"other-{number}"),
                        )
                    ),
                )
                statement = (
                    "SELECT relation_id FROM relation_participants INDEXED BY "
                    + _INDEX
                    + " WHERE "
                    + _PREDICATE
                    + " AND target_id=?"
                )
                plan = " ".join(
                    row[3]
                    for row in connection.execute("EXPLAIN QUERY PLAN " + statement, ("Space",))
                )
                self.assertIn("SEARCH relation_participants USING INDEX " + _INDEX, plan)
                self.assertNotIn("SCAN", plan)
                steps = 0

                def progress():
                    nonlocal steps
                    steps += 1
                    return 0

                connection.set_progress_handler(progress, 1)
                try:
                    self.assertEqual(
                        connection.execute(statement, ("Space",)).fetchall(), [("owner",)]
                    )
                finally:
                    connection.set_progress_handler(None, 0)
                work.append(steps)
        self.assertLessEqual(max(work), 30, work)
        self.assertLessEqual(max(work) - min(work), 2, work)

    def test_index_preserves_case_and_exposes_duplicate_ownership_candidates(self):
        with closing(self.connection()) as connection:
            connection.executemany(
                "INSERT INTO relation_participants VALUES(?,?,?,?,?)",
                (
                    ("first", 2, "space", "brane", "Space"),
                    ("duplicate", 2, "space", "brane", "Space"),
                    ("case-different", 2, "space", "brane", "space"),
                    ("wrong-position", 3, "space", "brane", "Space"),
                    ("wrong-role", 2, "owner", "brane", "Space"),
                    ("wrong-type", 2, "space", "event", "Space"),
                ),
            )
            rows = connection.execute(
                "SELECT relation_id FROM relation_participants INDEXED BY "
                + _INDEX
                + " WHERE "
                + _PREDICATE
                + " AND target_id=?",
                ("Space",),
            ).fetchall()
            self.assertEqual(set(rows), {("first",), ("duplicate",)})

    def test_every_adapter_admits_one_forward_index_and_keeps_prior_migrations(self):
        for dialect, version in (
            ("sqlite", "0024"),
            ("postgresql", "0019"),
            ("oracle", "0022"),
            ("mysql", "0023"),
            ("sqlserver", "0026"),
        ):
            with self.subTest(dialect=dialect):
                module = importlib.import_module(
                    "branespace.data_layer."
                    + dialect
                    + (".database.manager" if dialect == "sqlite" else ".database.migrations")
                )
                migrations = module.load_migrations()
                selected = tuple(
                    item for item in migrations if item.name.endswith("identity_space_index")
                )
                self.assertEqual(len(selected), 1)
                self.assertEqual(selected[0].version.split(".", 1)[0], version)
                prior = migrations[: migrations.index(selected[0])]
                self.assertTrue(any(item.name.endswith("schema_current") for item in prior))
                source = selected[0].sql if dialect == "sqlite" else selected[0].source
                self.assertEqual(source.count("CREATE INDEX " + _INDEX), 1)
                if dialect == "sqlserver":
                    self.assertIn("INCLUDE (relation_id)", source)
                    self.assertIn("ON relation_participants(target_id)", source)
                elif dialect in {"oracle", "mysql", "postgresql"}:
                    self.assertIn("CASE WHEN " + _PREDICATE + " THEN target_id END", source)
                    self.assertNotIn("CAST(", source)
                else:
                    self.assertIn("WHERE " + _PREDICATE, source)
