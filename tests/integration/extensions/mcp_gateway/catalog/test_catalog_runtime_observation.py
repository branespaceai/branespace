"""One command may reuse registration only while its complete inputs stay current."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactIntegrityError,
    stage_plugin_runtime_artifacts,
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog import authority as authority_module
from branespace.app.services.governance.connections.catalog import client_options as options_module
from branespace.app.services.governance.connections.catalog import (
    participants as participants_module,
)
from branespace.app.services.governance.connections.catalog import runtime_observation as observed
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryOutcomeUnknown,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginManifest,
)
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyRecordState
from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    reply,
    stage_gateway,
    tool,
)
from tests.support.extensions.runtime_loading import write_manifest, write_runtime_module
from tests.support.substrate.home import sqlite_storage_provider

from . import test_catalog_discovery as fixture


class CatalogRuntimeObservationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        home, plugins = stage_gateway(root, include_sources=True, include_catalog_caller=True)
        self.other = plugins / "fixture.unrelated"
        write_runtime_module(self.other, "runtime", "def register(context):\n    pass\n")
        self.other_path = write_manifest(
            self.other / "plugin.json",
            plugin_id="ai.branespace.fixture.unrelated",
            entrypoint="runtime:register",
        )
        value = json.loads(self.other_path.read_text())
        value["runtime_artifacts"] = ["runtime.py"]
        self.other_path.write_text(json.dumps(value))
        self.other_manifest = PluginManifest.from_mapping(value)
        self.other_stage = stage_plugin_runtime_artifacts(
            app_home=home,
            plugin_id=self.other_manifest.id,
            source_root=self.other,
            artifact_paths=self.other_manifest.runtime_artifacts,
        )
        self.install(home, plugins)
        runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(plugins,))
        handler = next(
            h.handler for h in runtime.provider_handlers if h.capability_name == "mcp.catalog.read"
        )
        self.f = fixture.CatalogDiscoveryTests()
        self.addCleanup(self.f.doCleanups)
        self.f.root, self.f.home, self.f.roots, self.f.runtime = root, home, (plugins,), runtime
        self.f.http = handler.__wrapped__.__globals__["http"]
        self.f.setUp()
        self.f.authorize()
        review = self.f.authority.inspect_requirement(
            authority_requirement_id=self.f.inspection.authority_requirement_id
        )
        self.requirement = self.f.authority._requirements[review.authority_requirement_id]
        self.command = dict(
            authority_requirement_id=review.authority_requirement_id,
            source_id=review.source_id,
            connection_id=review.connection_id,
            expected_selection_revision=review.selection_revision,
            expected_grant_revision=review.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def install(self, home, plugins):
        install_and_activate(
            app_home=home,
            source_root=plugins,
            manifest_path=self.other_path,
            manifest=self.other_manifest,
            runtime_artifact_revision=self.other_stage.runtime_artifact_revision,
        )

    def token(self):
        result = observed._CatalogRuntimeObservation(
            home=self.f.home, roots=self.f.roots, mounted=self.f.mounted
        )
        self.addCleanup(result.close)
        self.f.authority._require_current(self.requirement, _runtime_observation=result)
        return result

    def discover(self):
        return self.f.discovery.discover_command(**self.command)

    def test_failed_local_review_logs_safe_evidence_without_dispatch_or_secret_text(self):
        before = last_event_sequence(self.f.home)
        with (
            patch.object(
                self.f.authority, "_require_current", side_effect=ValueError("private fixture key")
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("Rejected review made DNS")),
            self.assertLogs(observed.__name__, level="WARNING") as logs,
            self.assertRaisesRegex(RemoteCatalogDiscoveryUnavailable, "remote_catalog_review_unavailable"),
        ):
            self.discover()
        rendered = "\n".join(logs.output)
        self.assertIn("mcp_catalog_review_failure phase=before_credentials", rendered)
        self.assertIn("exception_families=ValueError", rendered)
        self.assertNotIn("private fixture key", rendered)
        self.assertEqual(last_event_sequence(self.f.home), before)

    @contextmanager
    def contents(self, path, content):
        original, mode = path.read_bytes(), path.stat().st_mode
        path.chmod(0o600)
        path.write_bytes(content)
        path.chmod(mode)
        try:
            yield
        finally:
            path.chmod(0o600)
            path.write_bytes(original)
            path.chmod(mode)

    @contextmanager
    def field(self, owner, name, value):
        original = getattr(owner, name)
        object.__setattr__(owner, name, value)
        try:
            yield
        finally:
            object.__setattr__(owner, name, original)

    def test_four_reservation_fences_share_one_independent_load_then_release_it(self):
        expected = self.f.authority._derive_authority(
            self.requirement.selection, self.requirement.generation
        )
        derive, require = self.f.authority._derive_authority, self.f.authority._require_current
        network = self.f.discovery._network.prepare
        checks, facts, before_network = [], [], []

        def checked(requirement, **values):
            result = require(requirement, **values)
            checks.append(values.get("_runtime_observation"))
            return result

        def derived(*args, **kwargs):
            result = derive(*args, **kwargs)
            facts.append(result)
            return result

        def before_dns(*args, **kwargs):
            closed = False
            if checks and checks[0] is not None:
                try:
                    checks[0].require_current()
                except ValueError:
                    closed = True
            before_network.append(
                (tuple(checks), tuple(facts), loader.call_count, ordinary.call_count, closed)
            )
            return network(*args, **kwargs)

        before = last_event_sequence(self.f.home)
        with (
            patch.object(
                observed, "load_plugin_runtime_providers", wraps=load_plugin_runtime_providers
            ) as loader,
            patch.object(
                options_module, "load_plugin_runtime_providers", wraps=load_plugin_runtime_providers
            ) as ordinary,
            patch.object(
                participants_module,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as caller_load,
            patch.object(self.f.authority, "_require_current", checked),
            patch.object(self.f.authority, "_derive_authority", derived),
            patch.object(self.f.discovery._network, "prepare", before_dns),
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
        ):
            result = self.discover()
            self.assertTrue(before_network)
            tokens, reserved_facts, retained_loads, ordinary_loads, closed = before_network[0]
            self.assertEqual(retained_loads + ordinary_loads, 1)
            self.assertEqual(retained_loads, 1)
            self.assertEqual(caller_load.call_count, 0)
            self.assertEqual(len(tokens), 4)
            self.assertTrue(all(token is tokens[0] for token in tokens))
            self.assertEqual(reserved_facts, (expected,) * 4)
            self.assertTrue(closed)
            with self.assertRaises(ValueError):
                tokens[0].require_current()
            self.assertEqual(result.status, "observed", result)
            self.assertEqual(len(seen), 1)
        self.assertEqual(last_event_sequence(self.f.home), before + 3)
        with patch("socket.getaddrinfo", side_effect=AssertionError("duplicate made DNS")):
            repeated = self.discover()
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.operation_id, result.operation_id)
        self.assertIsNone(repeated.response)
        self.assertEqual(last_event_sequence(self.f.home), before + 3)

    def test_source_stage_namespace_and_exact_route_drift_cannot_use_retained_runtime(self):
        token = self.token()
        before = last_event_sequence(self.f.home)
        registry = self.f.runtime.active_capabilities
        handler = self.f.runtime.provider_handlers[0]
        activation = next(
            item
            for item in self.f.runtime.activated_manifest_digests
            if item.plugin_id == "ai.branespace.provider.mcp"
        )
        selected_stage = verify_plugin_runtime_artifact_stage(
            app_home=self.f.home,
            plugin_id=activation.plugin_id,
            runtime_artifact_revision=activation.runtime_artifact_revision,
        )
        # The unrelated executable is deliberately outside both selected MCP routes.
        source = self.f.roots[0] / "core.tools" / "plugin.json"
        cases = [
            (
                "unrelated source",
                self.contents(self.other_path, self.other_path.read_bytes() + b"!"),
            ),
            ("inert steward", self.contents(source, b"{}")),
            (
                "unrelated stage",
                self.contents(
                    self.other_stage.root_path / "runtime.py", b"# changed pinned bytes\n"
                ),
            ),
            (
                "selected stage",
                self.contents(
                    selected_stage.root_path / selected_stage.artifacts[0].path, b"# changed\n"
                ),
            ),
            (
                "global namespace",
                patch.object(
                    registry, "_provider_ids", registry._provider_ids | {"fixture.new-provider"}
                ),
            ),
            ("exact handler", self.field(handler, "handler", lambda *_: None)),
        ]
        errors = {
            "unrelated stage": PluginRuntimeArtifactIntegrityError,
            "selected stage": PluginRuntimeArtifactIntegrityError,
            "exact handler": _ExactProviderRuntimeRouteUnavailable,
        }
        with patch("socket.getaddrinfo", side_effect=AssertionError("metadata made DNS")):
            for label, mutation in cases:
                with (
                    self.subTest(change=label),
                    mutation,
                    self.assertRaises(errors.get(label, ValueError)),
                ):
                    token.require_current()
            duplicate = self.f.roots[0] / "duplicate-source"
            shutil.copytree(self.f.roots[0] / "core.tools", duplicate)
            try:
                with self.assertRaises(ValueError):
                    token.require_current()
            finally:
                shutil.rmtree(duplicate)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_canonical_reactivation_and_disable_invalidate_even_unrelated_runtime(self):
        token = self.token()
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            SQLiteEventStore(database).append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                actor_id=None,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": self.other_manifest.id,
                    "name": self.other_manifest.name,
                    "version": self.other_manifest.version,
                    "manifest_path": str(self.other_path),
                    "manifest_digest": manifest_contract_digest(self.other_manifest),
                    "runtime_artifact_revision": self.other_stage.runtime_artifact_revision,
                },
            )
        with self.assertRaises(ValueError):
            token.require_current()
        current = self.token()
        disable_plugin(
            home=self.f.home,
            plugin_id=self.other_manifest.id,
            plugin_source_roots=self.f.roots,
            command_origin="local.cli",
        )
        with self.assertRaises(ValueError):
            current.require_current()

    def test_initial_load_drift_is_refused_and_loose_sources_never_retain_a_runtime(self):
        def new_token():
            result = observed._CatalogRuntimeObservation(
                home=self.f.home, roots=self.f.roots, mounted=self.f.mounted
            )
            self.addCleanup(result.close)
            return result

        values = dict(
            home=self.f.home,
            roots=self.f.roots,
            mounted=self.f.mounted,
            generation=self.f.runtime,
        )
        original = self.other_path.read_bytes()
        changed = json.loads(original)
        changed["name"] += " changed while registering"

        def load_then_change(**kwargs):
            result = load_plugin_runtime_providers(**kwargs)
            self.other_path.write_text(json.dumps(changed))
            return result

        initial = new_token()
        try:
            with (
                patch.object(observed, "load_plugin_runtime_providers", load_then_change),
                self.assertRaises(ValueError),
            ):
                initial.fresh(**values)
        finally:
            self.other_path.write_bytes(original)
        self.assertIsNone(initial._fresh)
        self.assertIsNone(initial._fingerprint)
        initial.close()

        loose = json.loads(original)
        del loose["runtime_artifacts"]
        self.other_path.write_text(json.dumps(loose))
        manifest = PluginManifest.from_mapping(loose)
        with closing(connect_existing_database(database_path(self.f.home))) as database:
            SQLiteEventStore(database).append(
                event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                actor_id=None,
                source=PLUGIN_EVENT_SOURCE,
                payload={
                    "plugin_id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "manifest_path": str(self.other_path),
                    "manifest_digest": manifest_contract_digest(manifest),
                },
            )
        self.assertIsNone(
            observed._inert_fingerprint(
                self.f.home, self.f.roots, storage_provider=sqlite_storage_provider(self.f.home)
            )
        )
        fallback = new_token()
        with patch.object(
            observed, "load_plugin_runtime_providers", wraps=load_plugin_runtime_providers
        ) as load:
            results = [fallback.fresh(**values) for _ in range(4)]
        self.assertEqual(load.call_count, 4)
        self.assertEqual(len({id(result) for result in results}), 4)
        self.assertIsNone(fallback._fresh)
        self.assertIsNone(fallback._fingerprint)
        self.assertEqual(fallback._routes, {})
        # Without a complete pinned witness, the providerless caller keeps its
        # own narrow fresh load; it must not trigger a second full registration.
        with (
            patch.object(fallback, "fresh", side_effect=AssertionError("Full reload")),
            patch.object(
                participants_module,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as caller_load,
        ):
            self.f.authority._prepare_catalog_participants(
                self.requirement.selection,
                self.requirement.generation,
                _runtime_observation=fallback,
            )
        caller_load.assert_called_once_with(
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            included_plugin_ids=(authority_module.CATALOG_CALLER,),
            storage_provider=self.f.authority._provider,
        )
        fallback.close()
        fallback.close()
        with self.assertRaises(ValueError):
            fallback.fresh(**values)

    def test_late_authority_callback_change_and_owner_custody_are_not_cached(self):
        token = self.token()
        failures = []

        def foreign_thread():
            try:
                token.require_current()
            except ValueError:
                failures.append("foreign")

        thread = Thread(target=foreign_thread)
        thread.start()
        thread.join(timeout=5)
        self.assertEqual(failures, ["foreign"])
        derive = self.f.authority._derive_authority
        original = self.other_path.read_bytes()

        def changed_after_authority(*args, **kwargs):
            result = derive(*args, **kwargs)
            self.other_path.write_bytes(original + b"!")
            return result

        try:
            with (
                patch.object(self.f.authority, "_derive_authority", changed_after_authority),
                self.assertRaises(ValueError),
            ):
                self.f.authority._require_current(self.requirement, _runtime_observation=token)
        finally:
            self.other_path.write_bytes(original)
        token.close()
        with self.assertRaises(ValueError):
            token.require_current()
        active = self.token()
        asyncio.run(self.f.mounted.stop())
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            active.require_current()

    def test_transactional_final_fence_rolls_back_after_expiry(self):
        append = SQLiteEventStore.append
        before = last_event_sequence(self.f.home)

        def change_after_reservation(store, **values):
            result = append(store, **values)
            if values["event_type"] == CATALOG_EVENTS[0]:
                self.f.now[0] += 301
            return result

        with (
            patch.object(SQLiteEventStore, "append", change_after_reservation),
            patch("socket.getaddrinfo", side_effect=AssertionError("expired reservation made DNS")),
        ):
            result = self.discover()
        self.assertEqual(result.status, "unavailable")
        self.assertEqual(result.dispatch_status, "not_started")
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_connection_revision_still_rederives_with_one_retained_runtime(self):
        token = self.token()
        update_connection(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            connection_id=self.f.connection.connection_id,
            display_name="Changed",
            settings={"endpoint": "https://mcp.example/changed"},
            secret_refs={},
            command_origin="local.cli",
        )
        with self.assertRaises(options_module.RemoteToolClientOptionsConflict):
            self.f.authority._require_current(self.requirement, _runtime_observation=token)

    def test_revoked_catalog_grant_never_uses_the_retained_runtime_to_dispatch(self):
        require = self.f.authority._require_current
        calls = []

        def revoke_after_first_read(requirement, **values):
            result = require(requirement, **values)
            if values.get("_runtime_observation") is not None and not calls:
                calls.append("revoked")
                catalog_grant_command(
                    self.f.authority,
                    action="revoke",
                    authority_requirement_id=self.requirement.identity,
                )
            return result

        with (
            patch.object(self.f.authority, "_require_current", revoke_after_first_read),
            patch("socket.getaddrinfo", side_effect=AssertionError("revoked grant made DNS")),
            self.assertRaisesRegex(
                RemoteCatalogDiscoveryUnavailable, "remote_catalog_authorization_required"
            ),
        ):
            self.discover()
        self.assertEqual(calls, ["revoked"])
        self.assertIsNone(self.f.discovery.inspect_latest(**self.f.query))

    def test_lost_completion_receipt_remains_unknown_and_retry_reads_without_registration(self):
        get = SQLiteCommandIdempotencyRegistry.get

        def lost(store, **values):
            result = get(store, **values)
            if result is not None and result.state is CommandIdempotencyRecordState.COMPLETED:
                raise RuntimeError("fixture lost receipt")
            return result

        with (
            fault_server(self.f.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            patch.object(SQLiteCommandIdempotencyRegistry, "get", lost),
            self.assertRaises(RemoteCatalogDiscoveryOutcomeUnknown),
        ):
            self.discover()
        self.assertEqual(len(seen), 1)
        before = last_event_sequence(self.f.home)
        with (
            patch.object(
                observed,
                "load_plugin_runtime_providers",
                side_effect=AssertionError("retry registered runtime"),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("retry made DNS")),
        ):
            result = self.discover()
        self.assertEqual(result.status, "observed")
        self.assertTrue(result.duplicate)
        self.assertIsNone(result.response)
        self.assertEqual(last_event_sequence(self.f.home), before)
