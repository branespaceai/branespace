"""Fresh SQLServer startup, browser authority and statistics through storage ports."""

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
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerFreshStartupTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)
        self.operator, self.runtime, self.identity = (
            self.native.owner,
            self.native.runtime,
            self.native.identity,
        )

    def test_personal_initialization_is_immediately_readable_and_idempotent(self):
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from branespace.data_layer.sqlserver.runtime.personal import (
            SQLServerPersonalCoreStorageBootstrap,
        )

        revision = CoreStorageRevision(self.identity, 1, "2" * 64, "1" * 64)
        bootstrap = SQLServerPersonalCoreStorageBootstrap(self.operator, self.runtime)
        self.assertGreater(bootstrap.initialize(self.identity), 0)
        provider = SQLServerConversationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=revision,
            connections=self.native.connections,
        )
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        bootstrap.require_ready(self.identity)
        bootstrap.require_revision(revision)
        self.assertEqual(bootstrap.initialize(self.identity), 0)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.history.current().identity, self.identity)

    def test_interrupted_ddl_requires_explicit_exact_repair_before_resume(self):
        from branespace.data_layer.sqlserver.database import migrations
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.schema import _initialization_lock
        from branespace.data_layer.sqlserver.database.statements import rows
        from branespace.data_layer.sqlserver.runtime.personal import (
            SQLServerPersonalCoreStorageBootstrap,
        )

        bootstrap = SQLServerPersonalCoreStorageBootstrap(self.operator, self.runtime)
        first = migrations.load_migrations()[0]
        execute = migrations.execute
        qualified = first.source.replace("[__core__]", "[" + self.operator.namespace + "]")

        def lost_acknowledgement(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            if statement == qualified:
                raise OSError("synthetic DDL acknowledgement loss")
            return result

        with (
            patch.object(migrations, "execute", side_effect=lost_acknowledgement),
            self.assertRaises(CoreStorageUnavailable),
        ):
            bootstrap.initialize(self.identity)
        with self.assertRaises(CoreStorageUnavailable):
            bootstrap.initialize(self.identity)
        with open_connection(self.operator, namespace_required=False) as connection:
            self.assertEqual(
                rows(connection, "SELECT outcome FROM core_schema_migrations"),
                ({"outcome": "started"},),
            )
            with _initialization_lock(connection, self.operator.namespace) as lease:

                def verified():
                    return rows(
                        connection,
                        "SELECT m.definition FROM sys.sql_modules m JOIN sys.objects o ON o.object_id=m.object_id "
                        "WHERE o.schema_id=SCHEMA_ID() AND o.name='core_json_number' AND o.type='FN'",
                    ) == ({"definition": qualified},)

                migrations.confirm_migration_repair(
                    connection,
                    first.version,
                    first.checksum,
                    verified,
                    require_custody=lease.require_held,
                )
        self.assertGreater(bootstrap.initialize(self.identity), 0)
        bootstrap.require_ready(self.identity)


class SQLServerLocalAuthorityTests(SQLServerRestoreFixture):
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
        from branespace.data_layer.sqlserver.governance.identity.browser_bindings import (
            SQLServerLocalShellBrowserBindingStore,
        )

        return SQLServerLocalShellBrowserBindingStore(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            connections=self.native.connections,
        )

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
        import pyodbc

        from branespace.data_layer.sqlserver.database.statements import execute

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
            self.assertRaises(pyodbc.DatabaseError),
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
