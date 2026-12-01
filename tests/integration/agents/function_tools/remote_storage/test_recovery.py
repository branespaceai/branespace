"""Selected canonical closure after observed process exit; never remote settlement."""

import os
import sys
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.oauth.writer_owner import StoppedToolOwnerUnavailable
from branespace.app.runtime.storage import selection
from branespace.app.services.governance.authorizations.lifecycle import reconciliation
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    TOOL_CUSTODY_CLOSED_EVENT,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tools.remote_storage.recovery_fixture import RecoveryFixture
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)


class RecoveryContract(RecoveryFixture):
    def test_captured_provider_closes_local_use_after_real_stop_and_reopens(self):
        with self.ready_tool(prepare_execution=False):
            self.orphan()
            before = self.event_rows()
            with patch.object(
                selection, "select_core_storage", side_effect=AssertionError("provider reselected")
            ) as select_storage:
                result = self.recover()
            select_storage.assert_not_called()
            self.assertEqual(
                result,
                {
                    "invocation_id": self.invocation_id,
                    "credential_use_closed": True,
                    "already_closed": False,
                    "remote_outcome": "outcome_unknown",
                },
            )
            self.assertEqual(self.closure()["receipt_record"]["closure_method"], "owner_reconciled")
            self.check_use()
            after = self.event_rows()
            self.assertEqual(after[:-1], before)
            self.assertEqual(after[-1].event_type, TOOL_CUSTODY_CLOSED_EVENT)
            # Canonical readback, with no live witness, writes nothing on repetition.
            self.assertTrue(self.recover()["already_closed"])
            self.assertEqual(self.event_rows(), after)
            self.assert_remote_unchanged()

    def test_live_owner_keeps_custody_unresolved(self):
        with self.ready_tool(prepare_execution=False):
            self.orphan()
            with self.assertRaises(StoppedToolOwnerUnavailable):
                self.recover(owner_captured=None, wait_seconds=1)
            self.assertIsNone(self.closure())
            self.assert_remote_unchanged()

    def test_history_guard_rejection_after_stop_prevents_closure(self):
        with self.ready_tool(prepare_execution=False):
            self.orphan()
            with self.provider.session(readonly=True) as session:
                history_type = type(session.history)
            with (
                patch.object(
                    history_type,
                    "require_current",
                    side_effect=RuntimeError("synthetic changed history"),
                ),
                self.assertRaisesRegex(RuntimeError, "synthetic changed history"),
            ):
                self.recover()
            self.assertIsNone(self.closure())
            self.assert_remote_unchanged()

    def test_changed_canonical_inputs_after_stop_prevent_closure(self):
        with self.ready_tool(prepare_execution=False):
            self.orphan()
            read = reconciliation._tool_recovery_inputs
            captures = []

            def changed(session, invocation_id):
                record, authorization, binding = read(session, invocation_id)
                captures.append(record)
                if len(captures) > 1:
                    binding = dict(binding) | {"host_generation_id": "synthetic changed generation"}
                return record, authorization, binding

            with (
                patch.object(reconciliation, "_tool_recovery_inputs", changed),
                self.assertRaises(reconciliation.OAuthDiscoveryUnavailable),
            ):
                self.recover()
            self.assertEqual(len(captures), 2)
            self.assertIsNone(self.closure())
            self.assert_remote_unchanged()

    def test_separate_reflection_fence_prevents_owner_recovery(self):
        with self.ready_tool(prepare_execution=False):
            self.orphan()
            with self.provider.session(readonly=True) as session:
                turns_type = type(session.function_tool_turns)
            reflected = SimpleNamespace(
                turn=SimpleNamespace(reason_code="credential_reflection_blocked"), lifecycle=()
            )
            with (
                patch.object(turns_type, "for_run", return_value=reflected),
                self.assertRaises(reconciliation.OAuthDiscoveryUnavailable),
            ):
                self.recover()
            self.assertIsNone(self.owner.poll(), "rejection must precede the stop callback")
            self.assertIsNone(self.closure())
            self.assert_remote_unchanged()

    def publication_fault(self, mode):
        triggered = []

        @contextmanager
        def session(*, readonly=False):
            with self.provider.session(readonly=readonly) as selected:
                if readonly:
                    yield selected
                    return
                transaction = selected.transaction
                inspect = selected.tool_invocations.inspect_credential_custody_closure
                committed = False

                @contextmanager
                def write():
                    nonlocal committed
                    with transaction() as scope:
                        yield scope
                    committed = True
                    if mode == "commit":
                        triggered.append(mode)
                        raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

                def readback(*args, **kwargs):
                    if committed and mode == "readback":
                        triggered.append(mode)
                        raise OSError("synthetic lost readback")
                    return inspect(*args, **kwargs)

                with (
                    patch.object(selected, "transaction", write),
                    patch.object(
                        selected.tool_invocations, "inspect_credential_custody_closure", readback
                    ),
                ):
                    yield selected

        return SimpleNamespace(session=session), triggered

    def check_publication_fault(self, mode):
        with self.ready_tool(prepare_execution=False):
            self.orphan()
            fault, triggered = self.publication_fault(mode)
            with self.assertRaises(reconciliation.OAuthToolCustodyRecoveryOutcomeUnknown) as caught:
                self.recover(storage_provider=fault)
            self.assertEqual(caught.exception.invocation_id, self.invocation_id)
            self.assertEqual(triggered, [mode])
            self.assertIsNotNone(self.closure())
            self.assertTrue(self.recover()["already_closed"])
            self.assert_remote_unchanged()

    def test_lost_commit_ack_reports_uncertainty_without_repeating_effect(self):
        self.check_publication_fault("commit")

    def test_failed_independent_readback_reports_uncertainty(self):
        self.check_publication_fault("readback")


@unittest.skipUnless(sys.platform == "darwin", "stopped-owner witness is macOS-only")
class SQLiteRecoveryTests(RecoveryContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    sys.platform == "darwin" and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"),
    "macOS and disposable PostgreSQL required",
)
class PostgreSQLRecoveryTests(RecoveryContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
