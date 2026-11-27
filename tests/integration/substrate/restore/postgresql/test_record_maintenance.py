"""Personal operator record recovery preserves ordinary nonready refusal."""

import os
import unittest
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.record_preparation import (
    inspect_record_schema_preparation,
    prepare_record_schema_under_maintenance,
)
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.extensions.record_preparation import SchemaJournal
from branespace.data_layer.postgresql.extensions.record_recovery import SchemaCatalog
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.domain_records import test_domain_record_commands as records
from tests.integration.substrate.restore.custody import test_personal_backup


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL required."
)
class PostgreSQLRecordMaintenanceTests(unittest.TestCase):
    remove_native_fixture = test_personal_backup.PostgreSQLPersonalBackupTests.remove_native_fixture

    def setUp(self):
        test_personal_backup.PostgreSQLPersonalBackupTests.setUp(self)
        self.addCleanup(self.selected.close)

    def test_user_can_stop_at_a_native_checkpoint_then_resume(self):
        from tests.integration.substrate.restore.contracts.record_maintenance import (
            require_checkpoint_stop_and_resume,
        )

        require_checkpoint_stop_and_resume(self)

    def test_one_migration_statement_can_exceed_the_runtime_limit(self):
        from tests.integration.substrate.restore.contracts.record_maintenance import (
            require_long_migration_statement,
        )

        require_long_migration_statement(self, dialect="postgresql")

    def test_portable_final_profile_failure_reconciles_without_new_events(self):
        from tests.integration.substrate.restore.contracts.record_maintenance import (
            require_interrupted_record_retry,
        )

        require_interrupted_record_retry(self, dialect="postgresql")

    def install(self):
        self.catalog = self.home / "catalog"
        records._write_plugin(self.catalog)
        values = dict(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=records.PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.selected.conversation_storage(),
        )
        install_plugin(**values)
        enable_plugin(**values)

    def prepare(self):
        with personal_storage_maintenance(self.home) as custody:
            return prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=records.PLUGIN_ID,
                plugin_source_roots=(self.catalog,),
                custody=custody,
                vault=self.vault,
            )

    def facts(self):
        with open_connection(self.target.operator(self.vault), readonly=True) as connection:
            return (
                connection.execute("SELECT revision,complete FROM core_schema_current").fetchone(),
                connection.execute(
                    "SELECT COUNT(*) AS n FROM plugin_record_schema_preparations "
                    "WHERE completion_event_id IS NOT NULL"
                ).fetchone()["n"],
                connection.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"],
            )

    def test_failed_runtime_verification_requires_explicit_exact_reinspection(self):
        self.install()
        original = SchemaCatalog.require_prepared

        def fail_runtime(catalog, request):
            if catalog._connection.info.user == self.target.runtime_user:
                raise RecordSchemaUnavailable("fixture runtime verification failure")
            return original(catalog, request)

        with (
            patch.object(SchemaCatalog, "require_prepared", fail_runtime),
            self.assertRaisesRegex(RecordSchemaUnavailable, "fixture runtime verification"),
        ):
            self.prepare()
        before, settled, events = self.facts()
        self.assertEqual((before["complete"], settled), (0, 1))
        with (
            self.assertRaises((ConversationStorageError, CoreStorageUnavailable)),
            self.selected.conversation_storage().runtime_session(readonly=True),
        ):
            self.fail("ordinary runtime admitted an incomplete profile")
        receipt = self.prepare()
        after, settled_after, events_after = self.facts()
        self.assertEqual((after["complete"], settled_after, events_after), (1, settled, events))
        self.assertGreater(after["revision"], before["revision"])
        self.assertTrue(receipt.completion_event_id)
        with (
            select_core_storage(self.home, vault=self.vault) as selected,
            selected.conversation_storage().runtime_session(readonly=True),
        ):
            pass

    def test_changed_preparation_inputs_refuse_before_intent_or_ddl(self):
        self.install()
        request = inspect_record_schema_preparation(
            home=self.home,
            plugin_id=records.PLUGIN_ID,
            plugin_source_roots=(self.catalog,),
            selected=self.selected,
        )
        before = self.facts()
        with personal_storage_maintenance(self.home):
            port = self.selected.record_schema_maintenance()
            inputs = port.inspect_preparation_inputs(records.PLUGIN_ID)
            with open_connection(self.target.operator(self.vault)) as connection:
                connection.execute(
                    "UPDATE plugin_lifecycle SET name=name||' changed' WHERE plugin_id=%s",
                    (records.PLUGIN_ID,),
                )
            with (
                patch.object(
                    SchemaJournal, "enter", side_effect=AssertionError("intent dispatched")
                ),
                self.assertRaises(RecordSchemaUnavailable),
            ):
                port.prepare(request, expected_inputs=inputs)
        self.assertEqual(self.facts(), before)
