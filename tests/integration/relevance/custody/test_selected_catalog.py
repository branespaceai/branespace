"""Production route inspection consumes actual selected activation and source facts."""

import asyncio
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings.commands import (
    _settings_schema_activation_resolver,
    resolve_activated_plugin_settings_schema,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.governance.connections.lifecycle import commands as connection_commands
from branespace.app.services.governance.connections.lifecycle import queries as connection_queries
from branespace.app.services.relevance.persistence import operations
from branespace.app.services.relevance.persistence.authorization import (
    create_query_authorization_ceremony,
)
from branespace.app.services.relevance.query.authorization import (
    RelevanceAuthorizationRouteState,
)
from branespace.app.services.relevance.query.preparation import (
    ProductionRelevanceQueryService,
    RelevancePreparationUnavailable,
)
from branespace.app.services.relevance.sources import catalog
from branespace.kernel.domain.extensions.plugin_settings import validate_plugin_settings_document
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.services.extensions.plugin_settings import PluginSettingsService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.domain_records.test_domain_record_commands import _write_plugin
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.relevance.federation.test_http import (
    AUTHORIZATION,
    AUTHORIZATIONS_PATH,
    _route_app,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.unit.app.services.relevance._route_fixtures import mounted_runtime, runtime_support


class SelectedCatalogContract:
    arrange = SelectedSourcesContract.arrange
    conversation = SelectedSourcesContract.conversation
    message = SelectedSourcesContract.message

    def prepare_record_schema(self):
        from tests.integration.domain_records.test_selected_records import SelectedRecordContract

        SelectedRecordContract.prepare_record_schema(self)

    def prepare(self, *, with_message=True):
        self.arrange()
        if with_message:
            self.message(self.focus, text="Synthetic private focus")
        self.root = self.home / "plugins"
        self.source_root = self.root / "core.conversations"
        shutil.copytree(
            Path(__file__).resolve().parents[4] / "plugins/core.conversations", self.source_root
        )
        self.arguments = dict(
            home=self.home,
            plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        install_plugin(plugin_source_roots=(self.root,), **self.arguments)
        enable_plugin(**self.arguments)
        result = activate_plugin(plugin_source_roots=(self.root,), **self.arguments)
        self.assertTrue(result.activated, result.failure_code)
        self.new_owner()

    def new_owner(self):
        def handler(_request, _context):
            raise AssertionError("inspection dispatched a provider")

        fixture = mounted_runtime(
            app_home=self.home,
            handler=handler,
            supports=(
                runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                ),
            ),
        )
        actual = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.storage
        )
        loading = replace(
            fixture.loading_result, _publication_metadata=actual._publication_metadata
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=loading
        )
        self.addCleanup(lambda: asyncio.run(fixture.stop()))
        self.addCleanup(lambda runtime=self.mounted: asyncio.run(runtime.stop()))
        self.owner = ProductionRelevanceQueryService(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
        )
        self.addCleanup(self.owner._settlement_recovery.stop)

    def test_actual_activation_and_message_revision_reach_authorization_inspection(self):
        self.prepare()
        route = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        result = self.owner.inspect_authorization(
            focus_session_id=self.focus, focus_turn_id=None, caller_coordinate="local-node:test"
        )
        self.assertIsNotNone(route)
        self.assertIsNone(route.failure_code)
        self.assertIsNotNone(route.resolution.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            revision, _ = session.relevance_messages.current_revision()
        self.assertEqual(route.scope_facts.host_source_coordinate.corpus_revision, revision)
        self.assertEqual(len(result.routes), 1)
        self.assertEqual(result.routes[0].state, RelevanceAuthorizationRouteState.PERMISSION_NEEDED)

    def client(self):
        ceremony = create_query_authorization_ceremony(self.owner)
        endpoint = AppRelevanceFederationEndpoint(
            query_service=self.owner, authorization_ceremony=ceremony
        )
        return self.enterContext(TestClient(_route_app(endpoint)))

    def http_inspect(self, client):
        return client.get(
            AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"focus_session_id": self.focus},
        )

    def events(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return tuple((event.id, event.event_type) for event in session.events.list_events())

    def test_actual_http_inspection_tracks_canonical_grant_and_revocation_without_writes(self):
        self.prepare()
        route = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        scope = route.authority_scope
        key = dict(
            caller_plugin_id="ai.branespace.shell.spatial",
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=scope.digest,
            actor_id="local.node.operator",
        )
        with self.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(**key, authority_scope=scope.payload)
        client = self.client()
        before = self.events()
        response = self.http_inspect(client)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["routes"][0]["state"], "authorized")
        self.assertEqual(self.events(), before)
        with self.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**key)
        response = self.http_inspect(client)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["routes"][0]["state"], "permission_needed")

    def test_source_edit_keeps_loaded_route_and_explicit_disable_invalidates_it(self):
        self.prepare()
        route = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        sealed = route.resolution.sealed_route
        self.assertTrue(self.owner._route_scope_is_current(route, route=sealed))
        path = self.source_root / "plugin.json"
        original = path.read_bytes()
        manifest = json.loads(original)
        manifest["name"] += " changed artifact"
        path.write_text(json.dumps(manifest))
        # ADR-118/159: source edits describe a future release. Only explicit
        # canonical lifecycle changes retire this already loaded publication.
        self.assertEqual(self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID), route)
        self.assertTrue(self.owner._route_scope_is_current(route, route=sealed))
        path.write_bytes(original)
        self.assertTrue(self.owner._route_scope_is_current(route, route=sealed))
        disable_plugin(**self.arguments)
        self.assertIsNone(self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID))
        self.assertFalse(self.owner._route_scope_is_current(route, route=sealed))

    def test_runtime_catalog_uses_published_declarations_but_observes_disable(self):
        self.prepare()
        original = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        with patch.object(
            catalog,
            "discover_source_plugins",
            side_effect=AssertionError("Runtime query rescanned source files"),
        ):
            self.assertEqual(self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID), original)
            disable_plugin(**self.arguments)
            self.assertIsNone(self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID))
            self.assertFalse(
                self.owner._route_scope_is_current(
                    original,
                    route=original.resolution.sealed_route,
                )
            )

    def test_source_inspection_does_not_resolve_unrelated_routes(self):
        from dataclasses import replace

        from branespace.app.services.relevance.sources import catalog

        self.prepare()
        route = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        unrelated = replace(route.source, source_plugin_id="example.unrelated")
        with (
            patch.object(
                catalog, "relevance_sources_from_activated", return_value=(route.source, unrelated)
            ),
            patch.object(
                self.owner, "_discover_source_route", wraps=self.owner._discover_source_route
            ) as resolve,
        ):
            self.assertEqual(self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID), route)
            self.assertTrue(
                self.owner._route_scope_is_current(route, route=route.resolution.sealed_route)
            )
            self.assertIsNone(self.owner.inspect_source("example.absent"))
        self.assertEqual([call.args[0] for call in resolve.call_args_list], [route.source] * 2)

    def test_message_growth_advances_watermark_without_changing_corpus_identity(self):
        self.prepare()
        first = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        self.message(self.focus, text="Next synthetic message")
        second = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        self.assertFalse(
            self.owner._route_scope_is_current(first, route=first.resolution.sealed_route)
        )
        self.assertTrue(
            self.owner._route_scope_is_current(second, route=second.resolution.sealed_route)
        )
        a, b = first.scope_facts.host_source_coordinate, second.scope_facts.host_source_coordinate
        self.assertEqual(b.corpus_revision, a.corpus_revision + 1)
        self.assertEqual(a.stable_identity_digest, b.stable_identity_digest)
        self.assertEqual(first.authority_scope, second.authority_scope)

    def test_unsettled_snapshot_withholds_every_route_through_http(self):
        self.prepare()
        client = self.client()
        before = self.events()
        original = operations.relevance_source_read

        @contextmanager
        def unsettled(*args, **kwargs):
            with original(*args, **kwargs) as source:
                yield source
            raise RuntimeError("synthetic private adapter detail")

        with patch.object(operations, "relevance_source_read", unsettled):
            response = self.http_inspect(client)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(
            response.json(), {"detail": "Relevance authorization service is unavailable."}
        )
        self.assertNotIn("synthetic", response.text)
        self.assertEqual(self.events(), before)

    def test_history_mismatch_cannot_return_an_empty_or_partial_catalog(self):
        self.prepare()
        history = self.owner._storage_history
        foreign_id = str(uuid4())
        self.owner._storage_history = replace(
            history,
            history_id=foreign_id,
            identity=replace(history.identity, history_id=foreign_id),
        )
        with self.assertRaises(RelevancePreparationUnavailable):
            self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)

    def test_domain_declarations_and_settings_belong_to_the_supplied_snapshot(self):
        self.prepare(with_message=False)
        _write_plugin(self.root)
        path = self.root / "catalog_item" / "plugin.json"
        manifest = json.loads(path.read_text())
        manifest["domain_record_authority"] = {
            "selector_setting": "/storage_mode",
            "default_mode": "local",
            "modes": [{"id": "local", "kind": "core_local"}],
        }
        manifest["settings_schema"] = {
            "type": "object",
            "properties": {"storage_mode": {"type": "string", "enum": ["local"]}},
            "required": ["storage_mode"],
            "additionalProperties": False,
        }
        manifest["entrypoints"] = {"python": "catalog_fixture:register"}
        manifest["runtime_artifacts"] = ["catalog_fixture.py"]
        (path.parent / "catalog_fixture.py").write_text("def register(context):\n    pass\n")
        path.write_text(json.dumps(manifest))
        args = dict(self.arguments, plugin_id=manifest["id"], plugin_source_roots=(self.root,))
        install_plugin(**args)
        enable_plugin(**args)
        activation = activate_plugin(**args)
        if activation.failure_code == "activation_record_schema_preparation_required":
            self.prepare_record_schema()
            activation = activate_plugin(**args)
        self.assertTrue(activation.activated, activation.failure_code)
        with operations.query_storage(self.owner, readonly=True) as storage, storage.snapshot():
            (record,) = list_activated_domain_record_types(
                app_home=self.home,
                plugin_source_roots=(self.root,),
                storage_session=storage.session,
            )
            authority = resolve_domain_record_authority(
                app_home=self.home, activated=record, storage_session=storage.session
            )
        self.assertEqual(authority.mode.id, "local")
        self.assertIsNone(authority.settings_revision)
        artifact = resolve_activated_plugin_settings_schema(
            home=self.home,
            plugin_source_roots=(self.root,),
            plugin_id=manifest["id"],
            storage_provider=self.storage,
        )
        # Seed a canonical unchanged-mode settings fact. The selected application
        # authority-change ceremony remains outside this catalog-reader slice.
        with self.storage.session() as session:
            written = PluginSettingsService(
                settings=session.settings, events=session.events, transactions=session.transactions
            ).replace(
                schema_artifact=artifact,
                document=validate_plugin_settings_document(
                    {"storage_mode": "local"}, artifact.schema
                ),
                expected_revision=None,
                actor_id="local.node.operator",
                current_schema_artifact=session.settings_schema_reader(
                    _settings_schema_activation_resolver(
                        plugin_source_roots=(self.root,), plugin_id=manifest["id"]
                    )
                ),
            )
        with (
            operations.query_storage(self.owner, readonly=True) as storage,
            storage.snapshot(),
        ):
            authority = resolve_domain_record_authority(
                app_home=self.home, activated=record, storage_session=storage.session
            )
            self.assertEqual(authority.settings_revision, written.revision)
            with (
                patch.object(
                    storage.session.settings, "get", side_effect=RuntimeError("synthetic")
                ),
                self.assertRaises(DomainRecordAuthorityUnavailable),
            ):
                resolve_domain_record_authority(
                    app_home=self.home, activated=record, storage_session=storage.session
                )

    def test_selected_connection_read_reuses_the_catalog_snapshot(self):
        self.prepare()
        plugin = "ai.branespace.provider.openai"
        connection_type = plugin + ".connection.account"
        args = dict(self.arguments, plugin_id=plugin, plugin_source_roots=PLUGIN_SOURCE_ROOTS)
        install_plugin(**args)
        enable_plugin(**args)
        self.assertTrue(activate_plugin(**args).activated)
        created = connection_commands.create_connection(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=connection_type,
            display_name="Synthetic catalog account",
            settings={},
            secret_refs={"api_key": "env:SYNTHETIC_CATALOG_KEY"},
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        connection_commands.set_global_default_connection(
            home=self.home,
            connection_type_id=connection_type,
            connection_id=created.connection_id,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        with (
            operations.query_storage(self.owner, readonly=True) as storage,
            storage.snapshot(),
            patch.object(
                connection_queries,
                "connection_storage",
                side_effect=AssertionError("second session"),
            ),
        ):
            result = connection_queries.resolve_global_default_connection_in_session(
                home=self.home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=connection_type,
                storage_session=storage.session,
            )
            self.assertTrue(result.available)
            self.assertEqual(result.connection.connection_id, created.connection_id)


class SQLiteSelectedCatalogTests(SelectedCatalogContract, unittest.TestCase):
    def prepare_record_schema(self):
        from tests.integration.domain_records.test_selected_records import SQLiteSelectedRecordTests

        SQLiteSelectedRecordTests.prepare_record_schema(self)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()


class PostgreSQLSelectedCatalogTests(SelectedCatalogContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def test_concurrent_disable_cannot_split_catalog_snapshot_and_next_check_rejects(self):
        self.prepare()
        original = catalog.list_activated_relevance_sources

        def disable_after_source_read(**kwargs):
            sources = original(**kwargs)
            disable_plugin(**self.arguments)
            return sources

        with (
            patch.object(catalog, "list_activated_relevance_sources", disable_after_source_read),
        ):
            route = self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        self.assertIsNone(route.failure_code)
        self.assertIsNotNone(route.scope_facts)
        self.assertIsNone(self.owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID))
        self.assertFalse(
            self.owner._route_scope_is_current(route, route=route.resolution.sealed_route)
        )

    def test_actual_anchor_enrollment_invalidates_retained_and_unadmitted_owners(self):
        self.prepare()
        old_owner = self.owner
        enrolled = self.enroll()
        with self.assertRaises(RelevancePreparationUnavailable):
            old_owner.inspect_source(MESSAGE_SOURCE_PLUGIN_ID)
        self.storage = self.provider(enrolled)
        # A generic loader cannot silently adopt enrollment. Starting an
        # enrolled runtime additionally needs its independent history admission.
        with self.assertRaises(PluginConfigurationStorageError):
            self.new_owner()
