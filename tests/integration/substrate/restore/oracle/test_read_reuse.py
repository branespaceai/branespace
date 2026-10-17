"""Bounded native read reuse preserves admission, lease and failure boundaries."""

from contextlib import ExitStack
from dataclasses import replace
from time import monotonic
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture


def session_identity(connection):
    from branespace.data_layer.oracle.database.statements import row

    value = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SID') AS sid, "
        "SYS_CONTEXT('USERENV','SESSIONID') AS audit_id FROM dual",
    )
    return value["sid"], value["audit_id"]


class OracleReadReuseTests(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.reader = self.provider()

    def read_identity(self, provider=None):
        with (provider or self.reader).session(readonly=True) as session, session.read_snapshot():
            return session_identity(session._connection)

    def test_native_reads_reuse_idle_connection_but_not_released_handles(self):
        import oracledb

        with self.reader.session(readonly=True) as session, session.read_snapshot():
            retained = session._connection
            before = session_identity(retained)
        with self.assertRaises(oracledb.Error):
            retained.cursor()
        self.assertEqual(self.read_identity(), before)
        # A writer retains its existing standalone native connection custody.
        with self.reader.session() as writer:
            self.assertNotEqual(session_identity(writer._connection), before)
        self.assertEqual(self.read_identity(), before)

    def test_active_read_leases_are_separate_and_close_cannot_interrupt_them(self):
        with (
            self.reader.session(readonly=True) as first,
            self.reader.session(readonly=True) as second,
        ):
            self.assertNotEqual(
                session_identity(first._connection), session_identity(second._connection)
            )
            with self.assertRaises(ConversationStorageError):
                self.reader.close()
            with first.read_snapshot():
                first.history.current()
        self.reader.close()
        with self.assertRaises(ConversationStorageError):
            self.read_identity()

    def test_caught_rollback_acknowledgement_loss_discards_the_native_session(self):
        with self.reader.session(readonly=True) as session:
            before = session_identity(session._connection)
            rollback = session.transactions._rollback

            def lose_acknowledgement(**values):
                rollback(**values)
                raise OSError("synthetic lost rollback acknowledgement")

            with (
                patch.object(session.transactions, "_rollback", lose_acknowledgement),
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                session.read_snapshot(),
            ):
                session.history.current()
            self.assertFalse(session._connection.transaction_in_progress)
        self.assertNotEqual(self.read_identity(), before)

    def test_failed_session_lock_release_discards_instead_of_pooling_the_lock(self):
        from branespace.data_layer.oracle.database import locks

        purpose = "synthetic.read-pool-cleanup"
        with self.reader.session(readonly=True) as session:
            before = session_identity(session._connection)
            call = locks._call

            def fail_release(connection, operation, key, mode):
                if operation == "release":
                    raise OSError("synthetic lock release failure")
                return call(connection, operation, key, mode)

            with (
                self.assertRaises(OSError),
                patch.object(locks, "_call", fail_release),
                locks.session_lock(session._connection, self.runtime.namespace, purpose),
            ):
                pass
        with self.reader.session(readonly=True) as session:
            self.assertNotEqual(session_identity(session._connection), before)
            with locks.session_lock(session._connection, self.runtime.namespace, purpose):
                pass

    def test_reused_session_still_requires_current_database_privileges(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute

        self.read_identity()
        with open_connection(self.operator) as connection:
            execute(
                connection, f'REVOKE SELECT ON core_storage_identity FROM "{self.runtime.user}"'
            )
            try:
                with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
                    self.read_identity()
            finally:
                execute(
                    connection, f'GRANT SELECT ON core_storage_identity TO "{self.runtime.user}"'
                )
        self.read_identity()

    def test_changed_credential_does_not_reuse_the_previously_authenticated_session(self):
        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationProofProvider,
        )

        password = [self.runtime.password()]
        original = password[0]
        provider = OracleConversationProofProvider(
            replace(self.runtime, password=lambda: password[0]),
            self.identity.store_id,
            expected_revision=self.revision,
        )
        self.addCleanup(provider.close)
        before = self.read_identity(provider)
        password[0] = "synthetic-invalid-disposable-credential"
        with self.assertRaises(ConversationStorageError):
            self.read_identity(provider)
        password[0] = original
        self.assertNotEqual(self.read_identity(provider), before)

    def test_pool_exhaustion_is_bounded_and_does_not_create_a_fifth_connection(self):
        with ExitStack() as stack:
            sessions = [stack.enter_context(self.reader.session(readonly=True)) for _ in range(4)]
            identities = {session_identity(session._connection) for session in sessions}
            self.assertEqual(len(identities), 4)
            started = monotonic()
            with self.assertRaises(ConversationStorageError):
                self.read_identity()
            self.assertLess(monotonic() - started, 5)
        self.assertIn(self.read_identity(), identities)
