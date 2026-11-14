"""Oracle connection cleanup, bounded diagnostics and exact installed mutation guards."""

import importlib.util
import re
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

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
            if re.match(r"CREATE TRIGGER \S+ BEFORE INSERT OR UPDATE OR DELETE ON \S+\s+BEGIN\b",
                        source, re.IGNORECASE):
                declaration, body = re.split(r"\s+(?=BEGIN\b)", source, maxsplit=1)
                self.guards.append({
                    "trigger_name": declaration.split()[2].upper(),
                    "table_name": declaration.rsplit(" ON ", 1)[1].upper(),
                    "trigger_body": body,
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

    def test_corpus_head_guards_keep_exact_installed_names_and_targets(self):
        for table in ("EVENT_TYPE_HEADS", "JOB_EVENT_HEADS", "TURN_PROJECTION_CHANGES"):
            guard = next(value for value in self.guards if value["table_name"] == table)
            self.assertEqual(guard["trigger_name"], self.module._trigger(table))
            with self.subTest(table=table), patch.dict(guard, table_name="OTHER_TABLE"):
                self.assertFalse(self.module.change_tracking_eligible(self.connection))

    def test_excess_clock_authority_refuses_eligibility(self):
        self.grants = ({"privilege": "SELECT"}, {"privilege": "UPDATE"})
        self.assertFalse(self.module.change_tracking_eligible(self.connection))

    def test_multiline_upgrade_guard_still_requires_the_complete_program(self):
        guard = next(value for value in self.guards if value["table_name"] == "WORKER_WAKE_STATE")
        original = guard["trigger_body"]
        self.assertIn("\n", original)
        for body in (
            original.replace("revision=revision+1", "revision=revision"),
            original.replace("SQL%ROWCOUNT<>1", "SQL%ROWCOUNT<0"),
            original + " NULL;",
        ):
            with self.subTest(body_changed=True):
                guard["trigger_body"] = body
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


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleDriverDiagnosticsTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleConnectionOwnershipTests.setUp
    borrow = test_oracle_read_reuse.OracleConnectionOwnershipTests.borrow
    unit = test_oracle_read_reuse.OracleConnectionOwnershipTests.unit

    def tearDown(self):
        self.owner.close()

    def driver_error(self, code="ORA-00904"):
        from oracledb.errors import _Error

        detail = _Error(message=code + ": synthetic-private-detail", context="synthetic-context")
        self.assertEqual(detail.full_code, code)
        return self.adapter.oracledb.DatabaseError(detail)

    def assert_conversion(self, caught, original):
        self.assertIs(type(caught.exception), ConversationStorageError)
        self.assertEqual(str(caught.exception), "Oracle storage is unavailable.")
        self.assertIs(caught.exception.__context__, original)
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)

    def direct_connect_failure(self, error):
        self.connect.side_effect = error
        receipt = self.adapter.OracleCleanupReceipt()
        with (
            self.assertRaises(ConversationStorageError) as caught,
            self.adapter.open_connection(self.destination, cleanup_receipt=receipt),
        ):
            self.fail("A failed connection must not yield.")
        self.assert_conversion(caught, error)
        self.assertFalse(receipt.confirmed)
        self.assertEqual(self.opened, [])
        return caught.exception

    def test_actual_driver_metadata_emits_one_code_without_prose_or_traceback(self):
        for code in ("ORA-00904", "DPY-1001", "DPI-1047"):
            with self.subTest(code=code):
                error = self.driver_error(code)
                with self.assertLogs(self.adapter.__name__, level="WARNING") as logs:
                    self.direct_connect_failure(error)
                self.assertEqual(len(logs.records), 1)
                record = logs.records[0]
                self.assertEqual(record.msg, "Oracle storage driver failure: %s")
                self.assertEqual(record.args, (code,))
                self.assertEqual(record.getMessage(), "Oracle storage driver failure: " + code)
                self.assertIs(record.exc_info, False)
                self.assertIsNone(record.exc_text)
                self.assertIsNone(record.stack_info)
                self.assertNotIn("synthetic-private-detail", str(record.__dict__))
                self.assertNotIn("synthetic-context", str(record.__dict__))

    def test_malformed_and_string_subclass_codes_are_not_logged_or_coerced(self):
        class DerivedCode(str):
            def __str__(self):
                raise AssertionError("A code subclass must not be coerced.")

        class CoercibleCode:
            def __str__(self):
                raise AssertionError("Metadata must not be coerced.")

        values = (
            None, 904, True, b"ORA-00904", DerivedCode("ORA-00904"), CoercibleCode(),
            "", "ORA-904", "ORA-000904", "ora-00904", "DPY-10001", "DPI-104",
            "ORA-００９０４", "ORA-00904\n", "ORA-00904: synthetic-private-detail",
            "ORA-00904 DPY-1001", "x" * 10000,
        )
        for value in values:
            with self.subTest(kind=type(value).__name__):
                error = self.adapter.oracledb.DatabaseError(SimpleNamespace(full_code=value))
                with self.assertNoLogs(self.adapter.__name__, level="WARNING"):
                    self.direct_connect_failure(error)

    def test_prose_only_and_missing_metadata_are_not_parsed(self):
        for arguments in ((), ("ORA-00904: synthetic-private-detail",), (904,), ({},)):
            with self.subTest(argument_count=len(arguments)):
                error = self.adapter.oracledb.DatabaseError(*arguments)
                with self.assertNoLogs(self.adapter.__name__, level="WARNING"):
                    self.direct_connect_failure(error)

    def test_dynamic_or_raising_metadata_is_never_invoked(self):
        calls = []

        class RaisingMetadata:
            @property
            def full_code(self):
                calls.append("descriptor")
                raise RuntimeError("synthetic-private-detail")

        class DynamicMetadata:
            def __getattr__(self, name):
                calls.append("dynamic")
                return "ORA-00904"

        for detail in (RaisingMetadata(), DynamicMetadata()):
            with self.subTest(kind=type(detail).__name__):
                error = self.adapter.oracledb.DatabaseError(detail)
                with self.assertNoLogs(self.adapter.__name__, level="WARNING"):
                    self.direct_connect_failure(error)
        self.assertEqual(calls, [])

    def test_metadata_inspection_failure_cannot_replace_conversion(self):
        for failure in (RuntimeError("synthetic"), KeyboardInterrupt(), SystemExit()):
            with self.subTest(kind=type(failure).__name__):
                error = self.driver_error()
                with (
                    patch.object(self.adapter, "getattr_static", side_effect=failure),
                    self.assertNoLogs(self.adapter.__name__, level="WARNING"),
                ):
                    self.direct_connect_failure(error)

    def test_logger_creation_failure_cannot_replace_conversion(self):
        error = self.driver_error()
        with patch.object(self.adapter.logging, "getLogger", side_effect=SystemExit()):
            self.direct_connect_failure(error)

    def test_logger_failure_preserves_direct_body_error_and_acknowledged_cleanup(self):
        for failure in (RuntimeError("synthetic"), KeyboardInterrupt(), SystemExit()):
            with self.subTest(kind=type(failure).__name__):
                error = self.driver_error()
                receipt = self.adapter.OracleCleanupReceipt()
                logger = Mock()
                logger.warning.side_effect = failure
                with (
                    patch.object(self.adapter.logging, "getLogger", return_value=logger),
                    self.assertRaises(ConversationStorageError) as caught,
                    self.adapter.open_connection(self.destination, cleanup_receipt=receipt) as native,
                ):
                    raise error
                self.assert_conversion(caught, error)
                native.close.assert_called_once()
                self.assertTrue(receipt.confirmed)
                logger.warning.assert_called_once_with(
                    "Oracle storage driver failure: %s", "ORA-00904",
                    exc_info=False, stack_info=False,
                )

    def test_direct_preparation_failure_closes_transport_and_logs_once(self):
        error = self.driver_error()
        self.prepare.side_effect = error
        receipt = self.adapter.OracleCleanupReceipt()
        with (
            self.assertLogs(self.adapter.__name__, level="WARNING") as logs,
            self.assertRaises(ConversationStorageError) as caught,
            self.adapter.open_connection(self.destination, cleanup_receipt=receipt),
        ):
            self.fail("A failed preparation must not yield.")
        self.assert_conversion(caught, error)
        self.assertEqual(len(logs.records), 1)
        self.opened[0].close.assert_called_once()
        self.assertTrue(receipt.confirmed)

    def test_retained_transport_failure_logs_once_without_yield_or_cleanup_claim(self):
        error = self.driver_error()
        self.connect.side_effect = error
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with (
            self.assertLogs(self.adapter.__name__, level="WARNING") as logs,
            self.assertRaises(ConversationStorageError) as caught,
            self.borrow(),
        ):
            self.fail("A failed retained transport must not yield.")
        self.assert_conversion(caught, error)
        self.assertEqual(len(logs.records), 1)
        self.assertFalse(self.cleanup.confirmed)
        self.assertEqual(self.opened, [])

    def test_retained_body_failure_and_logger_failure_still_discard_transport(self):
        error = self.driver_error()
        self.cleanup = self.adapter.OracleCleanupReceipt()
        logger = Mock()
        logger.warning.side_effect = KeyboardInterrupt()
        with (
            patch.object(self.adapter.logging, "getLogger", return_value=logger),
            self.assertRaises(ConversationStorageError) as caught,
            self.borrow() as native,
        ):
            self.cleanup.transactions = self.unit(native)
            raw = native.native_for_validation()
            raise error
        self.assert_conversion(caught, error)
        raw.close.assert_called_once()
        self.assertFalse(self.cleanup.confirmed)
        self.assertEqual(self.owner.state().cleanup_failures, 0)
        logger.warning.assert_called_once()

    def test_non_driver_failure_keeps_identity_and_emits_no_driver_code(self):
        error = ValueError("synthetic-private-detail")
        receipt = self.adapter.OracleCleanupReceipt()
        with (
            self.assertNoLogs(self.adapter.__name__, level="WARNING"),
            self.assertRaises(ValueError) as caught,
            self.adapter.open_connection(self.destination, cleanup_receipt=receipt) as native,
        ):
            raise error
        self.assertIs(caught.exception, error)
        native.close.assert_called_once()
        self.assertTrue(receipt.confirmed)
