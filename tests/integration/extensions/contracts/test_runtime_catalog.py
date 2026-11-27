"""Runtime inventories share one native snapshot and publish only after cleanup."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.runtime.loading.storage import (
    runtime_facts_in_snapshot,
    selected_runtime_facts,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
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

    def test_inventory_matches_existing_facts_and_observes_next_mutation(self):
        provider = self.selected_provider()
        self.install(provider)
        with provider.runtime_session(readonly=True) as session, session.read_snapshot():
            expected = runtime_facts_in_snapshot(session)
        self.assertEqual(selected_runtime_facts(provider), expected)
        first = provider.runtime_catalog_facts()
        with provider.session() as session, session.transaction():
            session.lifecycle.update_state(
                plugin_id="fixture.catalog.p1", state=PluginLifecycleState.DISABLED
            )
        latest = provider.runtime_catalog_facts()
        self.assertEqual(len(latest.activations), 3)
        self.assertEqual(latest.history, first.history)
        self.assertTrue(
            all(
                item.lifecycle.state is PluginLifecycleState.INSTALLED for item in first.activations
            )
        )
        changed = next(
            item for item in latest.activations if item.lifecycle.plugin_id == "fixture.catalog.p1"
        )
        self.assertIs(changed.lifecycle.state, PluginLifecycleState.DISABLED)

    def test_foreign_history_or_participant_cannot_publish_inventory(self):
        provider = self.selected_provider()
        history = provider.expected_history
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        with self.assertRaises((CoreStorageUnavailable, TransactionScopeError, ValueError)):
            provider.runtime_catalog_facts(expected_history=foreign)
        original = type(provider).phase_session

        @contextmanager
        def mixed(current, **kwargs):
            with (
                original(current, **kwargs) as owner,
                patch.object(owner._session.lifecycle, "_connection", object()),
            ):
                yield owner

        with (
            patch.object(type(provider), "phase_session", mixed),
            self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
        ):
            provider.runtime_catalog_facts()
        self.assertEqual(provider.runtime_catalog_facts().activations, ())

    def test_unconfirmed_cleanup_withholds_inventory(self):
        provider = self.selected_provider()
        self.install(provider)
        original = type(provider).phase_session

        @contextmanager
        def unconfirmed(current, **kwargs):
            with original(current, **kwargs) as owner:
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(type(provider), "phase_session", unconfirmed),
            self.assertRaises(CoreStorageUnavailable),
        ):
            provider.runtime_catalog_facts()
        self.assertEqual(len(provider.runtime_catalog_facts().activations), 3)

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

    def test_initial_selected_revision_and_complete_inventory_across_fetch_batches(self):
        provider = self.provider()
        self.assertIsNone(provider.expected_history)
        self.assertIsNotNone(provider.expected_revision)
        self.install(provider, 257)
        with patch.object(type(provider), "session", side_effect=AssertionError("generic session")):
            facts = provider.runtime_catalog_facts()
        self.assertEqual(
            {item.lifecycle.plugin_id for item in facts.activations},
            {f"fixture.catalog.p{index}" for index in range(257)},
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
