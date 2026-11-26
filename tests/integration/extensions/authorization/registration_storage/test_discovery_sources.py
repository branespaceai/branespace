"""Mounted discovery input joins share the selected source and client history."""

import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.ceremony.review import OAuthDiscoveryOptions
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    inspect_oauth_discovery_source,
    resolve_oauth_discovery_source,
)
from branespace.app.services.governance.authorizations.registration.observation import (
    _observe_oauth_sources,
)
from branespace.app.services.governance.authorizations.registration.sources import (
    OAuthSourceUnavailable,
    resolve_oauth_source_registration,
)
from branespace.app.services.governance.connections import update_connection
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    REVIEW,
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

    def test_selected_client_joins_current_metadata_options_in_one_read_snapshot(self):
        selection = self.select()
        inputs = self.inputs()
        self.assertEqual(inputs.selection, selection)
        self.assertEqual(
            inputs.registration.payload["registration_id"], selection.payload["registration_id"]
        )
        self.assertEqual(len(inputs.adapter_options), 1)
        self.assertIs(inputs.adapter_options[0], self.runtime.authorization_metadata_adapters[0])
        self.assertEqual(self.inputs(), inputs)
        options = OAuthDiscoveryOptions.prepare(inputs, None)
        self.assertEqual(options.snapshot["registration_selection_digest"], selection.digest)
        self.assertEqual(len(options.snapshot["options"]), 1)
        review = options.choose(options.snapshot["options"][0]["option_id"])
        self.assertEqual(review.approval.payload["state"], "prepared")

    def test_available_registration_never_becomes_an_implicit_selection(self):
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inputs()

    def test_source_join_reads_only_its_exact_candidate_activation_set(self):
        selected = self.select()
        with self.reopen().session(readonly=True) as session:
            reader = getattr(type(session.lifecycle), "observed_activation_facts", None)
            code = (reader or type(session.lifecycle).current_activation_facts).__code__
        expected = tuple(
            sorted(
                {
                    candidate.plugin_id
                    for candidate in discover_activation_manifest_candidates(
                        discover_source_plugins(self.roots)
                    )
                }
            )
        )
        selectors = []

        def observe(frame, event, _):
            if (
                event == "call"
                and frame.f_code is code
                and frame.f_back.f_code.co_name == "_observe_oauth_sources"
            ):
                selectors.append(frame.f_locals["plugin_ids"])

        self.assertIsNone(sys.getprofile())
        sys.setprofile(observe)
        try:
            self.assertEqual(self.inputs().selection, selected)
        finally:
            sys.setprofile(None)
        self.assertEqual(selectors, [expected])
        self.assertGreater(len(expected), 0)

    def test_optional_current_pair_reader_has_ordinary_provider_fallback(self):
        selection = self.select()
        with self.reopen().session(readonly=True) as session:
            store_type = type(
                session.registration_selection_store(require_choice_current=self.deny_admission)
            )
        with patch.object(store_type, "get_current_with_registration", None):
            inputs = self.inputs()
        self.assertEqual(inputs.selection, selection)
        self.assertEqual(
            inputs.registration.payload["registration_id"], selection.payload["registration_id"]
        )

    def test_one_source_observation_accepts_iterable_roots_without_second_consumption(self):
        expected = self.select()
        with patch(
            "branespace.app.services.governance.authorizations.registration.observation.discover_source_plugins",
            wraps=discover_source_plugins,
        ) as discovery:
            self.assertEqual(self.inputs(roots=iter(self.roots)).selection, expected)
        self.assertEqual(discovery.call_count, 1)

    def test_missing_duplicated_or_substituted_adapter_is_not_an_option(self):
        self.select()
        facet = self.runtime.authorization_metadata_adapters[0]
        for candidates in (
            (),
            (facet, facet),
            (replace(facet, runtime_artifact_revision="sha256:" + "f" * 64),),
        ):
            with (
                self.subTest(count=len(candidates)),
                self.assertRaises(OAuthDiscoverySourceUnavailable),
            ):
                self.inputs(
                    runtime=replace(self.runtime, authorization_metadata_adapters=candidates)
                )

    def test_connection_revision_change_requires_an_explicit_new_client_choice(self):
        before = self.select()
        update_connection(
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Changed after choice",
            settings={"endpoint": "https://mcp.example/mcp"},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inputs()
        after = self.select()
        self.assertNotEqual(after, before)
        self.assertEqual(self.inputs().selection, after)

    def test_operator_registration_replacement_requires_explicit_reselection(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=True):
            commands.register_from_controlling_terminal(**arguments)
        before = self.select(query=query)
        self.assertEqual(self.inputs(query=query).selection, before)
        with patch(REVIEW, return_value=True):
            replacement = commands.register_from_controlling_terminal(
                **(arguments | {"fields": arguments["fields"] | {"client_id": "changed-client"}})
            )
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inputs(query=query)
        after = self.select(query=query)
        self.assertEqual(self.inputs(query=query).registration, replacement)
        self.assertNotEqual(after, before)

    def clear_choice(self, selection, *, written=None):
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_selection_store(require_choice_current=self.deny_admission)
            store.clear(scope=scope, expected=store.get_slot(selection.payload["slot_digest"]))
            if written is not None:
                written.set()

    def test_borrowed_runtime_inputs_reread_selection_and_do_not_retain_authority(self):
        selection = self.select()
        self.assertEqual(self.inputs(borrowed=True).selection, selection)
        self.clear_choice(selection)
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inputs(borrowed=True)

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

    def test_observation_from_another_session_is_not_an_authority_shortcut(self):
        self.select()
        with (
            self.provider.session(readonly=True) as first,
            first.read_snapshot(),
            self.provider.session(readonly=True) as second,
            second.read_snapshot(),
        ):
            observation = _observe_oauth_sources(
                home=self.home, plugin_source_roots=self.roots, storage_session=first
            )
            with self.assertRaises(OAuthSourceUnavailable):
                resolve_oauth_source_registration(
                    storage_session=second, _source_observation=observation, **self.arguments()
                )

    def test_writer_join_rejects_forged_expired_foreign_and_ambiguous_participants(self):
        self.select()
        with self.provider.session() as session:
            with session.transaction() as scope:
                result = resolve_oauth_discovery_source(
                    storage_session=session, scope=scope, **self.arguments()
                )
                self.assertEqual(result.selection, self.inputs().selection)
                with self.assertRaises(TransactionScopeError):
                    resolve_oauth_discovery_source(
                        storage_session=session, scope=TransactionScope(), **self.arguments()
                    )
                with (
                    self.provider.session(readonly=True) as other,
                    other.read_snapshot(),
                    self.assertRaises(TransactionScopeError),
                ):
                    resolve_oauth_discovery_source(
                        storage_session=other, scope=scope, **self.arguments()
                    )
                with self.assertRaises(OAuthDiscoverySourceUnavailable):
                    resolve_oauth_discovery_source(
                        storage_session=session, database=object(), scope=scope, **self.arguments()
                    )
            with self.assertRaises(TransactionScopeError):
                resolve_oauth_discovery_source(
                    storage_session=session, scope=scope, **self.arguments()
                )

    def test_missing_runtime_history_cannot_authorize_selected_source_joins(self):
        self.select()
        metadata = self.runtime._publication_metadata
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.inputs(
                runtime=replace(self.runtime, _publication_metadata=replace(metadata, history=None))
            )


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
