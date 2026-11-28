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
