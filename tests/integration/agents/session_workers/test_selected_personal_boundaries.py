"""Selected personal custody fails closed before effects and after uncertain claims."""

import os
import sqlite3
import traceback
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage import selection as storage_selection
from branespace.app.services.agents.sessions import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle import submission as legacy_submission
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_CANCELLATION_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_CANCEL_COMMAND,
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
)
from branespace.app.services.agents.sessions.personal import storage, submission
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AgentSessionTurnAttachment,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.agents.session_workers import test_selected_storage as worker


class _LostCommitAcknowledgement:
    """Execute a real native COMMIT, then lose only its acknowledgement."""

    def __init__(self, connection, commits, driver_error):
        self._connection, self._commits, self._driver_error = connection, commits, driver_error

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def execute(self, query, *args, **kwargs):
        result = self._connection.execute(query, *args, **kwargs)
        if query == "COMMIT":
            self._commits.append(1)
            raise self._driver_error("synthetic_sensitive_native_detail")
        return result


class SelectedPersonalBoundaryContract:
    prepare = worker.PersonalWorkerContract.prepare
    activate = worker.PersonalWorkerContract.activate
    load_runtime = worker.PersonalWorkerContract.load_runtime

    def service(self, provider=None):
        return AgentSessionService(
            app_home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=self.provider if provider is None else provider,
        )

    def create(self, service, *, key="create"):
        return service.create_session(
            command_origin="local.http",
            authority_scope=worker.AUTHORITY,
            idempotency_key=key,
        ).session.session_id

    def submit(self, service, session_id, *, key="submit", **changes):
        arguments = dict(
            session_id=session_id,
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            model_id=None,
            text_blocks=("Personal boundary proof",),
            command_origin="local.http",
            authority_scope=worker.AUTHORITY,
            idempotency_key=key,
        )
        arguments.update(changes)
        return service.submit_turn(**arguments).turn

    def durable_state(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events()
        objects = tuple(
            sorted(
                (str(path.relative_to(self.home)), path.read_bytes())
                for path in (self.home / "objects").rglob("*")
                if path.is_file()
            )
        )
        return events, objects

    def assert_no_model_or_fallback(self):
        self.assertFalse(self.call_log.exists())
        if hasattr(self, "destination"):
            self.assertFalse(database_path(self.home).exists())

    def test_unavailable_explicit_provider_never_selects_or_opens_legacy_storage(self):
        self.prepare()
        before = self.durable_state()
        attempts = []

        class UnavailableProvider:
            @contextmanager
            def session(self, *, readonly=False):
                attempts.append(readonly)
                raise ConversationStorageError("synthetic_sensitive_provider_detail")
                yield  # pragma: no cover -- a provider context that fails during entry

        service = self.service(UnavailableProvider())
        with (
            patch.object(storage, "select_core_storage", side_effect=AssertionError("fallback")),
        ):
            for operation in (
                lambda: self.create(service),
                lambda: service.claim_next_turn(generation_id=new_worker_generation_id()),
            ):
                with self.assertRaises(AgentSessionUnavailable) as caught:
                    operation()
                self.assertNotIn(
                    "synthetic_sensitive_provider_detail",
                    "".join(traceback.format_exception(caught.exception)),
                )
        self.assertEqual(attempts, [True, True])
        self.assertEqual(self.durable_state(), before)
        self.assert_no_model_or_fallback()

    def test_unconfirmed_attachment_and_unadmitted_intake_reject_before_content_or_events(self):
        self.prepare()
        service = self.service()
        session_id = self.create(service)
        before = self.durable_state()
        attachment = AgentSessionTurnAttachment(
            position=1,
            artifact_id=str(uuid4()),
            artifact_version_id=str(uuid4()),
            content_object_id="a" * 64,
            display_name="Synthetic attachment",
            media_type="text/plain",
            size_bytes=1,
        )
        cases = (
            ({"attachments": (attachment,)}, AgentSessionConflict),
            ({"key": "pending-input-synthetic"}, AgentSessionUnavailable),
            ({"key": "routed-turn-synthetic"}, AgentSessionUnavailable),
            ({"key": "scheduled-synthetic"}, AgentSessionUnavailable),
            ({"_routing_attempt_id": str(uuid4())}, AgentSessionBusy),
        )
        with (
            patch.object(
                submission,
                "prepare_text_blocks_content",
                side_effect=AssertionError("object write"),
            ),
            patch.object(
                legacy_submission,
                "prepare_text_blocks_content",
                side_effect=AssertionError("legacy object write"),
            ),
        ):
            for case, error in cases:
                with self.subTest(case=tuple(case)), self.assertRaises(error):
                    self.submit(service, session_id, **case)
        self.assertEqual(service.get_session(session_id=session_id).turns, ())
        self.assertEqual(self.durable_state(), before)
        self.assert_no_model_or_fallback()

    def faulted_provider(self, *, failure, acknowledgements):
        provider = self.provider
        reconstruct = self.reconstruct if failure == "commit" else None

        class FaultedProvider:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as session:
                    if failure == "commit" and not readonly:
                        yield reconstruct(session, acknowledgements)
                    else:
                        yield session
                if failure == "close" and not readonly:
                    acknowledgements.append(1)
                    raise ConversationStorageError("synthetic_sensitive_close_detail")

        return FaultedProvider()

    def test_cancel_receipt_cannot_replay_another_turn_in_the_same_conversation(self):
        self.prepare()
        service = self.service()
        session_id = self.create(service)
        first = self.submit(service, session_id)
        cancellation = dict(
            session_id=session_id,
            turn_id=first.turn_id,
            command_origin="local.http",
            authority_scope=worker.AUTHORITY,
            idempotency_key="cancel-first",
        )
        initial = service.cancel_turn(**cancellation)
        self.assertEqual(initial.turn.state, "cancelled")
        duplicate = service.cancel_turn(**cancellation)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, first.turn_id)
        second = self.submit(service, session_id, key="second")
        receipt_scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_CANCEL_COMMAND,
            command_origin="local.http",
            authority_scope=worker.AUTHORITY,
            profile_namespace=AGENT_SESSION_CANCELLATION_PROFILE_NAMESPACE,
        )
        with self.provider.session() as session, session.transaction():
            original = session.idempotency.get(scope=receipt_scope, idempotency_key="cancel-first")
            marker = "%s" if hasattr(self, "destination") else "?"
            changed = session._connection.execute(
                f"""UPDATE command_idempotency SET invocation_id = {marker}
                    WHERE command_name = {marker} AND authority_scope = {marker}
                    AND idempotency_key = {marker}""",
                (
                    second.turn_id,
                    AGENT_SESSION_TURN_CANCEL_COMMAND,
                    worker.AUTHORITY,
                    "cancel-first",
                ),
            )
            self.assertEqual(changed.rowcount, 1)
            corrupt = session.idempotency.get(scope=receipt_scope, idempotency_key="cancel-first")
            self.assertEqual(corrupt.request_digest, original.request_digest)
            self.assertEqual(corrupt.invocation_id, second.turn_id)
        before = self.durable_state()
        with self.assertRaisesRegex(AgentSessionUnavailable, "idempotency record is inconsistent"):
            service.cancel_turn(**cancellation)
        self.assertEqual(self.durable_state(), before)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.idempotency.get(scope=receipt_scope, idempotency_key="cancel-first"),
                corrupt,
            )
        self.assertEqual(
            service.get_turn(session_id=session_id, turn_id=second.turn_id).state, "queued"
        )
        self.assert_no_model_or_fallback()

    def test_falsey_selected_provider_survives_archive_delete_and_reopen(self):
        self.prepare()
        history = self.provider.expected_history

        class FalseyProvider:
            def __init__(self, provider):
                self.provider = replace(provider, expected_history=history)

            def __bool__(self):
                return False

            def __getattr__(self, name):
                return getattr(self.provider, name)

            def session(self, *, readonly=False):
                return self.provider.session(readonly=readonly)

        service = self.service(FalseyProvider(self.provider))
        with (
            patch.object(storage, "select_core_storage", side_effect=AssertionError("fallback")),
            patch.object(
                storage_selection,
                "select_core_storage",
                side_effect=AssertionError("home fallback"),
            ),
        ):
            session_id = self.create(service)
            command = dict(
                session_id=session_id,
                command_origin="local.http",
                authority_scope=worker.AUTHORITY,
            )
            archived = service.archive_session(**command, idempotency_key="archive")
            self.assertTrue(archived.session.archived)
            deleted = service.delete_archived_session(**command, idempotency_key="delete")
            self.assertFalse(deleted.duplicate)
            self.assertFalse(deleted.content_cleanup_pending)
            reopened = self.service(FalseyProvider(self.reopen()))
            self.assertEqual(reopened.list_sessions(include_archived=True), ())
            duplicate = reopened.delete_archived_session(**command, idempotency_key="delete")
            self.assertTrue(duplicate.duplicate)
            self.assertFalse(duplicate.content_cleanup_pending)
        events, _ = self.durable_state()
        self.assertEqual(
            sum(event.event_type == AGENT_SESSION_DELETED_EVENT_TYPE for event in events), 1
        )
        self.assert_no_model_or_fallback()

    def test_submission_receipt_cannot_replay_another_turn_in_the_same_conversation(self):
        self.prepare()
        service = self.service()
        session_id = self.create(service)
        first = self.submit(service, session_id)
        service.cancel_turn(
            session_id=session_id,
            turn_id=first.turn_id,
            command_origin="local.http",
            authority_scope=worker.AUTHORITY,
            idempotency_key="cancel-first",
        )
        second = self.submit(service, session_id, key="second")
        self.assertEqual(self.submit(service, session_id).turn_id, first.turn_id)
        receipt_scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
            command_origin="local.http",
            authority_scope=worker.AUTHORITY,
            profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
            requested_provider_id=self.preset.agent_provider_id,
        )
        with self.provider.session() as session, session.transaction():
            original = session.idempotency.get(scope=receipt_scope, idempotency_key="submit")
            marker = "%s" if hasattr(self, "destination") else "?"
            changed = session._connection.execute(
                f"""UPDATE command_idempotency SET invocation_id = {marker}
                    WHERE command_name = {marker} AND authority_scope = {marker}
                    AND idempotency_key = {marker}""",
                (second.turn_id, AGENT_SESSION_TURN_SUBMIT_COMMAND, worker.AUTHORITY, "submit"),
            )
            self.assertEqual(changed.rowcount, 1)
            corrupt = session.idempotency.get(scope=receipt_scope, idempotency_key="submit")
            self.assertEqual(corrupt.request_digest, original.request_digest)
            self.assertEqual(corrupt.invocation_id, second.turn_id)
        before = self.durable_state()
        with self.assertRaisesRegex(AgentSessionUnavailable, "receipt is inconsistent"):
            self.submit(service, session_id)
        self.assertEqual(self.durable_state(), before)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.idempotency.get(scope=receipt_scope, idempotency_key="submit"), corrupt
            )
        self.assertEqual(
            service.get_turn(session_id=session_id, turn_id=second.turn_id).state, "queued"
        )
        self.assert_no_model_or_fallback()

    def test_invalid_history_cursor_is_a_conflict_before_storage_access(self):
        class UnreachableProvider:
            def session(self, *, readonly=False):
                raise AssertionError("invalid cursor reached storage")

        service = AgentSessionService(
            app_home=self.home, plugin_source_roots=(), storage_provider=UnreachableProvider()
        )
        for cursor in (True, -1):
            with self.subTest(cursor=cursor), self.assertRaises(AgentSessionConflict):
                service.get_session(session_id=str(uuid4()), after_sequence=cursor)

    def assert_uncertain_claim_recovers_without_redispatch(self, failure):
        self.prepare()
        service = self.service()
        session_id = self.create(service)
        turn = self.submit(service, session_id)
        acknowledgements = []
        service = self.service(
            self.faulted_provider(failure=failure, acknowledgements=acknowledgements)
        )
        generation = new_worker_generation_id()
        with self.assertRaises(AgentSessionOutcomeUnknown) as caught:
            service.claim_next_turn(generation_id=generation)
        self.assertEqual(acknowledgements, [1])
        self.assertNotIn(
            "synthetic_sensitive_", "".join(traceback.format_exception(caught.exception))
        )

        # Independent reopened inspection proves that the native claim committed.
        recovered_service = self.service(self.reopen())
        running = recovered_service.get_turn(session_id=session_id, turn_id=turn.turn_id)
        self.assertEqual(running.state, "running")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            record = session.turns.get(turn.turn_id)
            self.assertEqual(record.claimed_generation_id, generation)
        result = recovered_service.reconcile_interrupted_turns()
        self.assertEqual(result.outcome_unknown_turn_ids, (turn.turn_id,))
        unknown = recovered_service.get_turn(session_id=session_id, turn_id=turn.turn_id)
        self.assertEqual(unknown.state, "outcome_unknown")
        self.assertEqual(unknown.reason_code, "process_generation_lost")
        self.assertEqual(
            recovered_service.reconcile_interrupted_turns().outcome_unknown_turn_ids, ()
        )
        self.assertIsNone(
            recovered_service.claim_next_turn(generation_id=new_worker_generation_id())
        )
        events, _ = self.durable_state()
        self.assertEqual(
            sum(
                event.event_type == AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE
                for event in events
            ),
            1,
        )
        self.assert_no_model_or_fallback()

    def test_native_claim_commit_lost_ack_is_unknown_and_recovery_never_redispatches(self):
        self.assert_uncertain_claim_recovers_without_redispatch("commit")

    def test_provider_close_after_claim_commit_is_unknown_and_recovery_never_redispatches(self):
        self.assert_uncertain_claim_recovers_without_redispatch("close")


class SQLiteSelectedPersonalBoundaryTests(SelectedPersonalBoundaryContract, unittest.TestCase):
    setUp = worker.runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = worker.native.SQLiteConversationStorageTests.reopen

    def faulted_provider(self, *, failure, acknowledgements):
        if failure != "commit":
            return super().faulted_provider(failure=failure, acknowledgements=acknowledgements)
        provider = self.provider

        class FaultedProvider:
            @contextmanager
            def session(self, *, readonly=False):
                if readonly:
                    with provider.session(readonly=True) as session:
                        yield session
                else:
                    with provider.session() as session:
                        execute = session.transactions._execute_owned_transaction

                        def lose_acknowledgement(statement):
                            result = execute(statement)
                            if statement == "COMMIT":
                                acknowledgements.append(1)
                                raise sqlite3.OperationalError("synthetic_sensitive_native_detail")
                            return result

                        # Keep the real connection and its phase authorizer;
                        # lose only the completed native COMMIT's acknowledgement.
                        with patch.object(
                            session.transactions, "_execute_owned_transaction", lose_acknowledgement
                        ):
                            yield session

        return FaultedProvider()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedPersonalBoundaryTests(SelectedPersonalBoundaryContract, unittest.TestCase):
    setUp = worker.native.PostgreSQLConversationStorageTests.setUp
    reopen = worker.native.PostgreSQLConversationStorageTests.reopen

    def reconstruct(self, session, commits):
        import psycopg

        return type(session)(
            _LostCommitAcknowledgement(session._connection, commits, psycopg.OperationalError),
            self.provider.expected_store_id,
            expected_revision=self.provider.expected_revision,
            expected_history=self.provider.expected_history,
        )
