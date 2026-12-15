"""Catalog reviews expose proven inactive callers without weakening exact authority."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection, update_connection
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import stage_gateway
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT

from . import test_http_client_selection as http_fixture

CALLER = "ai.branespace.core.remote_tool_catalog_caller"
SOURCE = "ai.branespace.integration.mcp"
PRIVATE = "fixture-private-canonical-read-failure"


class CatalogPrerequisiteHttpTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home, plugins = stage_gateway(self.root, include_sources=True)
        self.roots = (plugins,)
        shutil.copytree(
            REPOSITORY_ROOT / "plugins/core.remote_tool_catalog_caller",
            plugins / "core.remote_tool_catalog_caller",
        )
        self.lifecycle = dict(
            home=self.home,
            plugin_source_roots=self.roots,
            plugin_id=CALLER,
            command_origin="local.cli",
        )
        self.mounted = None
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("review did DNS")))

    def prepare(self, *, caller_state):
        if caller_state != "missing":
            install_plugin(**self.lifecycle)
            enable_plugin(**self.lifecycle)
        if caller_state == "active":
            self.assertTrue(activate_plugin(**self.lifecycle).activated)
        self.remount()
        connection = create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=SOURCE + ".public",
            display_name="Disposable catalog prerequisite",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={},
            command_origin="local.cli",
        )
        self.base = "/api/v1/agent-tool-remote-sources/" + SOURCE + ".source.public"
        self.query = {"connection_id": connection.connection_id}
        response = self.client.get(self.base + "/remote-client-options", params=self.query)
        self.assertEqual(response.status_code, 200, response.text)
        options = response.json()
        self.assertEqual(len(options["options"]), 1)
        self.select(options)

    def select(self, options):
        selected = self.client.put(
            self.base + "/remote-client-binding",
            json=http_fixture.RemoteClientHttpTests.save_body(self, options),
        )
        self.assertEqual(selected.status_code, 200, selected.text)
        self.saved_choice = selected.json()["selection"]

    def remount(self):
        if self.mounted is not None:
            self.client.close()
            self.profiles.close()
            asyncio.run(self.mounted.stop())
        runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=self.roots)
        mounted = mount_plugin_runtime(
            home=self.home, loading_result=runtime, source_roots=self.roots
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        self.mounted = mounted
        self.profiles = AppFunctionToolPresetEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted,
        )
        self.addCleanup(self.profiles.close)
        self.client = http_fixture.RemoteClientHttpTests.http(self, self.profiles)

    def review(self, *, status, detail=None):
        before = last_event_sequence(self.home)
        response = self.client.get(self.base + "/catalog-authority", params=self.query)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn(PRIVATE, response.text)
        if detail is not None:
            self.assertEqual(response.json(), {"detail": detail})
        return response.json()

    def test_missing_caller_is_actionable_after_explicit_gateway_selection(self):
        self.prepare(caller_state="missing")
        self.review(status=409, detail="remote_catalog_caller_unavailable")

    def gateway_update(self, *, change_policy=False):
        self.prepare(caller_state="active")
        source = self.roots[0] / "provider.mcp"
        manifest = source / "plugin.json"
        data = json.loads(manifest.read_text())
        manifest.write_text(json.dumps(data | {"version": "0.1.99"}))
        artifact = source / "branespace_mcp_gateway.py"
        body = artifact.read_text()
        if change_policy:
            body = body.replace('"risk_floor": risk,', '"risk_floor": "critical",')
        artifact.write_text(body + "\n# disposable gateway update\n")
        release = self.lifecycle | {"plugin_id": data["id"]}
        install_plugin(**release)
        enable_plugin(**release)
        self.assertTrue(activate_plugin(**release).activated)
        self.remount()

    def options(self, *, preview=True):
        response = self.client.get(
            self.base + "/remote-client-options",
            params=self.query,
            headers={"Prefer": "include-gateway-renewal"} if preview else {},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def test_gateway_renewal_previews_exact_next_grant_but_never_issues_it(self):
        self.gateway_update()
        before = last_event_sequence(self.home)
        self.assertNotIn("renewal", self.options(preview=False))
        options = self.options()
        preview = options["renewal"]
        self.assertEqual(preview["selection_revision"], options["selection_revision"] + 1)
        self.review(status=409, detail="remote_client_selection_required")
        self.assertEqual(last_event_sequence(self.home), before)
        self.select(options)
        self.assertNotIn("renewal", self.options())
        before = last_event_sequence(self.home)
        rejected = self.authorize(preview)
        self.assertEqual(rejected.status_code, 503, rejected.text)
        self.assertEqual(last_event_sequence(self.home), before)
        real = self.review(status=200)
        self.assertNotEqual(
            real.pop("authority_requirement_id"), preview.pop("authority_requirement_id")
        )
        self.assertGreater(preview.pop("expires_in_seconds"), 0)
        real.pop("expires_in_seconds")
        self.assertEqual(real, preview)

    def test_gateway_renewal_omitted_if_connection_changed_too(self):
        self.gateway_update()
        update_connection(
            home=self.home,
            storage_provider=sqlite_storage_provider(self.home),
            plugin_source_roots=self.roots,
            **self.query,
            display_name="Disposable catalog prerequisite",
            settings={"endpoint": "https://mcp.example/other"},
            secret_refs={},
            command_origin="local.cli",
        )
        self.assertNotIn("renewal", self.options())

    def test_gateway_policy_change_requires_a_new_manual_review(self):
        self.gateway_update(change_policy=True)
        options = self.options()
        self.assertNotIn("renewal", options)
        self.select(options)
        self.assertEqual(self.review(status=200)["risk_class"], "critical")

    def test_installed_enabled_caller_needs_activation_and_preserves_choice_on_recovery(self):
        self.prepare(caller_state="enabled")
        self.review(status=409, detail="remote_catalog_caller_unavailable")
        self.assertTrue(activate_plugin(**self.lifecycle).activated)
        self.remount()
        before = last_event_sequence(self.home)
        choice = self.client.get(self.base + "/remote-client-binding", params=self.query)
        self.assertEqual(choice.status_code, 200, choice.text)
        self.assertEqual(choice.json(), self.saved_choice)
        review = self.review(status=200)
        self.assertEqual(review["grant_status"], "missing")
        self.assertEqual(last_event_sequence(self.home), before)
        granted = self.authorize(review)
        self.assertEqual(granted.status_code, 200, granted.text)
        self.assertEqual(self.review(status=200)["grant_status"], "active")

    def authorize(self, review):
        return self.client.put(
            self.base + "/catalog-authority",
            json=dict(
                self.query,
                authority_requirement_id=review["authority_requirement_id"],
                expected_selection_revision=review["selection_revision"],
                expected_grant_revision=review["grant_revision"],
                idempotency_key=str(uuid4()),
            ),
        )

    def test_disabled_remounted_caller_is_actionable_but_stale_generation_is_not(self):
        self.prepare(caller_state="active")
        self.assertEqual(self.review(status=200)["grant_status"], "missing")
        disable_plugin(**self.lifecycle)
        self.review(status=503, detail="Remote tool setup is unavailable.")
        self.remount()
        self.review(status=409, detail="remote_catalog_caller_unavailable")

    def test_unreadable_runtime_evidence_is_generic_and_does_not_disclose_failure(self):
        self.prepare(caller_state="active")
        with patch.object(
            self.profiles.remote_tools._authority._options,
            "_published_inputs",
            side_effect=ValueError(PRIVATE),
        ):
            self.review(status=503, detail="Remote tool setup is unavailable.")
