"""Installed Oracle mutation guards must qualify without weakening their exact body."""

import importlib.util
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from . import test_oracle_read_reuse


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleStandaloneCleanupTests(unittest.TestCase):
    def test_standalone_recovery_cleanup_uses_only_its_operation_exception(self):
        from branespace.data_layer.oracle.database import connection
        from tests.unit.substrate.storage.resources.fixture import (
            assert_standalone_recovery_cleanup,
        )

        destination = connection.OracleDestination(
            "127.0.0.1", 1521, "synthetic", "BRANE_RUNTIME", "BRANE_OWNER",
            password=lambda: "synthetic", local_tcp=True,
        )

        @contextmanager
        def open_session(close_error):
            native = Mock()
            native.close.side_effect = close_error
            receipt = connection.OracleCleanupReceipt()
            with (
                patch.object(connection.oracledb, "connect", return_value=native),
                patch.object(connection, "_prepare_connection"),
                connection.open_connection(destination, cleanup_receipt=receipt),
            ):
                yield receipt, native.close

        assert_standalone_recovery_cleanup(self, open_session, connection.__name__)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleMutationProfileTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.database import change_tracking, migrations

        self.module = change_tracking
        self.connection = object()
        self.grants = ({"privilege": "SELECT"},)
        self.guards = []
        for migration in migrations.load_migrations():
            source = migration.source
            if source.startswith("CREATE TRIGGER ORACLE_CHANGED_"):
                declaration, body = source.split(" BEGIN", 1)
                self.guards.append({
                    "trigger_name": declaration.split()[2],
                    "table_name": declaration.rsplit(" ON ", 1)[1].upper(),
                    "trigger_body": "BEGIN" + body,
                })
        self.enterContext(patch.object(
            self.module, "row", return_value={"principal": "RUNTIME", "namespace": "OWNER"}
        ))

        def rows(connection, statement, parameters=None):
            self.assertIs(connection, self.connection)
            if statement == "SELECT privilege FROM session_privs":
                return ({"privilege": "CREATE SESSION"},)
            if "FROM all_tab_privs" in statement:
                return self.grants
            self.assertIn("FROM all_triggers", statement)
            return self.guards

        self.enterContext(patch.object(self.module, "rows", side_effect=rows))

    def test_every_installed_core_clock_guard_is_recognized(self):
        self.assertGreaterEqual(
            {value["table_name"] for value in self.guards},
            self.module._SUBSTRATE_TABLES - {"ORACLE_STORAGE_CHANGES"},
        )
        self.assertTrue(self.module.change_tracking_eligible(self.connection))

    def test_changed_guard_body_or_missing_guard_refuses_eligibility(self):
        guard = next(value for value in self.guards if value["table_name"] == "EVENTS")
        original = guard["trigger_body"]
        for body in (
            original.replace("revision=revision+1", "revision=revision"),
            original.replace("SQL%ROWCOUNT<>1", "SQL%ROWCOUNT<0"),
            original + " NULL;",
        ):
            with self.subTest(body_changed=True):
                guard["trigger_body"] = body
                self.assertFalse(self.module.change_tracking_eligible(self.connection))
        self.guards.remove(guard)
        self.assertFalse(self.module.change_tracking_eligible(self.connection))

    def test_excess_clock_authority_refuses_eligibility(self):
        self.grants = ({"privilege": "SELECT"}, {"privilege": "UPDATE"})
        self.assertFalse(self.module.change_tracking_eligible(self.connection))


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleDiscardCleanupTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleConnectionOwnershipTests.setUp
    borrow = test_oracle_read_reuse.OracleConnectionOwnershipTests.borrow
    unit = test_oracle_read_reuse.OracleConnectionOwnershipTests.unit
    clean_call = test_oracle_read_reuse.OracleConnectionOwnershipTests.clean_call

    def test_provider_factories_withhold_failed_native_cleanup_and_preserve_body(self):
        from contextlib import suppress
        from uuid import uuid4

        from branespace.data_layer.oracle.agents.composition import provider as composition
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageUnavailable,
            CoreStoreIdentity,
        )
        from tests.unit.substrate.storage.resources.fixture import assert_provider_cleanup_boundary

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)

        @contextmanager
        def open_session(entry, readonly):
            resources = self.adapter.OracleConnectionOwner(self.destination)
            provider = composition.OracleConversationProofProvider(
                self.destination, identity.store_id, expected_history=history,
                connection_owner=resources,
            )
            try:
                with (
                    patch.object(composition, "require_current_session_admission", return_value=history),
                    getattr(provider, entry)(readonly=readonly) as yielded,
                ):
                    session = getattr(yielded, "_session", yielded)
                    native = self.opened[-1]

                    def fail_close():
                        native.close.side_effect = OSError("native close failed")
                        native.createlob = Mock(return_value=object())
                        session._connection.createlob("fixture", "fixture")

                    yield session, fail_close
            finally:
                with suppress(CoreStorageUnavailable):
                    resources.close()

        assert_provider_cleanup_boundary(self, open_session)

    def _discarded_read(self, *, close_error=False, uncertain=False):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        self.owner._structural_profile = ("previous-profile",)
        with self.borrow() as connection:
            native = connection.native_for_validation()
            native.createlob = Mock(return_value=object())
            if close_error:
                native.close.side_effect = OSError("synthetic close failure")
            transactions = self.unit(connection)
            transactions._uncertain = uncertain
            transactions._structural_profile_candidate = ("candidate-profile",)
            self.cleanup.transactions = transactions
            connection.createlob("synthetic-type", "synthetic-content")
        return native

    def test_settled_discard_requires_native_close_and_does_not_publish_profile(self):
        native = self._discarded_read()
        self.assertTrue(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertIsNone(self.owner._structural_profile)
        self.assertEqual(self.owner.state().idle, 0)
        self.assertIsNot(self.clean_call(), native)
        self.owner.close()

    def test_failed_discard_close_withholds_cleanup_and_fences_owner(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self._discarded_read(close_error=True)
        self.assertFalse(self.cleanup.confirmed)
        self.assertIsNone(self.owner._structural_profile)
        self.assertGreater(self.owner.state().cleanup_failures, 0)
        with self.assertRaises(CoreStorageUnavailable):
            self.clean_call()
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_uncertain_transaction_is_not_attested_by_successful_close(self):
        native = self._discarded_read(uncertain=True)
        self.assertFalse(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertIsNone(self.owner._structural_profile)
        self.owner.close()

    def test_handled_outer_error_does_not_invalidate_a_successful_new_borrow(self):
        try:
            raise LookupError("previous operation was denied")
        except LookupError:
            native = self.clean_call()
            native.close.assert_not_called()
            self.assertIs(self._discarded_read(), native)
            self.assertTrue(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertEqual(self.owner.state().idle, 0)
        self.owner.close()

    def test_borrower_failure_inside_a_handled_outer_error_stays_unconfirmed(self):
        try:
            raise LookupError("previous operation was denied")
        except LookupError:
            self.cleanup = self.adapter.OracleCleanupReceipt()
            with self.assertRaisesRegex(ValueError, "borrower failed"), self.borrow() as connection:
                self.cleanup.transactions = self.unit(connection)
                native = connection.native_for_validation()
                raise ValueError("borrower failed") from None
        self.assertFalse(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertEqual(self.owner.state().idle, 0)
        self.owner.close()
