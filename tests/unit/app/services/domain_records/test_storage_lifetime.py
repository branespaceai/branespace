"""Real selected record authority lifetime and acknowledged-write cleanup."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.domain_records import authority, commands, queries
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.domain_records import test_domain_record_commands as fixture
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin


class RecordPreparationProgressTests(unittest.TestCase):
    def test_recovery_admission_checks_raw_and_history_bound_native_signatures(self):
        from types import SimpleNamespace

        from branespace.app.runtime.storage.personal_history import (
            HistoryBoundRecordPreparation,
            supports_recoverable_preparation,
        )

        def declared(plugin_id, *, activation_failure_event_id=None):
            self.fail("Capability inspection must not perform a storage operation")

        def legacy(plugin_id, **unreviewed_options):
            self.fail("Capability inspection must not perform a storage operation")

        for method, eligible in ((declared, True), (legacy, False), (None, False)):
            native = SimpleNamespace(inspect_preparation_inputs=method)
            for port in (native, HistoryBoundRecordPreparation(None, native)):
                with self.subTest(method=method, wrapper=type(port).__name__):
                    self.assertEqual(supports_recoverable_preparation(port), eligible)


class RecordStorageLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(self.root)

    def selection(self):
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        return selected, selected.conversation_storage().connection_owner

    def failing_selection(self, selected):
        class ClosingSelection:
            def conversation_storage(self):
                return selected.conversation_storage()

            def close(self):
                selected.close()
                raise CoreStorageUnavailable("synthetic cleanup detail")

        return ClosingSelection()

    def test_actual_committed_record_survives_later_owner_close_failure(self):
        source = self.root / "catalog"
        fixture._write_plugin(source)
        install_enable_activate_plugin(self.home, fixture.PLUGIN_ID, source)
        (declaration,) = queries.list_domain_record_types(
            app_home=self.home, plugin_source_roots=(source,)
        )
        selected, owner = self.selection()
        action = str(uuid4())
        with (
            patch.object(
                authority, "select_core_storage", return_value=self.failing_selection(selected)
            ),
            self.assertLogs("branespace.app.runtime.storage.selection", level="WARNING") as logs,
        ):
            result = commands.create_domain_record(
                app_home=self.home,
                plugin_source_roots=(source,),
                authority_scope="test",
                idempotency_key=action,
                action_id=action,
                declaring_plugin_id=fixture.PLUGIN_ID,
                record_type_id=fixture.RECORD_TYPE_ID,
                declaration_digest=declaration.declaration_digest,
                document={"title": "Acknowledged", "note": "Retained"},
            )
        self.assertEqual(result.result_state, "created")
        self.assertEqual(owner.state().owned, 0)
        self.assertNotIn("synthetic cleanup detail", " ".join(logs.output))
        read = queries.read_domain_record(
            app_home=self.home,
            plugin_source_roots=(source,),
            declaring_plugin_id=fixture.PLUGIN_ID,
            record_type_id=fixture.RECORD_TYPE_ID,
            declaration_digest=declaration.declaration_digest,
            record_id=result.record_id,
        )
        self.assertEqual(read.document["title"], "Acknowledged")
