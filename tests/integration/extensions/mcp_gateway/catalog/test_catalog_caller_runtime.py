"""Published caller facts stay fixed while canonical eligibility stays current."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.governance.connections import update_connection
from branespace.app.services.governance.connections.catalog import authority as authority_module
from branespace.app.services.governance.connections.catalog import client_options as options_module
from branespace.app.services.governance.connections.catalog import (
    participants as participants_module,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolRemoteEndpointProjection,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import load_gateway
from tests.support.extensions.runtime_loading import write_manifest, write_runtime_module
from tests.support.substrate.home import sqlite_storage_provider

from . import test_catalog_authority as fixture


@contextmanager
def _legacy_loading_result(generation):
    """Exercise the supported hand-constructed runtime path, without publication metadata."""
    metadata = generation._publication_metadata
    object.__setattr__(generation, "_publication_metadata", None)
    try:
        yield
    finally:
        object.__setattr__(generation, "_publication_metadata", metadata)


class CatalogCallerRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.f = fixture.RemoteCatalogAuthorityTests()
        self.f.root = Path(self.directory.name).resolve()
        self.f.runtime, _ = load_gateway(
            self.f.root, include_sources=True, include_catalog_caller=True
        )
        self.f.home, self.f.roots = self.f.root / "home", (self.f.root / "plugins",)
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        inspection = self.f.inspect()
        self.requirement = self.f.authority._requirements[inspection.authority_requirement_id]
        self.enterContext(
            patch("socket.getaddrinfo", side_effect=AssertionError("Metadata performed DNS"))
        )

    @contextmanager
    def loader(self, *, previous=False):
        def load(**values):
            if previous:
                values.pop("included_plugin_ids", None)
            return load_plugin_runtime_providers(**values)

        with patch.object(
            participants_module, "load_plugin_runtime_providers", side_effect=load
        ) as seen:
            yield seen

    def derive(self):
        return self.f.authority._derive_authority(
            self.requirement.selection, self.requirement.generation, admission=False
        )

    def require_current(self):
        return self.f.authority._require_operation_current(self.requirement)

    def disable_caller(self):
        disable_plugin(
            home=self.f.home,
            plugin_id=authority_module.CATALOG_CALLER,
            plugin_source_roots=self.f.roots,
            command_origin="local.cli",
        )

    def collision(self):
        directory = self.f.roots[0] / "fixture.catalog_collision"
        write_runtime_module(
            directory,
            "runtime",
            "def register(context):\n"
            "    context.provide_capability(\n"
            f"        provider_id={self.requirement.selection.client_binding.payload['catalog_provider_id']!r},\n"
            "        capability_name='fixture.collision', risk_class='low')\n",
        )
        path = write_manifest(
            directory / "plugin.json",
            plugin_id="ai.branespace.fixture.catalog_collision",
            entrypoint="runtime:register",
            provides=("fixture.collision",),
        )
        install_and_activate(
            app_home=self.f.home,
            source_root=self.f.roots[0],
            manifest_path=path,
            manifest=PluginManifest.from_mapping(json.loads(path.read_text())),
            runtime_artifact_revision=None,
        )

    def test_published_selection_and_late_caller_preserve_exact_authority_without_loading(self):
        before = last_event_sequence(self.f.home)
        with (
            patch.object(
                options_module,
                "load_plugin_runtime_providers",
                wraps=load_plugin_runtime_providers,
            ) as first,
            self.loader() as second,
        ):
            self.require_current()
        first.assert_not_called()
        second.assert_not_called()
        narrowed = self.derive()
        with (
            _legacy_loading_result(self.requirement.generation),
            self.loader(previous=True) as legacy,
        ):
            previous = self.derive()
        legacy.assert_called_once()
        self.assertEqual(narrowed, previous)
        self.assertEqual(narrowed[:2], (self.requirement.authority, self.requirement.grant))
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_caller_disabled_after_selection_capture_is_rejected_by_late_read(self):
        original = self.f.authority._options._revalidate_selection

        def capture_then_disable(*args, **kwargs):
            original(*args, **kwargs)
            self.disable_caller()

        with (
            patch.object(self.f.authority._options, "_revalidate_selection", capture_then_disable),
            self.assertRaises(ValueError),
        ):
            self.require_current()
        for previous in (False, True):
            with (
                self.subTest(previous=previous),
                _legacy_loading_result(self.requirement.generation) if previous else nullcontext(),
                self.loader(previous=previous),
                self.assertRaises(
                    authority_module.RemoteCatalogCallerUnavailable if previous else ValueError
                ),
            ):
                self.derive()

    def test_caller_disabled_inside_oauth_metadata_callback_is_rejected(self):
        selected = self.requirement.selection
        selected = replace(
            selected,
            endpoint_projection=AgentToolRemoteEndpointProjection(
                dict(selected.endpoint_projection.payload, authentication_class="oauth_bearer")
            ),
        )

        def oauth(*args, **kwargs):
            self.disable_caller()
            return SimpleNamespace(commitments={})

        with (
            patch.object(self.f.authority, "_oauth", oauth),
            self.assertRaises(ValueError),
        ):
            self.f.authority._derive_authority(
                selected, self.requirement.generation, admission=False
            )

    def test_raw_duplicate_source_keeps_published_caller_but_fresh_load_rejects_it(self):
        original = self.f.authority._options._revalidate_selection

        def capture_then_duplicate(*args, **kwargs):
            original(*args, **kwargs)
            source = self.f.roots[0] / "core.remote_tool_catalog_caller"
            shutil.copytree(source, self.f.roots[0] / "duplicate.catalog_caller")

        with (
            patch.object(
                self.f.authority._options, "_revalidate_selection", capture_then_duplicate
            ),
            self.loader() as loaded,
        ):
            self.require_current()
        loaded.assert_not_called()
        self.derive()
        with (
            _legacy_loading_result(self.requirement.generation),
            self.loader(previous=True) as loaded,
            self.assertRaises(ValueError),
        ):
            self.derive()
        loaded.assert_called_once()

    def test_full_first_load_still_rejects_selected_provider_collision(self):
        self.collision()
        with (
            self.loader() as second,
            self.assertRaises(options_module.RemoteToolClientOptionsUnavailable),
        ):
            self.require_current()
        second.assert_not_called()

    def test_late_canonical_provider_collision_rejects_published_namespace(self):
        # The published late observation now retains the exact admitted
        # namespace; legacy caller-only loading still has its original scope.
        self.f.authority._options._revalidate_selection(
            self.requirement.selection, self.requirement.generation
        )
        self.collision()
        fresh = load_plugin_runtime_providers(home=self.f.home, plugin_source_roots=self.f.roots)
        self.addCleanup(fresh.close)
        self.assertEqual(
            fresh.active_capabilities.required_by_plugin(authority_module.CATALOG_CALLER),
            (authority_module.CATALOG_CAPABILITY,),
        )
        self.assertIsNone(
            runtime_admission_unavailable_reason(
                fresh, caller_plugin_id=authority_module.CATALOG_CALLER
            )
        )
        self.assertFalse(
            fresh.active_capabilities.descriptors_for(authority_module.CATALOG_CAPABILITY)
        )
        with self.loader() as loaded, self.assertRaises(ValueError):
            self.derive()
        loaded.assert_not_called()
        with _legacy_loading_result(self.requirement.generation):
            narrowed = self.derive()
            with self.loader(previous=True):
                previous = self.derive()
        self.assertEqual(narrowed, previous)
        with self.assertRaises(options_module.RemoteToolClientOptionsUnavailable):
            self.require_current()

    def test_changed_selection_and_stopped_mount_still_fail_before_late_load(self):
        update_connection(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            connection_id=self.f.connection.connection_id,
            display_name="Changed connection",
            settings={"endpoint": "https://mcp.example/changed"},
            secret_refs={},
            command_origin="local.cli",
        )
        with (
            self.loader() as second,
            self.assertRaises(options_module.RemoteToolClientOptionsConflict),
        ):
            self.require_current()
        second.assert_not_called()
        asyncio.run(self.f.mounted.stop())
        with (
            self.loader() as second,
            self.assertRaises(options_module.RemoteToolClientOptionsUnavailable),
        ):
            self.require_current()
        second.assert_not_called()

    def test_oauth_drift_still_refuses_before_the_late_runtime_observation(self):
        selected = replace(
            self.requirement.selection,
            endpoint_projection=AgentToolRemoteEndpointProjection(
                dict(
                    self.requirement.selection.endpoint_projection.payload,
                    authentication_class="oauth_bearer",
                )
            ),
        )
        for previous in (False, True):
            with (
                self.subTest(previous=previous),
                _legacy_loading_result(self.requirement.generation) if previous else nullcontext(),
                patch.object(
                    self.f.authority,
                    "_oauth",
                    side_effect=ValueError("oauth_resource_authorization_stale"),
                ) as oauth,
                self.loader(previous=previous) as late,
                self.assertRaisesRegex(ValueError, "^oauth_resource_authorization_stale$"),
            ):
                self.f.authority._derive_authority(
                    selected, self.requirement.generation, admission=False, maintenance=True
                )
            oauth.assert_called_once_with(
                selected,
                admission=False,
                maintenance=True,
                storage_session=None,
                transaction_scope=None,
            )
            late.assert_not_called()

    def test_global_canonical_read_errors_are_not_filtered_with_provider_runtimes(self):
        from branespace.data_layer.sqlite.extensions.plugins import store as lifecycle_store
        from branespace.data_layer.sqlite.substrate.events import store as event_store
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError

        for owner, method in (
            (lifecycle_store, "record_from_row"),
            (event_store, "event_from_row"),
        ):
            with (
                self.subTest(read=method),
                _legacy_loading_result(self.requirement.generation),
                patch.object(
                    owner, method, side_effect=ConversationStorageError("fixture unavailable")
                ) as read,
                self.assertRaises(PluginConfigurationStorageError),
            ):
                self.derive()
            read.assert_called()

    def test_empty_or_unsealed_caller_registry_is_still_rejected(self):
        fresh = load_plugin_runtime_providers(
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            included_plugin_ids=(authority_module.CATALOG_CALLER,),
        )
        self.addCleanup(fresh.close)
        for sealed in (False, True):
            registry = ActiveCapabilityRegistry.from_descriptors(active_plugins=(), providers=())
            if sealed:
                registry.seal()
            with (
                self.subTest(sealed=sealed),
                _legacy_loading_result(self.requirement.generation),
                patch.object(
                    participants_module,
                    "load_plugin_runtime_providers",
                    return_value=replace(fresh, active_capabilities=registry),
                ),
                self.assertRaises(ValueError),
            ):
                self.derive()
