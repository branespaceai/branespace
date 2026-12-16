"""Personal CLI/local HTTP workflows over real selected stores and registry HTTP."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.extensions.plugin_registry_sources.composition import (
    AppPluginRegistrySourceEndpoint,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.extensions.registry_sources import (
    test_plugin_registry_source_services as registry_documents,
)
from tests.integration.substrate.restore.native import fixture as postgres_fixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate import cli as cli_support

API = "/api/v1/plugin-registries"
REGISTRY_ID = "example.selected.registry"

_PG_INSPECT = """
import json, os, sys
from types import SimpleNamespace
from unittest.mock import patch
from branespace.app.cli.main import main
from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
from branespace.data_layer.postgresql.extensions.composition import PostgreSQLPluginConfigurationProofProvider
home, source_id, public = sys.argv[1:]
values = json.loads(public)
store_id = values.pop('store_id')
destination = PostgreSQLDestination(
    **values, password=lambda: os.environ['BRANESPACE_REGISTRY_PROOF_PASSWORD'],
    local_tcp=True,
)
provider = PostgreSQLPluginConfigurationProofProvider(destination, store_id)
selected = SimpleNamespace(plugin_configuration_storage=lambda: provider, close=lambda: None)
with patch('branespace.app.cli.main.select_core_storage', return_value=selected):
    raise SystemExit(main(['plugin-registries', 'inspect', source_id, '--home', home]))
"""


class LoopbackRegistry:
    """Anonymous metadata only; no provider effect or plugin acquisition exists."""

    def __init__(self):
        self.requests = []
        registry = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                registry.requests.append((self.path, self.headers.get("Authorization") is not None))
                if self.path == "/.well-known/branespace-registry.json":
                    value = registry_documents._discovery(
                        origin=registry.origin, registry_id=REGISTRY_ID
                    )
                elif self.path.startswith("/api/registry/v1/plugins?"):
                    value = registry_documents._catalog_page()
                else:
                    self.send_error(404)
                    return
                body = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.05), daemon=True
        )

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise AssertionError("Disposable registry listener did not settle.")


class RegistryWorkflow:
    run_cli = cli_support.LocalCliTestCase.run_cli

    def prepare_workflow(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "personal"
        initialize_selected_core(self.home)
        selected = self.enterContext(select_core_storage(self.home))
        self.local_storage = selected.plugin_configuration_storage()
        self.registry = self.enterContext(LoopbackRegistry())
        self.token = secrets.token_urlsafe(32)
        self.headers = {"Authorization": "Bearer " + self.token}

    def client(self):
        # Every call constructs a fresh endpoint and opens new native sessions.
        # PG uses only the explicit proof selection installed by its fixture.
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(KernelStatus(checks=())),
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=self.token, authority_scope=f"app_home:{self.home}"
                ),
                plugin_registry_source_endpoint=AppPluginRegistrySourceEndpoint(app_home=self.home),
            )
        )
        return TestClient(app)

    def cli(self, action, *arguments, success=True):
        args = ["plugin-registries", action, *arguments]
        if action != "probe":
            args += ["--home", str(self.home)]
        code, stdout, stderr = self.run_cli(args)
        self.assertEqual(code, 0 if success else 1, stdout + stderr)
        if success:
            self.assertEqual(stderr, "")
        self.assertNotIn(registry_documents.ACTIVE_KEY, stdout + stderr)
        self.assertNotIn(self.token, stdout + stderr)
        return stdout

    @staticmethod
    def field(output, name):
        prefix = name + ": "
        return json.loads(
            next(line[len(prefix) :] for line in output.splitlines() if line.startswith(prefix))
        )

    def create_body(self, probe):
        return dict(
            kind="custom",
            base_url=self.registry.origin,
            allow_insecure_http=True,
            display_name="Selected registry",
            enabled=True,
            priority=10,
            expected_registry_id=probe["registry_id"],
            expected_identity_digest=probe["identity_digest"],
        )

    def subprocess_inspect(self, source_id):
        source_root = Path(__file__).resolve().parents[4]
        env = {**os.environ, "PYTHONPATH": str(source_root)}
        if self.storage is self.local_storage:
            arguments = [
                "-m",
                "branespace",
                "plugin-registries",
                "inspect",
                source_id,
                "--home",
                str(self.home),
            ]
        else:
            env["BRANESPACE_REGISTRY_PROOF_PASSWORD"] = self.runtime.password()
            public = {
                name: getattr(self.runtime, name)
                for name in ("host", "port", "database", "user", "namespace")
            }
            public["store_id"] = self.identity.store_id
            arguments = ["-c", _PG_INSPECT, str(self.home), source_id, json.dumps(public)]
        result = subprocess.run(
            [sys.executable, *arguments],
            cwd=source_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(registry_documents.ACTIVE_KEY, result.stdout)
        return result.stdout

    def assert_selected_events(self, expected_types):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            events = tuple(
                event
                for event in session.events.list_events()
                if event.source == "kernel.plugin_registry_sources"
            )
        self.assertEqual(tuple(event.event_type for event in events), expected_types)
        self.assertTrue(all(not authenticated for _, authenticated in self.registry.requests))
        self.assertFalse(any("coreVersion" in path for path, _ in self.registry.requests))
        if self.storage is not self.local_storage:
            with self.local_storage.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.registry_sources.list_records(
                        limit=101, after_source_id=None, include_deleted=True
                    ),
                    (),
                )

    def test_cli_add_reopens_through_authenticated_http_and_preserves_cas(self):
        self.assertIn("sources: none", self.cli("list"))
        self.assertEqual(self.registry.requests, [])
        probed = self.cli("probe", "--base-url", self.registry.origin, "--allow-insecure-http")
        created = self.cli(
            "add",
            "--kind",
            "custom",
            "--base-url",
            self.registry.origin,
            "--allow-insecure-http",
            "--display-name",
            "Selected registry",
            "--priority",
            "10",
            "--expected-registry-id",
            self.field(probed, "registry_id"),
            "--expected-identity-digest",
            self.field(probed, "identity_digest"),
        )
        source_id, revision = self.field(created, "source_id"), self.field(created, "revision")
        self.assertEqual(len(self.registry.requests), 2)
        self.assertEqual(self.field(self.cli("inspect", source_id), "revision"), revision)
        self.assertEqual(self.field(self.subprocess_inspect(source_id), "revision"), revision)
        with self.client() as client:
            before = len(self.registry.requests)
            rejected = client.get(f"{API}/{source_id}/catalog")
            self.assertEqual(rejected.status_code, 401)
            self.assertEqual(len(self.registry.requests), before)
            loaded = client.get(f"{API}/{source_id}", headers=self.headers)
            self.assertEqual(loaded.status_code, 200, loaded.text)
            self.assertEqual(loaded.json()["source"]["revision"], revision)
            catalog = client.get(f"{API}/{source_id}/catalog", headers=self.headers)
            self.assertEqual(catalog.status_code, 200, catalog.text)
            self.assertEqual(catalog.json()["items"][0]["plugin_id"], "ai.branespace.memory")
            self.assertFalse(catalog.json()["acquisition_available"])
            disabled = client.put(
                f"{API}/{source_id}",
                headers=self.headers,
                json={
                    "expected_revision": revision,
                    "display_name": "Disabled registry",
                    "enabled": False,
                    "priority": 20,
                },
            )
            self.assertEqual(disabled.status_code, 200, disabled.text)
            disabled_revision = disabled.json()["source"]["revision"]
        before = len(self.registry.requests)
        self.cli("catalog", source_id, success=False)
        self.assertEqual(len(self.registry.requests), before)
        enabled = self.cli(
            "replace",
            source_id,
            "--expected-revision",
            disabled_revision,
            "--display-name",
            "Reopened registry",
            "--priority",
            "5",
            "--enabled",
        )
        current_revision = self.field(enabled, "revision")
        with self.client() as client:
            stale = client.request(
                "DELETE",
                f"{API}/{source_id}",
                headers=self.headers,
                json={"expected_revision": revision},
            )
            self.assertEqual(stale.status_code, 409, stale.text)
            removed = client.request(
                "DELETE",
                f"{API}/{source_id}",
                headers=self.headers,
                json={"expected_revision": current_revision},
            )
            self.assertEqual(removed.status_code, 200, removed.text)
            self.assertEqual(removed.json()["source"]["status"], "deleted")
        self.assertEqual(self.field(self.cli("inspect", source_id), "status"), "deleted")
        self.assertEqual(self.field(self.subprocess_inspect(source_id), "status"), "deleted")
        self.assertIn("sources: none", self.cli("list"))
        self.assert_selected_events(
            tuple(
                "kernel.plugin_registry_source." + value
                for value in ("created", "replaced", "replaced", "deleted")
            )
        )

    def test_http_probe_add_reopens_through_cli_catalog_and_delete(self):
        with self.client() as client:
            probe = client.post(
                API + "/probe",
                headers=self.headers,
                json={
                    "base_url": self.registry.origin,
                    "allow_insecure_http": True,
                },
            )
            self.assertEqual(probe.status_code, 200, probe.text)
            created = client.post(
                API, headers=self.headers, json=self.create_body(probe.json()["probe"])
            )
            self.assertEqual(created.status_code, 200, created.text)
            source = created.json()["source"]
            self.assertNotIn(registry_documents.ACTIVE_KEY, created.text)
        catalog = self.cli("catalog", source["source_id"])
        self.assertIn("ai.branespace.memory", catalog)
        self.assertEqual(len(self.registry.requests), 4)
        self.cli("delete", source["source_id"], "--expected-revision", source["revision"])
        with self.client() as client:
            before = len(self.registry.requests)
            catalog = client.get(f"{API}/{source['source_id']}/catalog", headers=self.headers)
            self.assertEqual(catalog.status_code, 422, catalog.text)
            listed = client.get(API, headers=self.headers)
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["sources"], [])
            self.assertEqual(len(self.registry.requests), before)
        self.assert_selected_events(
            ("kernel.plugin_registry_source.created", "kernel.plugin_registry_source.deleted")
        )


class SQLiteSelectedRegistrySourceTests(RegistryWorkflow, unittest.TestCase):
    def setUp(self):
        self.prepare_workflow()
        self.storage = self.local_storage


class PostgreSQLSelectedRegistrySourceTests(
    RegistryWorkflow, postgres_fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.prepare_workflow()
        from branespace.data_layer.postgresql.extensions.composition import (
            PostgreSQLPluginConfigurationProofProvider,
        )

        self.storage = PostgreSQLPluginConfigurationProofProvider(
            self.runtime, self.identity.store_id
        )
        selection = SimpleNamespace(
            plugin_configuration_storage=lambda: self.storage, close=lambda: None
        )
        self.enterContext(
            patch("branespace.app.cli.main.select_core_storage", return_value=selection)
        )
        self.enterContext(
            patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
                return_value=nullcontext(selection),
            )
        )
