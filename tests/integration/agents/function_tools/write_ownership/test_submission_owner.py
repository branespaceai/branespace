"""Personal acceptance owns one writer without weakening currentness or receipts."""

import os
import unittest
from contextlib import contextmanager, nullcontext
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
)
from branespace.app.services.agents.sessions.lifecycle import submission
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.personal import function_tools as intake
from branespace.app.services.agents.sessions.personal import submission_owner as owners
from branespace.app.services.agents.tools.preparation import snapshot
from branespace.app.services.governance.connections.lifecycle.commands import update_connection
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage import fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class SubmissionOwnerContract(fixture.RemoteExecutionFixture):
    """The same selected-provider assertions apply without dialect SQL."""

    def arrange_submission(self, *, cold=False):
        with patch.object(snapshot, "_MAX_BYTES", 1) if cold else nullcontext():
            self.arrange_profile()
        if cold:
            self.assertFalse(self.profile._configuration.cacheable)
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            storage_provider=self.provider,
        )
        self.addCleanup(self.sessions.close)
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        self.request = dict(
            service=self.sessions,
            profile=self.profile,
            session_id=created.session.session_id,
            text_blocks=("One selected submission owner.",),
            generation_id=str(uuid4()),
            idempotency_key=str(uuid4()),
        )
        self.receipt_scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
            requested_provider_id=self.profile.record.document.agent_provider_id,
        )

    def submit(self):
        return submission.submit_function_tool_cli_turn(**self.request)

    def count_submission(self):
        acquire, transaction = ConnectionOwner.lease, DeferredStorageSession.transaction
        claim = submission.claim_turn_in_current_transaction
        acquisitions, transactions, active, writer, claimed = [], [], [], [], []

        @contextmanager
        def counted(owner, *args, **values):
            acquisitions.append(owner)
            self.assertEqual(active, [])
            with acquire(owner, *args, **values) as connection:
                active.append(owner)
                try:
                    yield connection
                finally:
                    active.pop()

        @contextmanager
        def written(owner):
            transactions.append(owner)
            with transaction(owner) as context:
                writer.append(context)
                try:
                    yield context
                finally:
                    writer.pop()

        def ordered_claim(**values):
            self.assertEqual(len(writer), 1)
            session, scope = writer[0]
            session.require_participant_lifetime(scope)
            queued = values["record"]
            self.assertEqual((queued.state.value, queued.revision), ("queued", 1))
            self.assertEqual(values["turns"].get(queued.turn_id), queued)
            receipt = session.idempotency.get(
                scope=self.receipt_scope,
                idempotency_key=self.request["idempotency_key"],
            )
            self.assertIs(receipt.state, CommandIdempotencyRecordState.COMPLETED)
            self.assertEqual(receipt.invocation_id, queued.turn_id)
            self.assertEqual(receipt.trace_event_id, queued.accepted_event_id)
            self.assertEqual(receipt.trace_event_sequence, queued.accepted_event_sequence)
            claimed.append(queued)
            return claim(**values)

        with (
            patch.object(ConnectionOwner, "lease", counted),
            patch.object(DeferredStorageSession, "transaction", written),
            patch.object(submission, "claim_turn_in_current_transaction", ordered_claim),
        ):
            result = self.submit()
        self.assertEqual(len(acquisitions), 1)
        self.assertEqual(len(transactions), 1)
        self.assertEqual(active, [])
        self.assertEqual(writer, [])
        self.assertEqual(len(claimed), 0 if result[1] is None else 1)
        return result

    def require_receipt(self, claimed):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(claimed.turn_id), claimed)
            receipt = reader.idempotency.get(
                scope=self.receipt_scope,
                idempotency_key=self.request["idempotency_key"],
            )
            self.assertIs(receipt.state, CommandIdempotencyRecordState.COMPLETED)
            self.assertEqual(receipt.invocation_id, claimed.turn_id)
            self.assertEqual(receipt.trace_event_id, claimed.accepted_event_id)
            self.assertEqual(receipt.trace_event_sequence, claimed.accepted_event_sequence)
            self.assertEqual(reader.runtime.list_jobs(), ())
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def require_absent(self, events):
        self.assertEqual(self.events(), events)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.turns.active_for_conversation(self.request["session_id"]))
            self.assertIsNone(
                reader.idempotency.get(
                    scope=self.receipt_scope,
                    idempotency_key=self.request["idempotency_key"],
                )
            )
            self.assertEqual(reader.runtime.list_jobs(), ())
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_owned_duplicate_preserves_an_ordinary_writer_receipt(self):
        self.arrange_submission()
        with patch.object(intake, "prepare_submission_owner", return_value=None):
            first, claimed = self.submit()
        before = self.events()
        duplicate, second = self.count_submission()
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, first.turn)
        self.assertIsNone(second)
        self.assertEqual(self.events(), before)
        self.require_receipt(claimed)

    def test_uncached_consumer_metadata_uses_the_same_single_writer(self):
        self.arrange_submission(cold=True)
        result, claimed = self.count_submission()
        self.assertFalse(result.duplicate)
        self.require_receipt(claimed)

    def test_archived_receipt_replays_on_both_submission_owners(self):
        self.arrange_submission()
        first, claimed = self.count_submission()
        archived = self.sessions.archive_session(
            session_id=self.request["session_id"],
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        self.assertTrue(archived.session.archived)
        committed = self.events()
        for owned in (True, False):
            with self.subTest(owned=owned):
                if owned:
                    duplicate, second = self.count_submission()
                else:
                    with patch.object(intake, "prepare_submission_owner", return_value=None):
                        duplicate, second = self.submit()
                self.assertTrue(duplicate.duplicate)
                self.assertEqual(duplicate.turn, first.turn)
                self.assertIsNone(second)
                self.assertEqual(self.events(), committed)
                self.require_receipt(claimed)

    def before_acquisition_refusal(self, *, change_back, archive):
        self.arrange_submission()
        acquire, arrived, committed, completed = ConnectionOwner.lease, [], [], []

        @contextmanager
        def intervene(owner, *args, **values):
            if not arrived:
                arrived.append(True)
                if change_back:
                    for endpoint in (
                        "https://mcp.example/changed",
                        "https://mcp.example/synthetic",
                    ):
                        update_connection(
                            home=self.home,
                            plugin_source_roots=(self.root,),
                            connection_id=self.connection.connection_id,
                            display_name="Selected remote tool",
                            settings={"endpoint": endpoint},
                            secret_refs={},
                            command_origin="local.cli",
                            storage_provider=self.reopen(),
                        )
                if archive:
                    archived = self.sessions.archive_session(
                        session_id=self.request["session_id"],
                        command_origin="local.cli",
                        authority_scope=f"app_home:{self.home}",
                        idempotency_key=str(uuid4()),
                    )
                    self.assertTrue(archived.session.archived)
                committed.extend(self.events())
                completed.append(True)
            with acquire(owner, *args, **values) as context:
                yield context

        content_store = self.content_store_type()
        with (
            patch.object(ConnectionOwner, "lease", intervene),
            patch.object(
                content_store, "publish", side_effect=AssertionError("private content")
            ) as content,
            self.assertRaises(AgentSessionError),
        ):
            self.submit()
        self.assertEqual(arrived, [True])
        self.assertEqual(completed, [True])
        content.assert_not_called()
        self.require_absent(tuple(committed))

    def test_change_back_and_archived_conversation_before_acquisition_refuse(self):
        self.before_acquisition_refusal(change_back=True, archive=True)

    def custom_metadata_keeps_ordinary_dispatch(self, *, restores):
        self.arrange_submission()
        kind = type(self.catalog_authority._options)
        capture, reached = kind._capture, []

        def custom(receiver, *args, **values):
            reached.append(True)
            if restores:
                kind._capture = capture
            self.assertIsNone(values.get("_storage_session"))
            self.assertIsNone(values.get("_transaction_scope"))
            return capture(receiver, *args, **values)

        with (
            patch.object(kind, "_capture", custom),
            patch.object(
                owners._PersonalSubmissionOwner,
                "transaction",
                side_effect=AssertionError("custom metadata entered the owned writer"),
            ),
        ):
            result, claimed = self.submit()
        self.assertTrue(reached)
        self.assertFalse(result.duplicate)
        self.require_receipt(claimed)

    def test_self_restoring_metadata_retains_ordinary_dispatch(self):
        self.custom_metadata_keeps_ordinary_dispatch(restores=True)


class SQLiteSubmissionOwnerTests(SubmissionOwnerContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSubmissionOwnerTests(SubmissionOwnerContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen
