"""Catalog settlement cannot own the writer while awaiting catalog authority."""

from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread, current_thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.services.governance.connections.catalog import discovery, runtime_observation
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork


class _ObservedAuthorityLock:
    def __init__(self):
        self.lock = RLock()
        self.catalog_waiting = Event()

    def __enter__(self):
        if current_thread().name == "catalog-settlement":
            self.catalog_waiting.set()
        self.lock.acquire()
        return self

    def __exit__(self, *error):
        self.lock.release()


class CatalogWriteLockingTests(TestCase):
    def test_grant_writer_can_finish_while_catalog_waits_for_authority(self):
        # Grant/revoke and client-selection commands hold this same authority
        # lock before joining the per-database writer queue. Use real SQLite
        # transactions; only journal facts and external runtime checks are stubs.
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.sqlite3"
            path.touch()
            with closing(connect_existing_database(path)) as database:
                database.execute("CREATE TABLE ordering (value TEXT)")
            lock = _ObservedAuthorityLock()
            owner = object.__new__(discovery.RemoteCatalogDiscovery)
            owner._mounted = SimpleNamespace(
                loading_result=SimpleNamespace(_publication_metadata=None)
            )
            owner._authority = SimpleNamespace(_lock=lock, _require_operation_current=Mock())
            journal = SimpleNamespace(record=SimpleNamespace(payload={"operation_id": "op"}))
            context = SimpleNamespace(
                _record=journal.record,
                _observations=None,
                _require_live=Mock(),
                _requirement=SimpleNamespace(generation=object()),
                _route=object(),
            )
            owner._read = Mock(return_value=journal)
            errors = []

            def store(database, *, transactions):
                def observe(*, scope, expected):
                    transactions.require_active(scope)
                    self.assertIs(expected, journal)
                    database.execute("INSERT INTO ordering VALUES ('catalog')")
                    return journal

                return SimpleNamespace(observe=observe)

            class Provider:
                @contextmanager
                def session(self, *, readonly=False):
                    with closing(connect_existing_database(path)) as database:
                        transactions = SQLiteUnitOfWork(database)
                        yield SimpleNamespace(
                            catalog_operations=store(database, transactions=transactions),
                            transaction=transactions.transaction,
                        )

            owner._provider = Provider()

            def settle():
                try:
                    owner._write("observe", context=context, expected=journal)
                except Exception as error:
                    errors.append(error)

            with (
                patch.object(runtime_observation, "_revalidate_exact_provider_runtime_route"),
            ):
                worker = Thread(target=settle, name="catalog-settlement")
                try:
                    with lock, closing(connect_existing_database(path)) as database:
                        database.execute("PRAGMA busy_timeout = 100")
                        worker.start()
                        self.assertTrue(lock.catalog_waiting.wait(2))
                        with SQLiteUnitOfWork(database).transaction():
                            database.execute("INSERT INTO ordering VALUES ('grant')")
                finally:
                    worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(errors, [])
                owner._read.assert_called_once_with("op")
            with closing(connect_existing_database(path)) as database:
                self.assertEqual(
                    [row[0] for row in database.execute("SELECT value FROM ordering")],
                    ["grant", "catalog"],
                )
