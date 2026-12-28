"""Fresh MySQL startup, browser authority and statistics through storage ports."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from tests.integration.substrate.restore.contracts.local_authority import LocalAuthorityContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED, initialize_fixture


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLFreshStartupTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)
        self.operator, self.runtime, self.identity = (
            self.native.owner,
            self.native.runtime,
            self.native.identity,
        )

    def test_personal_initialization_is_immediately_readable_and_idempotent(self):
        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )
        from branespace.data_layer.mysql.runtime.personal import MySQLPersonalCoreStorageBootstrap

        revision = CoreStorageRevision(self.identity, 1, "2" * 64, "1" * 64)
        bootstrap = MySQLPersonalCoreStorageBootstrap(self.operator, self.runtime)
        self.assertGreater(bootstrap.initialize(self.identity), 0)
        provider = MySQLConversationProofProvider(
            self.runtime, self.identity.store_id, expected_revision=revision
        )
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        bootstrap.require_ready(self.identity)
        bootstrap.require_revision(revision)
        self.assertEqual(bootstrap.initialize(self.identity), 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.history.current().identity, self.identity)

    def test_turn_repair_preserves_the_prior_catalog_and_runtime_call(self):
        from branespace.data_layer.mysql.database import catalog, migrations, schema
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import row
        from branespace.data_layer.mysql.runtime.personal import MySQLPersonalCoreStorageBootstrap

        plan = migrations.forward_recovery_catalog(
            "1eb0bfaaa1faf7b756ede0c67de3ccba5766433d3544c2297f16bdfc0e719fa5"
        )
        bootstrap = MySQLPersonalCoreStorageBootstrap(self.operator, self.runtime)
        with (
            patch.object(migrations, "load_migrations", return_value=plan.source),
            patch.object(schema, "load_migrations", return_value=plan.source),
        ):
            bootstrap.initialize(self.identity)
        with open_connection(self.operator) as connection:
            catalog.require_catalog(
                connection,
                runtime=self.runtime,
                migrations=plan.source,
                expected_profile=plan.declaration.catalog_profile,
            )
        before = CoreStorageRevision(self.identity, 1, "2" * 64, self.identity.bootstrap_digest)
        after = CoreStorageRevision(self.identity, 2, "3" * 64, "4" * 64)
        scope = bootstrap.inspect_maintenance(before, after)
        scope.require_compatible_forward()
        self.assertEqual(scope.pending, plan.declaration.transformations)
        self.assertEqual(bootstrap.maintain(before, after, scope.migration_digest), 4)
        bootstrap.require_revision(after)
        with open_connection(self.operator) as connection:
            catalog.require_catalog(connection, runtime=self.runtime)
        # DROP removes routine-specific grants. Exercise both replacements as the runtime.
        event_id = str(uuid4())
        with open_connection(self.runtime) as connection:
            connection.begin()
            try:
                result = row(
                    connection,
                    "CALL core_transition_personal_turn(%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        event_id,
                        "test.stale",
                        "test",
                        "test",
                        json.dumps({"turn_id": str(uuid4()), "previous_revision": 1}),
                        str(uuid4()),
                        "running",
                        json.dumps({"state": "completed"}),
                    ),
                )
                self.assertEqual(result, {"affected": 0})
            finally:
                connection.rollback()
            self.assertIsNone(row(connection, "SELECT id FROM events WHERE id=%s", (event_id,)))

        self._assert_reserved_queue_submission(after)

    def _assert_reserved_queue_submission(self, revision):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from branespace.app.server.application.local_storage import compose_agent_session_service
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.personal.acceptance import (
            TurnSubmissionReceipt,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )
        from tests.integration.agents.pending_inputs.test_queue import PendingInputTests
        from tests.support.agents.runs.session_service import (
            AUTHORITY_SCOPE,
            CORE_PLUGIN_SOURCE_ROOT,
        )
        from tests.support.substrate.structured_content import create_managed_command

        provider = MySQLConversationProofProvider(
            self.runtime, self.identity.store_id, expected_revision=revision
        )
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            profile = create_managed_command(session, scope)
            history = session.history.current()
        home = ensure_home(Path(self.enterContext(TemporaryDirectory())) / "home")
        queue = PendingInputTests()
        queue.profile, queue.revision = profile.preset_id, profile.preset_revision
        queue.sessions = compose_agent_session_service(
            home,
            (CORE_PLUGIN_SOURCE_ROOT,),
            provider,
            full_personal=False,
            native_statistics=None,
            expected_history=history,
        )
        self.addCleanup(queue.sessions.close)
        queue.session_id = queue.sessions.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-session",
        ).session.session_id
        queue.inputs = PendingInputs(home, execution=queue.sessions._execution)
        item = queue.enqueue()
        claimed = queue.inputs.claim(queue.session_id)
        # Only the compound publication returns a receipt during acceptance.
        with patch.object(
            TurnSubmissionReceipt,
            "acknowledge",
            autospec=True,
            side_effect=TurnSubmissionReceipt.acknowledge,
        ) as acknowledge:
            result = queue._submit_claim(claimed, input_id=item.input_id)
        acknowledge.assert_called_once()
        self.assertEqual(acknowledge.call_args.args[2].invocation_id, result.turn.turn_id)
        (linked,) = queue.inputs.snapshot(queue.session_id)["items"]
        self.assertEqual((linked["state"], linked["turn_id"]), ("running", result.turn.turn_id))

    def test_interrupted_ddl_requires_explicit_exact_repair_before_resume(self):
        from branespace.data_layer.mysql.database import migrations
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.schema import _initialization_lock
        from branespace.data_layer.mysql.database.statements import rows
        from branespace.data_layer.mysql.runtime.personal import MySQLPersonalCoreStorageBootstrap

        bootstrap = MySQLPersonalCoreStorageBootstrap(self.operator, self.runtime)
        first = migrations.load_migrations()[0]
        execute = migrations.execute
        qualified = first.source

        def lost_acknowledgement(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if statement == qualified:
                raise OSError("synthetic DDL acknowledgement loss")
            return result

        with (
            patch.object(migrations, "execute", side_effect=lost_acknowledgement),
            self.assertRaises(OSError),
        ):
            bootstrap.initialize(self.identity)
        with self.assertRaises(CoreStorageUnavailable):
            bootstrap.initialize(self.identity)
        with open_connection(self.operator, namespace_required=False) as connection:
            self.assertEqual(
                rows(connection, "SELECT outcome FROM core_schema_migrations"),
                ({"outcome": "started"},),
            )
            with _initialization_lock(connection, self.operator.database) as lease:

                def verified():
                    return rows(
                        connection,
                        "SELECT COLUMN_NAME AS name,COLUMN_TYPE AS kind,IS_NULLABLE AS nullable "
                        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
                        "AND TABLE_NAME='core_write_serialization' ORDER BY ORDINAL_POSITION",
                    ) == (
                        {"name": "singleton", "kind": "tinyint", "nullable": "NO"},
                        {"name": "event_head", "kind": "bigint", "nullable": "NO"},
                    )

                migrations.confirm_migration_repair(
                    connection,
                    first.version,
                    first.checksum,
                    verified,
                    require_custody=lease.require_held,
                )
        self.assertGreater(bootstrap.initialize(self.identity), 0)
        bootstrap.require_ready(self.identity)


class MySQLLocalAuthorityTests(LocalAuthorityContract, MySQLRestoreFixture):
    def store(self):
        from branespace.data_layer.mysql.governance.identity.browser_bindings import (
            MySQLLocalShellBrowserBindingStore,
        )

        return MySQLLocalShellBrowserBindingStore(
            self.runtime, self.identity.store_id, expected_revision=self.revision
        )

    def test_identity_lookups_keep_indexed_access_as_the_canonical_graph_grows(self):
        from branespace.data_layer.mysql.governance.identity import current
        from branespace.kernel.domain.governance.identity import (
            PRINCIPAL_BRANE_TYPE,
            PRIVATE_SPACE_BRANE_TYPE,
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            RESOURCE_OWNERSHIP_RELATION_TYPE,
            PrincipalScope,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        def participant(role, target, position):
            return RelationParticipant(role, RelationTargetType.BRANE, target, position)

        def plan_tables(value):
            if isinstance(value, dict):
                if "table_name" in value:
                    yield value
                for child in value.values():
                    yield from plan_tables(child)
            elif isinstance(value, list):
                for child in value:
                    yield from plan_tables(child)

        def handler_reads(connection):
            with connection.cursor() as cursor:
                cursor.execute("SHOW SESSION STATUS WHERE Variable_name LIKE 'Handler_read_%'")
                return {name: int(value) for name, value in cursor.fetchall()}

        with self.provider().session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
        principal_scope = PrincipalScope(identity.principal_id, identity.private_space_id)
        measurements = []
        real_rows = current.rows
        size = 0
        for count in (1, 100):
            with self.provider().session() as session, session.transaction() as scope:
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                # Use distinct canonical branes/events, not repeated participants
                # over a tiny brane table that can conceal unindexed source reads.
                while size < count:
                    resource, principal, space = (
                        registry.create_brane_in_current_transaction(
                            scope=scope, brane_type=kind, actor_id=None
                        )
                        for kind in (
                            "fixture.resource",
                            PRINCIPAL_BRANE_TYPE,
                            PRIVATE_SPACE_BRANE_TYPE,
                        )
                    )
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                        participants=(
                            participant("resource", resource.id, 1),
                            participant("owner", identity.principal_id, 2),
                            participant("space", identity.private_space_id, 3),
                        ),
                        actor_id=None,
                    )
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                        participants=(
                            participant("owner", principal.id, 1),
                            participant("space", space.id, 2),
                        ),
                        actor_id=None,
                    )
                    size += 1

            calls = []

            def observe(connection, statement, parameters, *, observed=calls):
                before = handler_reads(connection)
                records = real_rows(connection, statement, parameters)
                after = handler_reads(connection)
                with connection.cursor() as cursor:
                    cursor.execute("EXPLAIN FORMAT=JSON " + statement, parameters)
                    tables = tuple(plan_tables(json.loads(cursor.fetchone()[0])))
                observed.append((len(records), tables, sum(after[k] - before[k] for k in before)))
                return records

            with (
                self.provider().session(readonly=True) as session,
                session.read_snapshot(),
                patch.object(current, "rows", side_effect=observe),
            ):
                self.assertEqual(current.read_local_identity(session._connection), identity)
                current.require_private_scope(session._connection, principal_scope)
            self.assertEqual([call[0] for call in calls], [10, 8])
            measurements.append(calls)

        for index, name in enumerate(("local identity", "private scope")):
            with self.subTest(lookup=name):
                _, tables, work = measurements[-1][index]
                # Correct rows alone do not catch lost functional-index matching
                # (literal charset or scalar predicate), or global participant scans.
                for alias, key, access in (
                    ("s", "identity_space_participant_idx", "ref"),
                    ("p", "PRIMARY", "ref"),
                    ("r", "PRIMARY", "eq_ref"),
                ):
                    self.assertTrue(
                        any(
                            row["table_name"] == alias
                            and row.get("key") == key
                            and row["access_type"] == access
                            for row in tables
                        ),
                        (alias, key, tables),
                    )
                brane_reads = [row for row in tables if row["table_name"] in ("n", "branes")]
                self.assertEqual(len(brane_reads), 4)
                for row in brane_reads:
                    self.assertEqual(row.get("key"), "PRIMARY", row)
                    self.assertIn(row["access_type"], ("const", "eq_ref", "ref"), row)
                self.assertEqual(
                    sum(
                        row["table_name"] == "e"
                        and row.get("key") == "id"
                        and row["access_type"] in ("const", "eq_ref", "ref")
                        for row in tables
                    ),
                    3,
                )
                # Allow small optimizer bookkeeping changes, never growth-sized
                # work. These counts exclude transaction-custody control queries.
                self.assertLessEqual(work, measurements[0][index][2] + 16)

    def test_browser_quota_conflict_and_native_immutability(self):
        import pymysql

        from branespace.data_layer.mysql.database.statements import execute

        registration = self._register_at_quota()
        with (
            self.provider().session() as session,
            self.assertRaises(pymysql.DatabaseError),
            session.transaction(),
        ):
            execute(
                session._connection,
                "UPDATE local_shell_browser_bindings SET installation_id=%(id)s",
                {"id": str(uuid4())},
            )
        self.assertEqual(
            self.store().get(registration.binding_id).installation_id, registration.installation_id
        )
