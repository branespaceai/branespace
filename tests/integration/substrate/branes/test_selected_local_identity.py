"""Real selected-session identity without an ID service or a second home lookup."""

import sqlite3
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import (
    select_core_storage,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.governance.identity.local import (
    initialize_local_identity_in_session,
)
from branespace.kernel.domain.governance.identity import (
    LOCAL_IDENTITY_EVENT_TYPE,
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.substrate.restore.native import fixture
from tests.support.substrate.home import initialized_home


def _clock():
    return datetime(2026, 10, 6, 12, tzinfo=UTC)


class _SelectedIdentityCases:
    def initialize(self):
        with self.storage.session() as session, session.transaction() as scope:
            return initialize_local_identity_in_session(session, scope=scope)

    def read(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.local_identity.read()

    def test_restart_reuses_exact_graph_without_managed_membership(self):
        identity = self.initialize()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            facts = session.events.list_events()
            self.assertEqual(require_personal_scope(session).principal_id, identity.principal_id)
            self.assertEqual(
                session._connection.execute(
                    "SELECT count(*) AS n FROM managed_memberships"
                ).fetchone()["n"],
                0,
            )
        self.assertEqual(self.initialize(), identity)
        self.assertEqual(self.read(), identity)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), facts)


class SQLiteSelectedIdentityTests(_SelectedIdentityCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.selected = select_core_storage(self.home)
        self.addCleanup(self.selected.close)
        self.storage = self.selected.conversation_storage()

    def _detached_identity_facts(self):
        """Copy canonical fixture facts without constraints, to inject invalid projections."""
        database = sqlite3.connect(":memory:")
        self.addCleanup(database.close)
        database.row_factory = sqlite3.Row
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for table in (
                "local_identity_bindings",
                "events",
                "branes",
                "relations",
                "relation_participants",
            ):
                cursor = session._connection.execute("SELECT * FROM " + table)
                columns = [column[0] for column in cursor.description]
                database.execute("CREATE TABLE " + table + " (" + ",".join(columns) + ")")
                database.executemany(
                    "INSERT INTO " + table + " VALUES (" + ",".join("?" for _ in columns) + ")",
                    [tuple(row) for row in cursor.fetchall()],
                )
        database.execute(
            "CREATE INDEX identity_space_participant_idx ON relation_participants(target_id) "
            "WHERE target_type='brane' AND role='space' AND position=2"
        )
        return database

    def test_all_adapter_decoders_preserve_canonical_and_type_checks(self):
        from branespace.data_layer.sqlite.substrate.identity import current

        identity = self.initialize()
        scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        database = self._detached_identity_facts()
        facts = {
            role: [dict(row) for row in records]
            for role, records in current._groups(database).items()
        }
        modules = [current]
        for backend in ("postgresql", "mysql", "oracle", "sqlserver"):
            try:
                modules.append(
                    import_module(f"branespace.data_layer.{backend}.governance.identity.current")
                )
            except ModuleNotFoundError as error:
                if error.name not in ("psycopg", "pymysql", "oracledb", "pyodbc"):
                    raise
        for module in modules:
            with (
                self.subTest(adapter=module.__name__),
                patch.object(module, "_groups", return_value=facts),
            ):
                self.assertEqual(module.read_local_identity(None), identity)
                module.require_private_scope(None, scope)
            for role, field, value in (
                ("owner", "r_weight", True),
                ("owner", "r_weight", "1"),
                ("owner", "r_schema_version", True),
                ("owner", "r_schema_version", "1"),
                ("participant", "p_position", True),
                ("participant", "p_position", "1"),
                ("binding", "b_ownership_relation_id", "invalid"),
                ("local_event", "e_sequence", True),
            ):
                corrupted = deepcopy(facts)
                corrupted[role][0][field] = value
                with (
                    self.subTest(adapter=module.__name__, role=role, field=field, value=value),
                    patch.object(module, "_groups", return_value=corrupted),
                    self.assertRaises(LocalIdentityUnavailable),
                ):
                    module.read_local_identity(None)


class PostgreSQLSelectedIdentityTests(_SelectedIdentityCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.storage = self.provider(operator=True)

    def _grow_identity_graph(self, identity, start, stop):
        from branespace.kernel.domain.governance.identity import (
            PRINCIPAL_BRANE_TYPE,
            PRIVATE_SPACE_BRANE_TYPE,
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            RESOURCE_OWNERSHIP_RELATION_TYPE,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )

            def brane(kind):
                return registry.create_brane_in_current_transaction(
                    scope=scope, brane_type=kind, actor_id="local.node.operator"
                )

            def link(kind, coordinates):
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=kind,
                    actor_id="local.node.operator",
                    participants=tuple(
                        RelationParticipant(role, RelationTargetType.BRANE, target, position)
                        for position, (role, target) in enumerate(coordinates, 1)
                    ),
                )

            for _ in range(start, stop):
                resource = brane("fixture.identity.resource")
                link(
                    RESOURCE_OWNERSHIP_RELATION_TYPE,
                    (
                        ("resource", resource.id),
                        ("owner", identity.principal_id),
                        ("space", identity.private_space_id),
                    ),
                )
                other = brane(PRINCIPAL_BRANE_TYPE)
                space = brane(PRIVATE_SPACE_BRANE_TYPE)
                link(
                    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                    (("owner", other.id), ("space", space.id)),
                )

    def test_identity_whole_query_seeks_exact_keys_with_canonical_graph_growth(self):
        from branespace.data_layer.postgresql.governance.identity import current
        from branespace.kernel.domain.governance.identity import (
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
        )

        identity = self.initialize()
        scope = PrincipalScope(identity.principal_id, identity.private_space_id)

        def descendants(plan):
            yield plan
            for child in plan.get("Plans", ()):
                yield from descendants(child)

        previous = 0
        for count in (1, 10, 100, 1000):
            self._grow_identity_graph(identity, previous, count)
            previous = count
            with (
                self.subTest(resources=count, other_spaces=count),
                self.storage.session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertEqual(session.local_identity.read(), identity)
                session.ownership.require_private_scope(scope)
                for statement, parameters in (
                    (
                        current._LOCAL,
                        dict(
                            owner_kind=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                            identity_kind=LOCAL_IDENTITY_EVENT_TYPE,
                        ),
                    ),
                    (
                        current._SCOPE,
                        dict(
                            owner_kind=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                            principal_id=identity.principal_id,
                            private_space_id=identity.private_space_id,
                        ),
                    ),
                ):
                    plan = session._connection.execute(
                        "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement, parameters
                    ).fetchone()["QUERY PLAN"][0]["Plan"]
                    nodes = tuple(descendants(plan))
                    visited = sum(
                        (
                            node.get("Actual Rows", 0)
                            + node.get("Rows Removed by Filter", 0)
                            + node.get("Rows Removed by Index Recheck", 0)
                        )
                        * node.get("Actual Loops", 1)
                        for node in nodes
                    )
                    self.assertLessEqual(plan["Actual Rows"], 15, plan)
                    self.assertLess(visited, 256, plan)
                    if count == 1000:
                        physical = [
                            node
                            for node in nodes
                            if node.get("Relation Name")
                            in {"events", "branes", "relations", "relation_participants"}
                        ]
                        self.assertTrue(physical)
                        self.assertFalse(
                            any(node["Node Type"] == "Seq Scan" for node in physical), plan
                        )
                        selected = [
                            node
                            for node in nodes
                            if node.get("Index Name") == "identity_space_participant_idx"
                        ]
                        self.assertTrue(selected, plan)
                        # A whole expression-index scan is still linear in other
                        # private spaces. The comparison must seek the exact ID
                        # with the physical index's collation.
                        self.assertTrue(
                            all(
                                "CASE" in node.get("Index Cond", "")
                                and "target_id" in node.get("Index Cond", "")
                                for node in selected
                            ),
                            plan,
                        )

    def test_wrong_kind_candidates_cannot_mask_ambiguous_private_ownership(self):
        from branespace.kernel.domain.governance.identity import (
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        identity = self.initialize()
        principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            participants = (
                RelationParticipant("owner", RelationTargetType.BRANE, identity.principal_id, 1),
                RelationParticipant(
                    "space", RelationTargetType.BRANE, identity.private_space_id, 2
                ),
            )
            for kind in (
                "fixture.identity.other-one",
                "fixture.identity.other-two",
                "fixture.identity.other-three",
            ):
                registry.create_relation_in_current_transaction(
                    scope=scope, relation_type=kind, participants=participants, actor_id=None
                )
            self.assertEqual(session.local_identity.read(), identity)
            session.ownership.require_private_scope(principal)
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=participants,
                actor_id=None,
            )
            with self.assertRaises(LocalIdentityUnavailable):
                session.local_identity.read()
            with self.assertRaises(ResourceAuthorityError):
                session.ownership.require_private_scope(principal)

    def test_managed_namespace_does_not_infer_a_personal_principal(self):
        self.assertIsNone(self.read())
        with self.assertRaises(AgentSessionUnavailable):
            create_session(
                app_home=Path("/unused"),
                clock=_clock,
                authority_scope="selected-local-proof",
                idempotency_key="create",
                actor_id="local.node.operator",
                origin="local.http",
                storage_provider=self.storage,
            )
        self.assertIsNone(self.read())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.conversations.list_sessions(limit=10), ())

    def test_pinned_provider_refuses_foreign_store_identity(self):
        wrong = replace(self.storage, expected_store_id=str(uuid4()))
        with self.assertRaises(ConversationStorageError), wrong.session(readonly=True):
            self.fail("foreign store identity was opened")

    def test_populated_identity_survives_native_backup_replacement(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        identity = self.initialize()
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "identity.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            archive = export_core(snapshot, tools, self.operator, path)
            self.assertIn(("local_identity_bindings", 1), archive.fingerprint.table_counts)
        transition = replace(
            self.transition(history, departed),
            backup_digest=archive.archive_digest,
            fingerprint_digest=archive.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, archive.archive_digest, archive.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), archive.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.local_identity.read(), identity)
            self.assertEqual(session.history.current(), current)
