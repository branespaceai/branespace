"""Command-receipt contract over independently composed real storage providers."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    CommandIdempotencyOutcomeUnknown,
    complete_command_idempotency,
    fail_command_idempotency,
    read_command_idempotency,
    reserve_command_idempotency,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.substrate.persistence import test_conversation_storage as persistence
from tests.integration.substrate.persistence import test_runtime_storage as runtime
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    LATER,
    NOW,
    command_scope,
    digest_for,
)


class LostCloseAcknowledgement:
    def __init__(self, provider):
        self.provider = provider

    @contextmanager
    def session(self, *, readonly=False):
        with self.provider.session(readonly=readonly) as session:
            yield session
        raise ConversationStorageError("synthetic acknowledgement failure")


class SelectedReceiptContract:
    def reserve(self, *, provider=None, key="receipt", value=1, history=None):
        scope = command_scope()
        return reserve_command_idempotency(
            storage_provider=self.provider if provider is None else provider,
            scope=scope,
            idempotency_key=key,
            request_digest=digest_for(scope, value=value),
            selected_provider_id="example.provider",
            invocation_id="example.invocation",
            now=NOW,
            expires_at=EXPIRES_AT,
            expected_history=history,
        )

    def read(self, *, key="receipt", history=None):
        return read_command_idempotency(
            storage_provider=self.reopen(),
            scope=command_scope(),
            idempotency_key=key,
            expected_history=history,
        )

    def terminalize(self, record, *, provider=None, failed=False, history=None):
        command = fail_command_idempotency if failed else complete_command_idempotency
        return command(
            storage_provider=self.provider if provider is None else provider,
            expected_reservation=record,
            scope=record.scope,
            idempotency_key=record.idempotency_key,
            selected_provider_id=record.selected_provider_id,
            invocation_id=record.invocation_id,
            trace_event_id=None,
            trace_event_sequence=None,
            now=LATER,
            expected_history=history,
            **({"failure_category": "test", "failure_reason": "denied"} if failed else {}),
        )

    def test_reservation_terminalization_and_replay_survive_reconstruction(self):
        for failed in (False, True):
            key = str(failed)
            first = self.reserve(key=key)
            self.assertEqual(first.state, CommandIdempotencyReservationState.RESERVED)
            self.assertEqual(self.read(key=key), first.record)
            duplicate = self.reserve(provider=self.reopen(), key=key)
            self.assertEqual(
                duplicate.state, CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
            )
            terminal = self.terminalize(first.record, provider=self.reopen(), failed=failed)
            self.assertEqual(self.read(key=key), terminal)
            expected = (
                CommandIdempotencyRecordState.FAILED
                if failed
                else CommandIdempotencyRecordState.COMPLETED
            )
            self.assertEqual(terminal.state, expected)
            with self.assertRaises(CommandIdempotencyCommandError):
                self.terminalize(first.record, failed=not failed)
            self.assertEqual(self.read(key=key), terminal)

    def test_changed_request_conflicts_without_overwriting_reservation(self):
        first = self.reserve()
        conflict = self.reserve(provider=self.reopen(), value=2)
        self.assertEqual(conflict.state, CommandIdempotencyReservationState.CONFLICT)
        self.assertEqual(self.read(), first.record)

    def test_concurrent_reservations_admit_one_owner(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.reserve(provider=self.reopen()), range(4)))
        self.assertEqual(
            sum(item.state is CommandIdempotencyReservationState.RESERVED for item in results), 1
        )
        self.assertTrue(all(item.record == self.read() for item in results))

    def test_lost_close_acknowledgement_preserves_durable_unknown_outcomes(self):
        uncertain = LostCloseAcknowledgement(self.provider)
        with self.assertRaises(CommandIdempotencyOutcomeUnknown):
            self.reserve(provider=uncertain)
        record = self.read()
        self.assertEqual(record.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertEqual(
            self.reserve().state, CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
        )
        with self.assertRaises(CommandIdempotencyOutcomeUnknown):
            self.terminalize(record, provider=uncertain)
        self.assertEqual(self.read().state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(
            self.reserve().state, CommandIdempotencyReservationState.DUPLICATE_COMPLETED
        )

    def test_foreign_history_cannot_read_reserve_or_finalize(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        record = self.reserve(history=history).record
        for operation in (
            lambda: self.read(history=foreign),
            lambda: self.reserve(key="foreign", history=foreign),
            lambda: self.terminalize(record, history=foreign),
            lambda: self.terminalize(record, failed=True, history=foreign),
        ):
            with self.assertRaises(CommandIdempotencyCommandError):
                operation()
        self.assertIsNone(self.read(key="foreign"))
        self.assertEqual(self.read(history=history), record)


class SQLiteSelectedReceiptTests(SelectedReceiptContract, unittest.TestCase):
    setUp = runtime.SQLiteRuntimeStorageTests.setUp
    reopen = persistence.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedReceiptTests(SelectedReceiptContract, unittest.TestCase):
    def setUp(self):
        persistence.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)

    reopen = persistence.PostgreSQLConversationStorageTests.reopen
