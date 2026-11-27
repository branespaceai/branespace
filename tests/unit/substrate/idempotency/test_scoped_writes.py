"""A receipt writer acknowledges its own changes, never preceding raw DML."""

import tempfile
import unittest
from types import SimpleNamespace

from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    NOW,
    command_scope,
    digest_for,
    initialize_home,
)


class ScopedReceiptWriteTests(unittest.TestCase):
    def setUp(self):
        home = initialize_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.connection = connect_database(database_path(home))
        self.addCleanup(self.connection.close)
        self.scope = object()
        self.transactions = SimpleNamespace(
            _scope=self.scope, _storage_phase=None, _connection=self.connection
        )
        session = SimpleNamespace(transactions=self.transactions, _connection=self.connection)
        self.phase = StorageObservationPhase(
            session=session,
            scope=self.scope,
            observation=None,
            observe=lambda: self.connection.total_changes,
            active=lambda: True,
        )
        self.transactions._storage_phase = self.phase
        self.transactions.accept_phase_owned_writes = self.phase.accept_owned_writes
        self.addCleanup(self.phase.close)
        self.registry = SQLiteCommandIdempotencyRegistry(self.connection, self.transactions)
        self.key = command_scope()

    def reserve(self, name="request-one"):
        return self.registry.reserve(
            scope=self.key,
            idempotency_key=name,
            request_digest=digest_for(self.key, value=1),
            selected_provider_id=None,
            invocation_id=None,
            now=NOW,
            expires_at=EXPIRES_AT,
        )

    def test_reserve_duplicate_and_completion_stay_in_the_original_owner(self):
        reserved = self.reserve()
        self.assertIs(reserved.state, CommandIdempotencyReservationState.RESERVED)
        self.assertIs(
            self.reserve().state, CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
        )
        self.registry.complete(
            expected_reservation=reserved.record,
            scope=self.key,
            idempotency_key="request-one",
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            now=NOW,
        )
        self.assertIs(self.reserve().state, CommandIdempotencyReservationState.DUPLICATE_COMPLETED)
        self.phase.finish()

    def test_prior_raw_changes_cannot_be_laundered_through_a_receipt(self):
        self.reserve()
        self.connection.execute("UPDATE command_idempotency SET updated_at=updated_at")
        with self.assertRaises(TransactionScopeError):
            self.reserve("request-two")
        self.assertIsNone(self.registry.get(scope=self.key, idempotency_key="request-two"))
