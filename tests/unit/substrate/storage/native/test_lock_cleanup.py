"""Native lock cleanup belongs to its own body, not a caller's error handler."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.mysql.database import locks as mysql
from branespace.data_layer.sqlserver.database import locks as sqlserver
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class SessionLockCleanupTests(unittest.TestCase):
    @contextmanager
    def lock(self, engine, *, lost=False, failed_release=False):
        connection = SimpleNamespace(destination=SimpleNamespace(database="fixture"))
        if engine is mysql:
            replies = [
                {"owner": None, "current": 5},
                {"acquired": 1, "current": 5},
                {"owner": None if lost else 5, "current": 5},
                {"released": 0 if failed_release else 1},
            ]
            with (
                patch.object(engine, "row", side_effect=replies),
                engine.session_lock(connection, "fixture", "initialization") as lease,
            ):
                yield lease
        else:
            states = [{"mode": "NoLock"}, {"mode": "NoLock" if lost else "Exclusive", "session": 5}]
            replies = [{"result": 0, "session": 5}, {"result": -999 if failed_release else 0}]
            with (
                patch.object(engine, "_lock_state", side_effect=states),
                patch.object(engine, "row", side_effect=replies),
                engine.session_lock(connection, "fixture", "initialization") as lease,
            ):
                yield lease

    def test_outer_exception_handler_cannot_suppress_lost_custody_or_failed_release(self):
        for engine in (mysql, sqlserver):
            for failure in ("lost", "failed_release"):
                with self.subTest(engine=engine.__name__, failure=failure):
                    try:
                        raise ValueError("Unrelated caller failure")
                    except ValueError as outer:
                        with (
                            self.assertRaises(CoreStorageUnavailable),
                            self.lock(
                                engine,
                                **{failure: True},
                            ) as lease,
                        ):
                            pass
                        self.assertFalse(hasattr(outer, "__notes__"))
                    self.assertTrue(lease.closed)
                    self.assertTrue(lease.failed)

    def test_real_body_failure_preserves_its_exception_and_records_cleanup_failure(self):
        for engine in (mysql, sqlserver):
            with self.subTest(engine=engine.__name__):
                primary = ValueError("Actual body failure")
                with self.assertRaises(ValueError) as raised, self.lock(engine, lost=True) as lease:
                    raise primary
                self.assertIs(raised.exception, primary)
                self.assertEqual(len(primary.__notes__), 1)
                self.assertIn("cleanup", primary.__notes__[0])
                self.assertTrue(lease.failed)

    def test_successful_cleanup_in_outer_handler_releases_without_poisoning_owner(self):
        for engine in (mysql, sqlserver):
            with self.subTest(engine=engine.__name__):
                try:
                    raise ValueError("Unrelated caller failure")
                except ValueError:
                    with self.lock(engine) as lease:
                        pass
                self.assertTrue(lease.closed)
                self.assertFalse(lease.failed)


class OracleVectorQueryCleanupTests(unittest.TestCase):
    def fixture(self):
        from unittest.mock import Mock

        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        order = []
        native = SimpleNamespace(
            autocommit=False,
            transaction_in_progress=False,
            is_healthy=lambda: order.append("healthy") or True,
        )
        transactions = OracleUnitOfWork(native, readonly=True)
        transactions._vector_query_lock_key = 471
        lease = SimpleNamespace(
            connection=native,
            cleanup_failed=Mock(side_effect=lambda: order.append("failed")),
            discard=Mock(side_effect=lambda: order.append("discarded")),
            mark_reusable=Mock(side_effect=lambda: order.append("reusable")),
        )
        owner = object.__new__(OracleConnectionOwner)
        return owner, lease, transactions, order

    def test_shared_slot_custody_releases_only_after_known_clean_read(self):
        owner, lease, transactions, order = self.fixture()
        with patch(
            "branespace.data_layer.oracle.database.locks._call",
            side_effect=lambda *args: order.append("release") or 0,
        ) as native_lock:
            self.assertTrue(owner.finish(lease, transactions))
        native_lock.assert_called_once_with(lease.connection, "release", 471, 4)
        self.assertEqual(order, ["healthy", "release", "reusable"])
        self.assertIsNone(transactions._vector_query_lock_key)
        lease.cleanup_failed.assert_not_called()

    def test_unsettled_read_keeps_lock_for_physical_disposal(self):
        for uncertain in (False, True):
            with self.subTest(uncertain=uncertain):
                owner, lease, transactions, _ = self.fixture()
                if uncertain:
                    transactions._uncertain = True
                else:
                    transactions._reading = True
                with patch("branespace.data_layer.oracle.database.locks._call") as native_lock:
                    self.assertFalse(owner.finish(lease, transactions))
                native_lock.assert_not_called()
                lease.mark_reusable.assert_not_called()
                self.assertEqual(transactions._vector_query_lock_key, 471)
                (lease.discard if uncertain else lease.cleanup_failed).assert_called_once()

    def test_unconfirmed_release_fences_without_rewriting_completed_body(self):
        for failure in (3, RuntimeError("native release failed")):
            with self.subTest(failure=type(failure).__name__):
                owner, lease, transactions, _ = self.fixture()
                with patch("branespace.data_layer.oracle.database.locks._call") as native_lock:
                    if isinstance(failure, Exception):
                        native_lock.side_effect = failure
                    else:
                        native_lock.return_value = failure
                    self.assertFalse(owner.finish(lease, transactions))
                lease.cleanup_failed.assert_called_once()
                lease.mark_reusable.assert_not_called()
                self.assertEqual(transactions._vector_query_lock_key, 471)
