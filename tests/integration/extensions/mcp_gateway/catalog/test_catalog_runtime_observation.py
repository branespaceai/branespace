"""One command may reuse registration only while its complete inputs stay current."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.governance.connections.catalog import runtime_observation as observed
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
)
from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    stage_gateway,
)
from tests.support.extensions.runtime_loading import write_manifest, write_runtime_module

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

    def test_revoked_catalog_grant_never_uses_the_retained_runtime_to_dispatch(self):
        require = self.f.authority._require_current
        calls = []

        def revoke_after_first_read(requirement, **values):
            result = require(requirement, **values)
            if not calls:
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
