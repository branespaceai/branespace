"""Real activated source/registration/selection joins before any discovery effect."""

from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    inspect_oauth_discovery_source,
    resolve_oauth_discovery_source,
)
from branespace.app.services.governance.connections import update_connection
from branespace.data_layer.common.authorization_journal.source.inputs import CurrentSourceInputs
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import ConnectionStatus
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_STEWARD_PLUGIN_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.resource_bindings import (
    OAuthEndpointProjection,
    OAuthResourceEndpointBinding,
    OAuthResourceIndicator,
)
from tests.integration.extensions.authorization.registration import (
    test_source_setup as setup_fixture,
)
from tests.support.connections.fixtures import last_event_sequence
from tests.support.connections.sqlite_contention import pending_commit
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider


class OAuthDiscoverySourceTests(unittest.TestCase):
    def supplied_inputs(self):
        source, registration, selection, *_ = self.selected()
        discovery = discover_source_plugins(self.roots)
        borrowed = discovery, discover_activation_manifest_candidates(discovery)
        with closing(connect_existing_database(database_path(self.home))) as database:
            session = sqlite_session(database, SQLiteUnitOfWork(database))
            with session.read_snapshot():
                connection, revision = session.connections.get_active_with_event_revision(
                    source.connection_id
                )
                activation = session.lifecycle.current_activation_facts()
                history = session.history.current()
                expected = inspect_oauth_discovery_source(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    runtime=self.runtime,
                    source_id=source.source_brane_id,
                    revision=source.revision,
                    callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                    storage_session=session,
                    _source_inputs=borrowed,
                )

        class PureParticipant:
            def require_observed_history(_, expected_history):
                self.assertEqual(expected_history, history)

            def __getattr__(_, name):
                raise AssertionError("pure source join accessed storage: " + name)

        inputs = CurrentSourceInputs(source, connection, revision, registration, selection)
        return expected, {
            "home": self.home,
            "plugin_source_roots": self.roots,
            "runtime": self.runtime,
            "source_id": source.source_brane_id,
            "revision": source.revision,
            "callback_uri": "http://127.0.0.1:8765/api/v1/oauth/callback",
            "storage_session": PureParticipant(),
            "_source_inputs": borrowed,
            "_current_inputs": inputs,
            "_activation_facts": activation,
        }

    def test_supplied_current_inputs_repeat_exact_join_without_storage_or_source_loading(self):
        expected, args = self.supplied_inputs()
        with (
            patch(
                "branespace.app.services.governance.authorizations.registration.observation."
                "discover_source_plugins",
                side_effect=AssertionError("unexpected discovery"),
            ),
            patch(
                "branespace.app.services.governance.authorizations.registration.observation."
                "discover_activation_manifest_candidates",
                side_effect=AssertionError("unexpected manifest loading"),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("unexpected network")),
        ):
            self.assertEqual(inspect_oauth_discovery_source(**args), expected)

    def test_supplied_current_source_connection_and_choice_changes_are_rejected(self):
        _, args = self.supplied_inputs()
        current = args["_current_inputs"]
        for altered in (
            replace(current, source=replace(current.source, revision=current.source.revision + 1)),
            replace(current, source=replace(current.source, source_brane_id=str(uuid4()))),
            replace(current, source=replace(current.source, state="disabled")),
            replace(current, connection_revision=current.connection_revision + 1),
            replace(current, connection_revision=True),
            replace(
                current,
                connection=replace(
                    current.connection,
                    status=ConnectionStatus.DISABLED,
                    disabled_at=current.connection.updated_at,
                ),
            ),
            replace(current, registration=None),
            replace(current, selection=None),
        ):
            with self.subTest(inputs=altered), self.assertRaises(OAuthDiscoverySourceUnavailable):
                inspect_oauth_discovery_source(**(args | {"_current_inputs": altered}))

    def test_supplied_activation_and_runtime_replacements_do_not_reuse_old_authority(self):
        _, args = self.supplied_inputs()
        adapter = self.runtime.authorization_metadata_adapters[0]
        for altered in (
            {"_activation_facts": ()},
            {"_activation_facts": args["_activation_facts"] * 2},
            {"runtime": replace(self.runtime, authorization_metadata_adapters=())},
            {
                "runtime": replace(
                    self.runtime,
                    authorization_metadata_adapters=(
                        replace(
                            adapter,
                            runtime_artifact_revision="sha256:" + "1" * 64,
                        ),
                    ),
                )
            },
            {"callback_uri": "http://127.0.0.1:8766/api/v1/oauth/callback"},
        ):
            with (
                self.subTest(changed=tuple(altered)),
                self.assertRaises(OAuthDiscoverySourceUnavailable),
            ):
                inspect_oauth_discovery_source(**(args | altered))

    def test_read_join_uses_one_snapshot_while_another_commit_is_pending(self):
        source, registration, selection, *_ = self.selected()
        with (
            pending_commit(self.home) as database,
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 50),
        ):
            inputs = inspect_oauth_discovery_source(
                home=self.home,
                plugin_source_roots=self.roots,
                runtime=self.runtime,
                source_id=source.source_brane_id,
                revision=source.revision,
                callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                storage_session=sqlite_session(database, SQLiteUnitOfWork(database)),
            )
            self.assertEqual((inputs.registration, inputs.selection), (registration, selection))
            self.assertTrue(inputs.adapter_options)
            self.assertTrue(database.in_transaction)

    @classmethod
    def setUpClass(cls):
        setup_fixture.OAuthSourceSetupTests.setUpClass.__func__(cls)

    setUp = setup_fixture.OAuthSourceSetupTests.setUp
    commands_for = setup_fixture.OAuthSourceSetupTests.commands_for
    new_connection = setup_fixture.OAuthSourceSetupTests.new_connection
    registration_command = setup_fixture.OAuthSourceSetupTests.registration_command
    selection_setup = setup_fixture.OAuthSourceSetupTests.selection_setup
    review_patch = staticmethod(setup_fixture.OAuthSourceSetupTests.review_patch)
    selection_patch = staticmethod(setup_fixture.OAuthSourceSetupTests.selection_patch)

    def selected(self):
        commands, source, registration, register, args = self.selection_setup()
        with self.selection_patch(
            side_effect=lambda *, snapshot: snapshot["options"][0]["option_id"]
        ):
            selection = commands.select_from_controlling_terminal(
                source_id=source.source_brane_id, expected_source_revision=source.revision
            )
        return source, registration, selection, commands, register, args

    def resolve(self, source, *, runtime=None, revision=None, callback=None):
        def joined():
            with closing(connect_existing_database(database_path(self.home))) as db:
                transactions = SQLiteUnitOfWork(db)
                with transactions.transaction() as scope:
                    return resolve_oauth_discovery_source(
                        scope=scope,
                        home=self.home,
                        plugin_source_roots=self.roots,
                        runtime=self.runtime if runtime is None else runtime,
                        source_id=source.source_brane_id,
                        revision=source.revision if revision is None else revision,
                        callback_uri=callback or "http://127.0.0.1:8765/api/v1/oauth/callback",
                        storage_session=sqlite_session(db, transactions),
                    )

        with self.commands._mounted.open_operation_scope() as runtime_scope:
            return runtime_scope._run_while_active(joined)

    def test_complete_local_join_retains_explicit_choice_and_only_adapter_options(self):
        source, registration, selection, *_ = self.selected()
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("input resolution did DNS")):
            result = self.resolve(source)
            self.assertEqual(self.resolve(source), result)
            parents = {
                "authorization_id": str(uuid4()),
                "generation": 1,
                "connection_binding_digest": result.origin.connection_digest,
                "indicator": OAuthResourceIndicator.from_registration(
                    result.registration, result.selection
                ),
                "endpoint_projection": OAuthEndpointProjection.from_remote_projection(
                    result.origin.endpoint_projection
                ),
            }
            binding = OAuthResourceEndpointBinding.from_parents(**parents)
            self.assertIsNone(binding.require_parents(**parents))
            self.assertEqual(binding.payload["registration_selection_digest"], selection.digest)
            self.assertEqual(
                binding.payload["endpoint_digest"],
                result.origin.endpoint_projection.endpoint_digest,
            )
        self.assertEqual((result.registration, result.selection), (registration, selection))
        self.assertEqual(result.origin.endpoint, "https://mcp.example/mcp")
        self.assertEqual(
            result.origin.endpoint_projection.payload["endpoint"], result.origin.endpoint
        )
        self.assertEqual(result.origin.connection_owner_plugin_id, "ai.branespace.integration.mcp")
        self.assertEqual(len(result.adapter_options), 1)
        self.assertIs(result.adapter_options[0], self.runtime.authorization_metadata_adapters[0])
        self.assertFalse(hasattr(result, "selected_adapter"))
        self.assertEqual(last_event_sequence(self.home), before)

    def test_registration_without_selection_does_not_choose_an_available_record(self):
        _, source, _, _, _ = self.selection_setup()
        before = last_event_sequence(self.home)
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.resolve(source)
        self.assertEqual(last_event_sequence(self.home), before)

    def test_replaced_registration_needs_an_explicit_new_selection(self):
        source, registration, selected, commands, register, args = self.selected()
        args = args | {"fields": args["fields"] | {"client_id": "replacement-public-client"}}
        with self.review_patch(return_value=True):
            replacement = register.register_from_controlling_terminal(**args)
        self.assertNotEqual(registration.digest, replacement.digest)
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.resolve(source)
        with self.selection_patch(
            side_effect=lambda *, snapshot: snapshot["options"][0]["option_id"]
        ):
            revised = commands.select_from_controlling_terminal(
                source_id=source.source_brane_id, expected_source_revision=source.revision
            )
        self.assertNotEqual(revised.payload["selection_id"], selected.payload["selection_id"])
        self.assertEqual(self.resolve(source).registration, replacement)

    def test_source_and_connection_revisions_are_independent_required_parents(self):
        source, *_ = self.selected()
        update_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name="Changed after selection",
            settings={"endpoint": "https://mcp.example/mcp"},
            secret_refs={},
            command_origin="local.cli",
        )
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.resolve(source)
        updated = self.commands.update(
            **(
                self.body
                | {
                    "source_brane_id": source.source_brane_id,
                    "expected_revision": source.revision,
                    "idempotency_key": str(uuid4()),
                    "public_name": "Changed source",
                }
            )
        ).source
        for item in (source, updated):
            with self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(item)

    def test_canonical_deactivation_rejects_an_unchanged_mounted_profile(self):
        source, *_ = self.selected()
        disable_plugin(
            home=self.home,
            plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            command_origin="local.cli",
            plugin_source_roots=self.roots,
        )
        self.assertTrue(self.runtime.authorization_profiles)
        with self.assertRaises(OAuthDiscoverySourceUnavailable):
            self.resolve(source)

    def test_missing_or_substituted_adapter_is_not_an_implicit_fallback(self):
        source, *_ = self.selected()
        original = self.runtime.authorization_metadata_adapters[0]
        for adapters in (
            (),
            (replace(original, activated_manifest_digest="sha256:" + "1" * 64),),
            (original, original),
        ):
            with (
                self.subTest(count=len(adapters)),
                self.assertRaises(OAuthDiscoverySourceUnavailable),
            ):
                self.resolve(
                    source, runtime=replace(self.runtime, authorization_metadata_adapters=adapters)
                )

    def test_callback_revision_and_writer_scope_cannot_be_supplied_as_raw_shortcuts(self):
        source, *_ = self.selected()
        for kwargs in (
            {"revision": True},
            {"revision": 2},
            {"callback": "http://127.0.0.1:8766/api/v1/oauth/callback"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(source, **kwargs)
        with (
            closing(connect_existing_database(database_path(self.home))) as db,
            closing(connect_existing_database(database_path(self.home))) as other,
        ):
            transactions = SQLiteUnitOfWork(db)
            with (
                SQLiteUnitOfWork(other).transaction() as scope,
                self.assertRaises(TransactionScopeError),
            ):
                resolve_oauth_discovery_source(
                    scope=scope,
                    home=self.home,
                    plugin_source_roots=self.roots,
                    runtime=self.runtime,
                    source_id=source.source_brane_id,
                    revision=source.revision,
                    callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                    storage_session=sqlite_session(db, transactions),
                )
