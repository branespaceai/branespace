"""Closed personal submission keeps its canonical graph and failure boundaries."""

import os
import sys
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionOutcomeUnknown,
)
from branespace.app.services.agents.sessions.personal import submission_owner as owners
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    RELATION_CREATED_EVENT_TYPE,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
)
from tests.integration.agents.function_tool_preparation.storage import fixture as profiles
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.write_ownership import (
    test_submission_owner as owner_tests,
)
from tests.integration.relevance.storage.fixture import select_initialized_native_provider
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


@contextmanager
def observe_calls(function):
    """Record actual entry without replacing a participating implementation."""
    tool = next(index for index in range(6) if sys.monitoring.get_tool(index) is None)
    calls = []
    sys.monitoring.use_tool_id(tool, "submission-command-test")

    def entered(code, offset):
        calls.append(code)

    try:
        sys.monitoring.register_callback(tool, sys.monitoring.events.PY_START, entered)
        sys.monitoring.set_local_events(tool, function.__code__, sys.monitoring.events.PY_START)
        yield calls
    finally:
        sys.monitoring.set_local_events(tool, function.__code__, 0)
        sys.monitoring.register_callback(tool, sys.monitoring.events.PY_START, None)
        sys.monitoring.free_tool_id(tool)


@contextmanager
def after_return(function, callback):
    """Inject return loss only after the original generator has finished cleanup."""
    tool = next(index for index in range(6) if sys.monitoring.get_tool(index) is None)
    code = function.__wrapped__.__code__
    sys.monitoring.use_tool_id(tool, "submission-return-loss-test")

    def returned(code, offset, result):
        callback()

    try:
        sys.monitoring.register_callback(tool, sys.monitoring.events.PY_RETURN, returned)
        sys.monitoring.set_local_events(tool, code, sys.monitoring.events.PY_RETURN)
        yield
    finally:
        sys.monitoring.set_local_events(tool, code, 0)
        sys.monitoring.register_callback(tool, sys.monitoring.events.PY_RETURN, None)
        sys.monitoring.free_tool_id(tool)


class SubmissionCommandContract(owner_tests.SubmissionOwnerContract):
    """Selected-provider contract; native harnesses reuse these same assertions."""

    def observe_apply(self):
        from branespace.data_layer.common.agent_custody.turns.submission import (
            apply_personal_submission,
        )

        return observe_calls(apply_personal_submission)

    def require_exact_graph(self, before, claimed):
        added = self.events()[len(before) :]
        self.assertEqual(
            tuple(event.event_type for event in added),
            (
                BRANE_CREATED_EVENT_TYPE,
                BRANE_CREATED_EVENT_TYPE,
                RELATION_CREATED_EVENT_TYPE,
                RELATION_CREATED_EVENT_TYPE,
                RELATION_CREATED_EVENT_TYPE,
                RELATION_CREATED_EVENT_TYPE,
                AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
            ),
        )
        accepted, dispatched = added[-2:]
        self.assertEqual(accepted.id, claimed.accepted_event_id)
        self.assertEqual(accepted.sequence, claimed.accepted_event_sequence)
        self.assertEqual(dispatched.id, claimed.latest_event_id)
        self.assertEqual(dispatched.sequence, claimed.latest_event_sequence)
        self.assertEqual(dispatched.payload["previous_revision"], 1)
        self.assertEqual(dispatched.payload["generation_id"], self.request["generation_id"])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            for event in added[:2]:
                brane = reader.branes.get_brane(event.payload["brane_id"])
                self.assertIsNotNone(brane)
                self.assertEqual(brane.source_event_id, event.id)
                self.assertEqual(brane.brane_type, event.payload["brane_type"])
            for event in added[2:6]:
                relation = reader.relations.get_relation(event.payload["relation_id"])
                self.assertIsNotNone(relation)
                self.assertEqual(relation.source_event_id, event.id)
                self.assertEqual(relation.relation_type, event.payload["relation_type"])
                self.assertEqual(
                    relation_participants_payload(relation.participants),
                    event.payload["participants"],
                )
            self.assertEqual(
                reader.structured_content.read(
                    brane_id=claimed.submitted_message_id,
                    schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                    object_id=ObjectId(claimed.submitted_content_object_id),
                    max_bytes=4096,
                ),
                message_content_bytes_from_text_blocks(self.request["text_blocks"]),
            )
        self.require_receipt(claimed)

    def test_closed_command_keeps_exact_graph_receipt_and_single_claim(self):
        self.arrange_submission()
        before = self.events()
        index = self.profile._configuration.lease._owner
        frontier = index._cursor
        with self.observe_apply() as calls:
            result, claimed = self.submit()
        self.assertEqual(len(calls), 1)
        self.assertFalse(result.duplicate)
        self.assertEqual((claimed.state.value, claimed.revision), ("running", 2))
        self.assertEqual(claimed.claimed_generation_id, self.request["generation_id"])
        self.assertEqual(result.turn.turn_id, claimed.turn_id)
        self.assertIs(index._cursor, frontier)
        self.require_exact_graph(before, claimed)
        committed = self.events()
        duplicate, second = self.submit()
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn, result.turn)
        self.assertIsNone(second)
        self.assertEqual(self.events(), committed)
        self.require_receipt(claimed)

    def test_replaced_claim_keeps_the_existing_ordinary_writer(self):
        self.arrange_submission()
        before = self.events()
        with self.observe_apply() as calls:
            result, claimed = self.count_submission()
        self.assertEqual(calls, [])
        self.assertFalse(result.duplicate)
        self.require_exact_graph(before, claimed)

    def test_replaced_registry_instance_uses_a_fresh_ordinary_owner(self):
        from branespace.app.runtime.storage.selection import (
            selected_submission_writer,
        )

        self.arrange_submission()
        before, changed, dispatched = self.events(), [], []
        code = selected_submission_writer.__code__

        def substitute(frame, event, result):
            if event != "call" or frame.f_code is not code or changed:
                return
            service = frame.f_locals["session"].brane_commands._service
            original = service.create_brane_in_current_transaction

            def self_restoring(**values):
                del service.create_brane_in_current_transaction
                dispatched.append(True)
                return original(**values)

            service.create_brane_in_current_transaction = self_restoring
            changed.append(service)

        previous = sys.getprofile()
        with self.observe_apply() as calls:
            sys.setprofile(substitute)
            try:
                result, claimed = self.submit()
            finally:
                sys.setprofile(previous)
        self.assertEqual(len(changed), 1)
        self.assertEqual(dispatched, [])
        self.assertEqual(calls, [])
        self.assertFalse(result.duplicate)
        self.require_exact_graph(before, claimed)

    def expired_receipt_is_pruned(self, *, same_key):
        self.arrange_submission()
        expired_key = self.request["idempotency_key"] if same_key else "expired-other-key"
        with self.reopen().session() as writer, writer.transaction():
            expired = writer.idempotency.reserve(
                scope=self.receipt_scope,
                idempotency_key=expired_key,
                request_digest="sha256:" + "e" * 64,
                selected_provider_id=self.profile.record.document.agent_provider_id,
                invocation_id=None,
                now="2000-01-01T00:00:00Z",
                expires_at="2000-01-02T00:00:00Z",
            )
            self.assertIs(expired.state, CommandIdempotencyReservationState.RESERVED)
            self.assertEqual(
                writer.idempotency.get(
                    scope=self.receipt_scope,
                    idempotency_key=expired_key,
                ),
                expired.record,
            )
        before = self.events()
        with self.observe_apply() as calls:
            result, claimed = self.submit()
        self.assertEqual(len(calls), 0 if same_key else 1)
        self.assertFalse(result.duplicate)
        self.require_exact_graph(before, claimed)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            current = reader.idempotency.get(
                scope=self.receipt_scope,
                idempotency_key=self.request["idempotency_key"],
            )
            self.assertNotEqual(current.request_digest, expired.record.request_digest)
            self.assertNotEqual(current.expires_at, expired.record.expires_at)
            if not same_key:
                self.assertIsNone(
                    reader.idempotency.get(
                        scope=self.receipt_scope,
                        idempotency_key=expired_key,
                    )
                )

    def test_expired_same_key_uses_ordinary_receipt_replacement(self):
        self.expired_receipt_is_pruned(same_key=True)

    def test_closed_command_prunes_expired_other_keys(self):
        self.expired_receipt_is_pruned(same_key=False)

    def test_callback_mutation_after_closed_apply_cannot_commit(self):
        from branespace.app.services.agents.tools.preparation.configuration import (
            _PreparedFunctionToolConfiguration,
        )

        self.arrange_submission()
        before, inserted = self.events(), []
        mutation = dict(
            event_type="fixture.submission.unowned_mutation",
            actor_id="local.node.operator",
            source="fixture.submission",
            payload={"attempt": "must_roll_back"},
        )
        Event(sequence=1, id="synthetic-validation", created_at="2000-01-01T00:00:00Z", **mutation)
        code = _PreparedFunctionToolConfiguration._require_profile_matches.__code__
        with self.observe_apply() as calls:

            def inject(frame, event, result):
                if (
                    event != "call"
                    or frame.f_code is not code
                    or inserted
                    or not calls
                    or frame.f_back is None
                    or frame.f_back.f_code
                    is not owners._PersonalSubmissionOwner._require_current.__code__
                ):
                    return
                session = frame.f_back.f_locals["session"]
                inserted.append(session.events.append(**mutation))

            previous = sys.getprofile()
            sys.setprofile(inject)
            try:
                with self.assertRaises(AgentSessionError):
                    self.submit()
            finally:
                sys.setprofile(previous)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(inserted), 1)
        self.require_absent(before)

    def test_caught_partial_fragment_failure_still_rolls_back(self):
        self.arrange_submission()
        before, inserted, caught = self.events(), [], []
        with self.reopen().session(readonly=True) as reader:
            append_code = type(reader.events).append.__code__
        transaction = owners._PersonalSubmissionOwner.transaction

        @contextmanager
        def catch_fragment(owner, **values):
            with transaction(owner, **values) as context:
                try:
                    yield context
                except OSError:
                    caught.append(True)

        def fail_after_insert(frame, event, result):
            if (
                event == "return"
                and frame.f_code is append_code
                and not inserted
                and getattr(result, "event_type", None)
                == AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE
            ):
                inserted.append(result)
                raise OSError("synthetic return loss after dispatch event insertion")

        previous = sys.getprofile()
        with (
            self.observe_apply() as calls,
            patch.object(owners._PersonalSubmissionOwner, "transaction", catch_fragment),
        ):
            sys.setprofile(fail_after_insert)
            try:
                with self.assertRaises(AgentSessionError):
                    self.submit()
            finally:
                sys.setprofile(previous)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(inserted), 1)
        self.assertEqual(caught, [True])
        self.require_absent(before)

    def closed_reply_loss(self, error_type):
        self.arrange_submission()
        finished = []

        def lost():
            finished.append(True)
            raise error_type("synthetic closed submission acknowledgement loss")

        before = self.events()
        with (
            self.observe_apply() as calls,
            after_return(owners._PersonalSubmissionOwner.transaction, lost),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            self.submit()
        self.assertEqual(finished, [True])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.events()) - len(before), 8)
        committed = self.events()
        duplicate, second = self.submit()
        self.assertTrue(duplicate.duplicate)
        self.assertIsNone(second)
        self.assertEqual(self.events(), committed)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_closed_command_commit_reply_loss_is_unknown_without_retry(self):
        self.closed_reply_loss(TransactionCommitOutcomeUnknownError)

    def test_closed_command_cleanup_reply_loss_is_unknown_without_retry(self):
        self.closed_reply_loss(TransactionCommittedCleanupError)


class SQLiteSubmissionCommandTests(SubmissionCommandContract, unittest.TestCase):
    def test_metadata_savepoint_rollback_is_not_admitted_as_command_writes(self):
        owner_tests.SQLiteSubmissionOwnerTests.test_metadata_savepoint_rollback_is_not_admitted_as_command_writes(
            self
        )

    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSubmissionCommandTests(SubmissionCommandContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class _NativeSubmissionFixture:
    def setUp(self):
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        native = self.fixture_type()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.provider = select_initialized_native_provider(
            self,
            native.provider(),
            engine=self.engine,
            identity=native.identity,
        )
        profiles.arrange(self)

    def reopen(self):
        return replace(self.provider)


class OracleSubmissionCommandTests(
    _NativeSubmissionFixture,
    SubmissionCommandContract,
    OracleRestoreFixture,
):
    fixture_type, engine = OracleRestoreFixture, "oracle"


class MySQLSubmissionCommandTests(
    _NativeSubmissionFixture,
    SubmissionCommandContract,
    MySQLRestoreFixture,
):
    fixture_type, engine = MySQLRestoreFixture, "mysql"


class SQLServerSubmissionCommandTests(
    _NativeSubmissionFixture,
    SubmissionCommandContract,
    SQLServerRestoreFixture,
):
    fixture_type, engine = SQLServerRestoreFixture, "sqlserver"
