"""Runtime inventories share one native snapshot and publish only after cleanup."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home


class RuntimeCatalogContract:
    concurrent_commit_before_read = True

    def selected_provider(self):
        provider = self.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        return replace(provider, expected_history=history)

    def install(self, provider, count=3):
        with provider.session() as session, session.transaction():
            for index in range(count):
                session.lifecycle.install(
                    plugin_id=f"fixture.catalog.p{index}",
                    name=f"Catalog {index}",
                    version="0.1.0",
                    source_root="/inert",
                    manifest_path=f"/inert/{index}/plugin.json",
                )

    def test_commit_between_queries_cannot_split_the_catalog_snapshot(self):
        from branespace.data_layer.common.authorization_journal.catalog import read

        provider = self.selected_provider()
        original = read._activation_rows
        started, writes = Event(), []

        def install():
            started.set()
            self.install(provider, count=1)

        def after_admission(*args, **kwargs):
            writes.append(writer.submit(install))
            self.assertTrue(started.wait(15))
            if self.concurrent_commit_before_read:
                writes[-1].result(timeout=15)
            yield from original(*args, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as writer:
            with patch.object(read, "_activation_rows", after_admission):
                self.assertEqual(provider.runtime_catalog_facts().activations, ())
            writes[0].result(timeout=15)
        self.assertEqual(len(provider.runtime_catalog_facts().activations), 1)

    def test_interrupted_payload_read_withholds_facts_and_allows_a_fresh_acquisition(self):
        from branespace.data_layer.common.authorization_journal.catalog import read

        provider = self.selected_provider()
        self.install(provider)
        original = read._activation_rows

        class InterruptedRead(RuntimeError):
            pass

        def interrupted(*args, **kwargs):
            with closing(original(*args, **kwargs)) as rows:
                yield next(rows)
                raise InterruptedRead

        with (
            patch.object(read, "_activation_rows", interrupted),
            self.assertRaises(InterruptedRead),
        ):
            provider.runtime_catalog_facts()
        self.assertEqual(len(provider.runtime_catalog_facts().activations), 3)


class SQLiteRuntimeCatalogTests(RuntimeCatalogContract, TestCase):
    # The required DELETE journal permits the writer to commit after reader cleanup.
    concurrent_commit_before_read = False

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.selected = self.enterContext(select_core_storage(initialized_home(root)))

    def provider(self):
        return self.selected.conversation_storage()

    def test_configuration_facet_uses_the_same_captured_selection(self):
        self.install(self.provider())
        self.assertEqual(
            self.selected.plugin_configuration_storage().runtime_catalog_facts(),
            self.provider().runtime_catalog_facts(),
        )


class PostgreSQLRuntimeCatalogTests(RuntimeCatalogContract, PostgreSQLRestoreFixture):
    pass


class MySQLRuntimeCatalogTests(RuntimeCatalogContract, MySQLRestoreFixture):
    def test_maintenance_generation_change_withholds_closed_read(self):
        from branespace.data_layer.mysql.transactions import fixed_reads

        provider = self.selected_provider()
        original = fixed_reads._profile_observation
        observations = []

        def changed_after_cleanup(connection):
            head, context = original(connection)
            observations.append(head)
            return (
                (head | {"revision": head["revision"] + 1}, context)
                if len(observations) == 2
                else (head, context)
            )

        with (
            patch.object(fixed_reads, "_profile_observation", changed_after_cleanup),
            self.assertRaises(TransactionScopeError),
        ):
            provider.runtime_catalog_facts()
        self.assertEqual(len(observations), 2)
        self.assertEqual(provider.runtime_catalog_facts().activations, ())


class OracleRuntimeCatalogTests(RuntimeCatalogContract, OracleRestoreFixture):
    pass


class SQLServerRuntimeCatalogTests(RuntimeCatalogContract, SQLServerRestoreFixture):
    pass
