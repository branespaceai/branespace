"""Reversible update admission through the assembled personal server."""

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.bootstrap.home.paths import ensure_home


class ServerUpdatePreparationTests(unittest.TestCase):
    @contextmanager
    def server(self):
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "home")
            initialize_selected_core(home)
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="disposable-update-proof",
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=(Path(__file__).resolve().parents[3] / "plugins",),
                )
            with TestClient(
                app, headers={"Authorization": "Bearer disposable-update-proof"}
            ) as client:
                yield client, app.state.update_preparation

    def test_idle_server_seals_requests_and_cancel_restores_them(self):
        with self.server() as (client, owner):
            hold = client.portal.call(owner.pause_for_update)
            self.assertTrue(client.portal.call(owner.prepare_for_update, hold))
            self.assertTrue(client.portal.call(owner.update_pause_settled, hold))
            self.assertEqual(client.get("/api/v1/events").status_code, 503)
            client.portal.call(owner.resume_after_update, hold)
            response = client.get("/api/v1/events")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNone(response.json()["database_error"])
            # A new preparation still works after a cancelled update.
            second = client.portal.call(owner.pause_for_update)
            self.assertTrue(client.portal.call(owner.prepare_for_update, second))
            # Leave the hold sealed: ordinary lifespan shutdown must settle it.

    def test_issued_http_command_postpones_update_and_commits_once(self):
        entered, release = threading.Event(), threading.Event()
        original = AppAgentSessionEndpoint.create

        def delayed(endpoint, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Disposable command did not settle.")
            return original(endpoint, **kwargs)

        with self.server() as (client, owner), ThreadPoolExecutor(max_workers=1) as executor:
            headers = {"Idempotency-Key": str(uuid4())}
            try:
                with patch.object(AppAgentSessionEndpoint, "create", delayed):
                    pending = executor.submit(
                        client.post, "/api/v1/agent-sessions", headers=headers, json={}
                    )
                    self.assertTrue(entered.wait(2))
                    hold = client.portal.call(owner.pause_for_update)
                    refused = client.post(
                        "/api/v1/agent-sessions", headers={"Idempotency-Key": str(uuid4())}, json={}
                    )
                    self.assertEqual(refused.status_code, 503, refused.text)
                    self.assertFalse(client.portal.call(owner.prepare_for_update, hold))
                    self.assertFalse(pending.done())
                    response = client.get("/api/v1/events")
                    self.assertEqual(response.status_code, 200, response.text)
                    release.set()
                    created = pending.result(timeout=3)
                    self.assertEqual(created.status_code, 201, created.text)
                duplicate = client.post("/api/v1/agent-sessions", headers=headers, json={})
                self.assertEqual(duplicate.status_code, 200, duplicate.text)
                self.assertEqual(duplicate.json()["session"], created.json()["session"])
                hold = client.portal.call(owner.pause_for_update)
                self.assertTrue(client.portal.call(owner.prepare_for_update, hold))
                client.portal.call(owner.resume_after_update, hold)
            finally:
                release.set()
