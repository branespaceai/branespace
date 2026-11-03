"""Fresh MySQL startup, browser authority and statistics through storage ports."""

import json
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBindingRevocation,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    OUTPUT_TOKENS,
    NativeStatsObservation,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStorageUnavailable
from branespace.kernel.ports.governance.browser_bindings import (
    BindingConflictError,
    BindingQuotaExceededError,
)
from branespace.kernel.services.substrate.events.token_usage import token_usage_summary
from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
    _registration,
)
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


class MySQLLocalAuthorityTests(MySQLRestoreFixture):
    def test_shared_permission_and_embedding_reads_withhold_false_cleanup(self):
        from tests.integration.models.provider_options.test_selected_storage import (
            assert_shared_authority_read_cleanup,
        )

        assert_shared_authority_read_cleanup(self, self.provider())

    def test_preparation_cursor_row_reuses_only_current_read_phase(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            assert_preparation_cursor_row_owned_reuse,
        )

        assert_preparation_cursor_row_owned_reuse(self, self.provider())

    def test_unconfirmed_read_cleanup_withholds_browser_binding(self):
        from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
            assert_unconfirmed_binding_read_withheld,
        )

        assert_unconfirmed_binding_read_withheld(self, self.store())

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

    def test_browser_registration_reopen_observation_revocation_and_rebuild(self):
        registration = _registration()
        first = self.store().register(registration, active_binding_limit=16)
        self.assertTrue(first.created)
        self.assertEqual(
            self.store().get_by_registration_request(registration.registration_request_id),
            first.binding,
        )
        self.assertFalse(self.store().register(registration, active_binding_limit=16).created)
        self.assertTrue(
            self.store().is_active(
                registration.binding_id,
                installation_id=registration.installation_id,
                shell_origin=registration.shell_origin,
            )
        )
        self.assertEqual(
            self.store().list_for_installation(registration.installation_id), (first.binding,)
        )
        self.store().record_last_used(binding_id=registration.binding_id)
        observed = self.store().get(registration.binding_id)
        self.assertIsNotNone(observed.last_used_at)
        request = LocalShellBrowserBindingRevocation(
            registration.binding_id, str(uuid4()), "user_requested"
        )
        revoked = self.store().revoke(request)
        self.assertFalse(revoked.binding.active)
        self.assertFalse(self.store().revoke(request).created)
        self.assertEqual(self.store().get(registration.binding_id), revoked.binding)
        self.assertEqual(self.store().rebuild_projection(), 1)
        self.assertFalse(self.store().get(registration.binding_id).active)

    def test_browser_quota_conflict_and_native_immutability(self):
        import pymysql

        from branespace.data_layer.mysql.database.statements import execute

        registration = _registration()
        self.store().register(registration, active_binding_limit=1)
        with self.assertRaises(BindingConflictError):
            self.store().register(
                replace(registration, shell_origin="http://127.0.0.1:65534"), active_binding_limit=1
            )
        other = replace(
            registration,
            binding_id=str(uuid4()),
            binding_brane_id=str(uuid4()),
            registration_request_id=str(uuid4()),
            registration_grant_id=str(uuid4()),
        )
        with self.assertRaises(BindingQuotaExceededError):
            self.store().register(other, active_binding_limit=1)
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

    def test_statistics_record_idempotence_read_and_rebuild(self):
        observation = NativeStatsObservation(
            str(uuid4()),
            "plugin.agent",
            "model.infer",
            "provider.model",
            "plugin.model",
            {INPUT_TOKENS: 100, OUTPUT_TOKENS: 25},
        )
        self.statistics_repository().record(observation)
        self.statistics_repository().record(observation)
        today = datetime.now(UTC).date()
        summary = token_usage_summary(self.statistics_repository(), days=7, today=today)
        self.assertEqual((summary.total_tokens, summary.reported_calls), (125, 1))
        self.statistics_repository().rebuild()
        self.assertEqual(
            token_usage_summary(self.statistics_repository(), days=7, today=today), summary
        )
