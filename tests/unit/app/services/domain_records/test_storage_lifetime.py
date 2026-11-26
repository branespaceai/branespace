"""Real selected record authority lifetime and acknowledged-write cleanup."""

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.domain_records import authority, commands, queries
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.domain_records import test_domain_record_commands as fixture
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin


class RecordStorageLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(self.root)

    def selection(self):
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        return selected, selected.conversation_storage().connection_owner

    def test_standalone_snapshot_closes_owner_and_injected_provider_remains_borrowed(self):
        selected, owner = self.selection()
        with patch.object(authority, "select_core_storage", return_value=selected) as choose:
            with authority.core_local_record_storage_scope(self.home) as storage:
                with storage.snapshot() as session:
                    self.assertIsNotNone(session.local_identity.read())
                self.assertGreater(owner.state().owned, 0)
            choose.assert_called_once()
        self.assertEqual(owner.state().owned, 0)
        with self.assertRaises(authority.DomainRecordAuthorityUnavailable), storage.snapshot():
            pass

        selected, owner = self.selection()
        with patch.object(authority, "select_core_storage", side_effect=AssertionError):
            with (
                authority.core_local_record_storage_scope(
                    self.home, provider=selected.conversation_storage()
                ) as borrowed,
                borrowed.snapshot(),
            ):
                pass
            self.assertGreater(owner.state().owned, 0)
            with (
                selected.conversation_storage().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                self.assertIsNotNone(session.local_identity.read())

    def test_initialization_failure_closes_new_owner(self):
        selected, owner = self.selection()
        failure = CoreStorageUnavailable("synthetic identity failure")
        with (
            patch.object(authority, "select_core_storage", return_value=selected),
            patch.object(authority.CoreLocalRecordStorage, "_personal_scope", side_effect=failure),
            self.assertRaises(CoreStorageUnavailable) as caught,
        ):
            authority.CoreLocalRecordStorage(self.home)
        self.assertIsInstance(caught.exception, ConversationStorageError)
        self.assertEqual(owner.state().owned, 0)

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

    def test_unknown_transaction_and_body_failure_remain_primary(self):
        selected, owner = self.selection()
        failure = TransactionOutcomeUnknownError("synthetic unknown outcome")

        @contextmanager
        def unknown_transaction(*, defer_unstarted=False):
            self.assertFalse(defer_unstarted)
            raise failure
            yield  # pragma: no cover

        with (
            patch.object(
                authority, "select_core_storage", return_value=self.failing_selection(selected)
            ),
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
            authority.core_local_record_storage_scope(self.home) as storage,
            storage.open() as session,
            patch.object(session.transactions, "transaction", unknown_transaction),
            storage.transaction(session),
        ):
            self.fail("Unknown transaction must not run its body")
        self.assertIs(caught.exception, failure)
        self.assertIn("Selected storage cleanup could not be confirmed.", failure.__notes__)
        self.assertEqual(owner.state().owned, 0)
