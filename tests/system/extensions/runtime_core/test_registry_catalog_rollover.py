"""Real finite Registry read overlapping a managed Core generation rollover."""

from __future__ import annotations

import base64
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx

from tests.unit.app.development import (
    test_development_supervisor_process as development_fixture,
)

PLUGIN_ID = "ai.branespace.core.remote_tool_catalog_caller"


class RegistryCatalogRolloverTests(unittest.TestCase):
    def test_finite_registry_catalog_completes_before_managed_rollover(self):
        entered = threading.Event()
        release = threading.Event()
        observations = {
            "delay_next_read": False,
            "delayed_catalog_requests": 0,
            "delayed_catalog_finished": False,
        }

        class Registry(BaseHTTPRequestHandler):
            def do_GET(handler):
                path = urlsplit(handler.path).path
                origin = f"http://127.0.0.1:{handler.server.server_port}"
                delayed = False
                if path == "/.well-known/branespace-registry.json":
                    body = _registry_discovery(origin)
                elif path == "/api/registry/v1/plugins":
                    delayed = observations["delay_next_read"]
                    if delayed:
                        observations["delayed_catalog_requests"] += 1
                        entered.set()
                        if not release.wait(8):
                            handler.send_error(504)
                            return
                    body = {"items": [], "page": 1, "pageSize": 12, "total": 0, "totalPages": 1}
                else:
                    handler.send_error(404)
                    return
                encoded = json.dumps(body).encode()
                handler.send_response(200)
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Length", str(len(encoded)))
                handler.end_headers()
                try:
                    handler.wfile.write(encoded)
                    if delayed:
                        observations["delayed_catalog_finished"] = True
                except BrokenPipeError:
                    observations["catalog_broken_pipe"] = True

            def log_message(handler, *args):
                pass

        registry = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
        server_thread = threading.Thread(target=registry.serve_forever, daemon=True)
        server_thread.start()
        self.addCleanup(registry.server_close)
        self.addCleanup(server_thread.join, timeout=2)
        self.addCleanup(registry.shutdown)
        self.addCleanup(release.set)
        origin = f"http://127.0.0.1:{registry.server_port}"
        original_post = httpx.Client.post
        core_read = None
        timer = None

        def intercepted_post(client, url, **kwargs):
            nonlocal core_read, timer
            if str(url) != f"/api/v1/plugins/{PLUGIN_ID}/enable":
                return original_post(client, url, **kwargs)
            headers = kwargs["headers"]
            source = self._configure_registry(client, original_post, origin, headers)
            catalog_path = f"/api/v1/plugin-registries/{source}/catalog"
            preflight = client.get(catalog_path, headers=headers)
            self.assertEqual(preflight.status_code, 200, preflight.text)
            self.assertEqual(preflight.json()["items"], [])
            observations["delay_next_read"] = True

            def read_catalog():
                try:
                    with httpx.Client(base_url=str(client.base_url), timeout=10) as reader:
                        response = reader.get(catalog_path, headers=headers)
                        observations["catalog_status"] = response.status_code
                        observations["catalog_no_store"] = response.headers.get("cache-control")
                        observations["catalog_items"] = response.json().get("items")
                except Exception as exc:
                    observations["catalog_error"] = type(exc).__name__

            core_read = threading.Thread(target=read_catalog, daemon=True)
            core_read.start()
            self.assertTrue(entered.wait(5), "Core catalog GET did not reach the Registry")
            self.assertFalse(release.is_set())
            response = original_post(client, url, **kwargs)
            observations["enable_status"] = response.status_code
            observations["enable_reconciliation"] = response.json().get("runtime_reconciliation")
            observations["catalog_finished_at_enable_response"] = observations[
                "delayed_catalog_finished"
            ]
            # Reuse the real CLI fixture's lifecycle and browser renewal without
            # replacing any Core transport, policy, or server implementation.
            # This finite read exceeds the original one-second drain budget.
            timer = threading.Timer(2.5, release.set)
            timer.start()
            return response

        lifecycle = development_fixture.DevelopmentSupervisorProcessTests()
        self.addCleanup(lifecycle.doCleanups)
        try:
            with patch.object(httpx.Client, "post", new=intercepted_post):
                lifecycle._assert_real_cli_rollover(PLUGIN_ID, operations=("install", "enable"))
        finally:
            release.set()
            if timer is not None:
                timer.join(timeout=3)
            if core_read is not None:
                core_read.join(timeout=10)
                self.assertFalse(core_read.is_alive(), "catalog read outlived the fixture")
        self.assertEqual(observations.get("catalog_status"), 200, observations)
        self.assertEqual(observations.get("catalog_no_store"), "no-store")
        self.assertEqual(observations.get("catalog_items"), [])
        self.assertNotIn("catalog_error", observations)
        self.assertNotIn("catalog_broken_pipe", observations)
        self.assertEqual(observations["delayed_catalog_requests"], 1)
        self.assertTrue(observations["delayed_catalog_finished"])
        self.assertFalse(observations["catalog_finished_at_enable_response"])
        self.assertEqual(observations["enable_status"], 200)
        self.assertEqual(observations["enable_reconciliation"], "managed_reconnect")

    def _configure_registry(self, client, post, origin, headers):
        probed = post(
            client,
            "/api/v1/plugin-registries/probe",
            headers=headers,
            json={"base_url": origin, "allow_insecure_http": True},
        )
        self.assertEqual(probed.status_code, 200, probed.text)
        identity = probed.json()["probe"]
        created = post(
            client,
            "/api/v1/plugin-registries",
            headers=headers,
            json={
                "kind": "custom",
                "base_url": origin,
                "allow_insecure_http": True,
                "display_name": "Disposable delayed Registry",
                "enabled": True,
                "priority": 10,
                "expected_registry_id": identity["registry_id"],
                "expected_identity_digest": identity["identity_digest"],
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        return created.json()["source"]["source_id"]


def _registry_discovery(origin):
    return {
        "protocol": "ai.branespace.registry",
        "protocolVersion": "1.0",
        "id": "test.registry.rollover",
        "name": "Disposable delayed Registry",
        "origin": origin,
        "apiBaseUrl": origin + "/api/registry/v1",
        "catalogSnapshotUrl": origin + "/api/registry/v1/catalog/snapshot",
        "publicKeys": [
            {
                "id": "fixture-key",
                "algorithm": "ed25519",
                "publicKey": base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("="),
                "status": "active",
            }
        ],
        "capabilities": ["search", "packages"],
        "anonymousAccess": True,
        "generatedAt": "2026-09-27T12:00:00.000Z",
    }
