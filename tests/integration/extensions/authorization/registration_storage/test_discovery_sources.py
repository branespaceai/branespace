"""Mounted discovery input joins share the selected source and client history."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    inspect_oauth_discovery_source,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


class DiscoverySourceContract(SelectionFixture):
    def arguments(self, *, query=None, runtime=None, roots=None):
        query = self.query if query is None else query
        return dict(
            home=self.home,
            plugin_source_roots=self.roots if roots is None else roots,
            runtime=self.runtime if runtime is None else runtime,
            source_id=query["source_id"],
            revision=query["expected_source_revision"],
            callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
            connection_id=query.get("connection_id"),
            consumer_class=query.get("consumer_class", "remote_mcp"),
        )

    def inputs(self, *, query=None, runtime=None, borrowed=False, roots=None):
        with self.mounted.open_operation_scope() as runtime_scope:

            def read():
                source_inputs = (
                    _borrow_published_runtime_sources(
                        home=self.home,
                        plugin_source_roots=self.roots,
                        runtime=self.runtime,
                        mounted_runtime=self.mounted,
                    )
                    if borrowed
                    else nullcontext(None)
                )
                with (
                    source_inputs as cached,
                    self.reopen().session(readonly=True) as session,
                    session.read_snapshot(),
                ):
                    return inspect_oauth_discovery_source(
                        storage_session=session,
                        _source_inputs=cached,
                        **self.arguments(query=query, runtime=runtime, roots=roots),
                    )

            return runtime_scope._run_while_active(read)

    def clear_choice(self, selection, *, written=None):
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_selection_store(require_choice_current=self.deny_admission)
            store.clear(scope=scope, expected=store.get_slot(selection.payload["slot_digest"]))
            if written is not None:
                written.set()

    def test_join_keeps_one_snapshot_during_independent_choice_clear(self):
        selection = self.select()
        written = Event()
        with self.mounted.open_operation_scope() as runtime_scope:

            def read():
                with (
                    ThreadPoolExecutor(max_workers=1) as worker,
                    self.reopen().session(readonly=True) as session,
                    session.read_snapshot(),
                ):
                    before = inspect_oauth_discovery_source(
                        storage_session=session, **self.arguments()
                    )
                    cleared = worker.submit(self.clear_choice, selection, written=written)
                    self.assertTrue(written.wait(5))
                    self.assertEqual(
                        inspect_oauth_discovery_source(storage_session=session, **self.arguments()),
                        before,
                    )
                cleared.result(timeout=8)

            runtime_scope._run_while_active(read)
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inputs()


class SQLiteDiscoverySourceTests(DiscoverySourceContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLDiscoverySourceTests(DiscoverySourceContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class SQLiteTypedDiscoverySourceTests(
    DiscoverySourceContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = TypedSelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLTypedDiscoverySourceTests(
    DiscoverySourceContract, TypedSelectionFixture, unittest.TestCase
):
    setUp = TypedSelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
