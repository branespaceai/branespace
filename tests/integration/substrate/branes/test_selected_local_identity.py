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
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.projections.queries import read_session_catalog
from branespace.app.services.governance.identity.local import (
    initialize_local_identity_in_session,
    read_local_identity,
)
from branespace.bootstrap.storage.files import read_bindings
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.kernel.domain.governance.identity import (
    LOCAL_IDENTITY_EVENT_TYPE,
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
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

    def test_selected_conversation_uses_its_own_local_principal_not_home(self):
        identity = self.initialize()
        # This explicit app composition seam exercises a different selected
        # native store. The dummy home cannot supply a competing local identity.
        nonexistent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected"
        with patch(
            "branespace.app.services.governance.identity.local.read_local_identity",
            side_effect=AssertionError("separate home lookup"),
        ):
            result = create_session(
                app_home=nonexistent_home,
                clock=_clock,
                authority_scope="selected-local-proof",
                idempotency_key="create",
                actor_id="local.node.operator",
                origin="local.http",
                storage_provider=self.storage,
            )
            catalog = read_session_catalog(
                app_home=nonexistent_home,
                include_archived=False,
                normalized_limit=10,
                storage_provider=self.storage,
            )
        self.assertEqual(
            tuple(row.session_id for row in catalog.sessions), (result.session.session_id,)
        )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            principal = require_personal_scope(session)
            self.assertEqual(principal.principal_id, identity.principal_id)
            self.assertIsNotNone(session.ownership.get_owned(result.session.session_id, principal))
        self.assertFalse(nonexistent_home.exists())

    def test_metadata_mutations_and_deletion_reuse_selected_identity(self):
        from branespace.app.services.agents.sessions.lifecycle.command_support import (
            AGENT_SESSION_ARCHIVE_COMMAND,
            AGENT_SESSION_RENAME_COMMAND,
            AGENT_SESSION_RESTORE_COMMAND,
        )
        from branespace.app.services.agents.sessions.lifecycle.session_mutations import (
            _mutate_session_metadata,
            delete_archived_session,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_ARCHIVED_EVENT_TYPE,
            AGENT_SESSION_RENAMED_EVENT_TYPE,
            AGENT_SESSION_RESTORED_EVENT_TYPE,
        )

        self.initialize()
        common = dict(
            app_home=Path("/unused"),
            clock=_clock,
            authority_scope="selected-local-proof",
            actor_id="local.node.operator",
            origin="local.http",
            storage_provider=self.storage,
        )
        created = create_session(**common, idempotency_key="create-metadata")
        conversation = created.session.session_id
        actions = (
            (
                AGENT_SESSION_RENAME_COMMAND,
                AGENT_SESSION_RENAMED_EVENT_TYPE,
                "Personal title",
                None,
            ),
            (AGENT_SESSION_ARCHIVE_COMMAND, AGENT_SESSION_ARCHIVED_EVENT_TYPE, None, True),
            (AGENT_SESSION_RESTORE_COMMAND, AGENT_SESSION_RESTORED_EVENT_TYPE, None, False),
            (AGENT_SESSION_ARCHIVE_COMMAND, AGENT_SESSION_ARCHIVED_EVENT_TYPE, None, True),
        )
        with patch(
            "branespace.app.services.governance.identity.local.read_local_identity",
            side_effect=AssertionError("separate home lookup"),
        ):
            for index, (command, event, title, archived) in enumerate(actions):
                changed = _mutate_session_metadata(
                    **common,
                    session_id=conversation,
                    title=title,
                    archived=archived,
                    command_name=command,
                    event_type=event,
                    idempotency_key="metadata-" + str(index),
                )
                self.assertEqual(changed.session.title, "Personal title")
                self.assertEqual(changed.session.archived, bool(archived))
            self.assertFalse(
                delete_archived_session(**common, session_id=conversation, idempotency_key="delete")
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.conversations.get_private_session(
                    conversation, require_personal_scope(session)
                )
            )

    def test_missing_binding_cannot_regenerate_canonical_identity(self):
        self.initialize()
        with self.storage.session() as session, session.transaction():
            session._connection.execute("DELETE FROM local_identity_bindings")
        with self.assertRaises(LocalIdentityUnavailable):
            self.read()
        with self.assertRaises(LocalIdentityUnavailable):
            self.initialize()

    def test_invalid_graph_provenance_cannot_supply_personal_scope(self):
        identity = self.initialize()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE branes SET source_event_id = "
                + self.placeholder
                + " WHERE id = "
                + self.placeholder,
                (identity.source_event_id, identity.principal_id),
            )
        with self.assertRaises(LocalIdentityUnavailable):
            self.read()
        with self.assertRaises(AgentSessionUnavailable):
            read_session_catalog(
                app_home=Path("/unused"),
                include_archived=False,
                normalized_limit=10,
                storage_provider=self.storage,
            )

    def test_foreign_identity_participant_is_refused_before_read_or_write(self):
        self.initialize()
        with self.storage.session() as one, self.storage.session(readonly=True) as other:
            one.local_identity = other.local_identity
            with self.assertRaises(TransactionScopeError), one.read_snapshot():
                self.fail("foreign participant was read")
            with self.assertRaises(TransactionScopeError), one.transaction():
                self.fail("foreign participant was written")


class SQLiteSelectedIdentityTests(_SelectedIdentityCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.selected = select_core_storage(self.home)
        self.addCleanup(self.selected.close)
        self.storage = self.selected.conversation_storage()

    def test_pinned_provider_refuses_another_initialized_store(self):
        other = self.home.parent / "other"
        initialize_selected_core(other)
        with select_core_storage(other) as selected:
            wrong = replace(self.storage, path=selected.conversation_storage().path)
        with self.assertRaises(ConversationStorageError), wrong.session(readonly=True):
            self.fail("foreign store was opened")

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

    def test_unrelated_space_edges_cannot_mask_ambiguous_private_ownership(self):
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

        def add_relations(kinds):
            with self.storage.session() as session, session.transaction() as scope:
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                for kind in kinds:
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=kind,
                        participants=(
                            RelationParticipant(
                                "owner", RelationTargetType.BRANE, identity.principal_id, 1
                            ),
                            RelationParticipant(
                                "space", RelationTargetType.BRANE, identity.private_space_id, 2
                            ),
                        ),
                        actor_id=None,
                    )

        add_relations(("fixture.other_space_edge",) * 3)
        self.assertEqual(self.read(), identity)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            session.ownership.require_private_scope(principal)
        add_relations((PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,))
        with self.assertRaises(LocalIdentityUnavailable):
            self.read()
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(ResourceAuthorityError),
        ):
            session.ownership.require_private_scope(principal)

    def test_bounded_identity_acquisition_refuses_independent_corrupt_facts(self):
        from branespace.data_layer.sqlite.substrate.identity import current

        identity = self.initialize()
        scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        mutations = (
            ("missing binding", "DELETE FROM local_identity_bindings", ()),
            (
                "missing event",
                "DELETE FROM events WHERE event_type=?",
                (LOCAL_IDENTITY_EVENT_TYPE,),
            ),
            (
                "duplicate binding",
                "INSERT INTO local_identity_bindings SELECT * FROM local_identity_bindings",
                (),
            ),
            (
                "duplicate event",
                "INSERT INTO events SELECT * FROM events WHERE event_type=?",
                (LOCAL_IDENTITY_EVENT_TYPE,),
            ),
            (
                "wrong source",
                "UPDATE events SET source='wrong' WHERE event_type=?",
                (LOCAL_IDENTITY_EVENT_TYPE,),
            ),
            (
                "wrong actor",
                "UPDATE events SET actor_id='wrong' WHERE event_type=?",
                (LOCAL_IDENTITY_EVENT_TYPE,),
            ),
            (
                "malformed owner",
                "UPDATE local_identity_bindings SET ownership_relation_id='malformed'",
                (),
            ),
            (
                "different owner",
                "UPDATE local_identity_bindings SET ownership_relation_id=?",
                (identity.principal_id,),
            ),
            (
                "duplicate owner",
                "INSERT INTO relations SELECT * FROM relations WHERE id=?",
                (identity.ownership_relation_id,),
            ),
            (
                "extra participant",
                "INSERT INTO relation_participants SELECT * FROM relation_participants "
                "WHERE relation_id=? AND position=1",
                (identity.ownership_relation_id,),
            ),
            (
                "wrong position",
                "UPDATE relation_participants SET position=3 WHERE relation_id=? AND position=2",
                (identity.ownership_relation_id,),
            ),
            (
                "wrong target",
                "UPDATE relation_participants SET target_id=? WHERE relation_id=? AND position=1",
                (identity.private_space_id, identity.ownership_relation_id),
            ),
            (
                "wrong weight type",
                "UPDATE relations SET weight='1' WHERE id=?",
                (identity.ownership_relation_id,),
            ),
            (
                "ownership before branes",
                "UPDATE events SET sequence=0 WHERE id=(SELECT source_event_id FROM relations WHERE id=?)",
                (identity.ownership_relation_id,),
            ),
            (
                "binding before ownership",
                "UPDATE events SET sequence=0 WHERE id=?",
                (identity.source_event_id,),
            ),
        )
        for name, sql, parameters in mutations:
            with self.subTest(name=name):
                database = self._detached_identity_facts()
                self.assertEqual(current.read_local_identity(database), identity)
                database.execute(sql, parameters)
                reads = []
                database.set_trace_callback(reads.append)
                with self.assertRaises(LocalIdentityUnavailable):
                    current.read_local_identity(database)
                self.assertEqual(len(reads), 1)
                reads.clear()
                if name in {
                    "duplicate owner",
                    "extra participant",
                    "wrong position",
                    "wrong target",
                    "wrong weight type",
                    "ownership before branes",
                }:
                    with self.assertRaises(ResourceAuthorityError):
                        current.require_private_scope(database, scope)
                else:
                    current.require_private_scope(database, scope)
                self.assertEqual(len(reads), 1)
                database.set_trace_callback(None)
        database = self._detached_identity_facts()
        database.execute("DELETE FROM local_identity_bindings")
        database.execute("DELETE FROM events WHERE event_type=?", (LOCAL_IDENTITY_EVENT_TYPE,))
        self.assertIsNone(current.read_local_identity(database))
        reads = []
        database.set_trace_callback(reads.append)
        current.require_private_scope(database, scope)
        self.assertEqual(len(reads), 1)
        with self.assertRaises(ResourceAuthorityError):
            current.require_private_scope(database, PrincipalScope(str(uuid4()), str(uuid4())))

    def test_closed_identity_query_matches_the_canonical_graph(self):
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.sqlite.substrate.identity import current

        identity = self.initialize()
        database = self._detached_identity_facts()
        sql, parameters = statement(
            (current.current_identity_query_parts(),), dialect="sqlite", maximum_rows=15
        )
        records = database.execute(sql, parameters).fetchall()
        self.assertEqual(current.decode_current_identity_records(records), identity)
        for backend in ("oracle", "sqlserver"):
            module = import_module(f"branespace.data_layer.{backend}.governance.identity.current")
            self.assertEqual(module.decode_current_identity_records(records), identity)
        self.assertEqual(len({row["record_position"] for row in records}), len(records))
        database.execute(
            "INSERT INTO local_identity_bindings SELECT * FROM local_identity_bindings"
        )
        with self.assertRaises(LocalIdentityUnavailable):
            current.decode_current_identity_records(database.execute(sql, parameters).fetchall())

    def test_closed_identity_rows_reject_missing_duplicate_and_foreign_evidence(self):
        from branespace.data_layer.common.transactions.query_parts import statement
        from branespace.data_layer.sqlite.substrate.identity import current

        self.initialize()
        database = self._detached_identity_facts()
        sql, parameters = statement(
            (current.current_identity_query_parts(),), dialect="sqlite", maximum_rows=15
        )
        records = [dict(row) for row in database.execute(sql, parameters).fetchall()]
        for changed in (
            records[1:],
            records + [records[0]],
            [records[0] | {"record_role": "foreign_binding"}, *records[1:]],
            [records[0] | {"record_position": True}, *records[1:]],
            [records[0] | {"identity_b_ownership_relation_id": "invalid"}, *records[1:]],
        ):
            with (
                self.subTest(change=changed[0]["record_role"]),
                self.assertRaises(LocalIdentityUnavailable),
            ):
                current.decode_current_identity_records(changed)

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


class StagedIdentityBootstrapTests(unittest.TestCase):
    def test_initialization_failure_before_binding_publication_rolls_back_and_resumes(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "personal"

        def fail_after_identity(session, *, scope):
            initialize_local_identity_in_session(session, scope=scope)
            raise LocalIdentityUnavailable("disposable prepublication failure")

        with (
            patch(
                "branespace.app.services.governance.identity.local.initialize_local_identity_in_session",
                side_effect=fail_after_identity,
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            initialize_selected_core(home)
        staged, current = read_bindings(home)
        self.assertIsNotNone(staged)
        self.assertIsNone(current)
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(home)
        with (
            SQLiteConversationStorageProvider(home / staged.destination).session(
                readonly=True
            ) as session,
            session.read_snapshot(),
        ):
            self.assertIsNone(session.local_identity.read())
        initialize_selected_core(home)
        first = read_local_identity(home)
        self.assertIsNotNone(first)
        initialize_selected_core(home)
        self.assertEqual(read_local_identity(home), first)
