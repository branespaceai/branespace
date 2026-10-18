"""Reversible update admission through the assembled personal server."""

import os
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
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
                self.home = home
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

    @contextmanager
    def native_control(self, client):
        from branespace.app.runtime.web_shell.control import bind_installed_runtime_control
        from branespace.app.runtime.web_shell.core_child import _start_core_control_server
        from branespace.app.runtime.web_shell.supervisor import WebShellSession

        left, right = socket.socketpair()
        right.settimeout(2)
        listener = bind_installed_runtime_control(self.home)
        session = object.__new__(WebShellSession)
        session._control_listener = listener
        session._shutdown_requested = threading.Event()
        session._lock = threading.Lock()
        session._children = [
            SimpleNamespace(
                role="Core",
                control=right,
                process=SimpleNamespace(poll=lambda: None),
            )
        ]
        core_thread = _start_core_control_server(left, app=client.app)
        public_thread = threading.Thread(target=session._serve_control, daemon=True)
        public_thread.start()
        try:
            yield
        finally:
            session._shutdown_requested.set()
            listener.close()
            for channel in (right, left):
                with suppress(OSError):
                    channel.shutdown(socket.SHUT_RDWR)
                channel.close()
            public_thread.join(timeout=2)
            core_thread.join(timeout=2)
            self.assertFalse(public_thread.is_alive())
            self.assertFalse(core_thread.is_alive())

    @unittest.skipUnless(os.name == "posix", "Unix native control rehearsal")
    def test_native_two_hop_lost_acknowledgement_is_inspectable_and_cancelled_exactly(self):
        from branespace.app.runtime.web_shell.control import (
            WebShellUpdateRequest,
            _connect_control,
            request_installed_runtime_control,
            send_control_payload,
        )

        with self.server() as (client, owner), self.native_control(client):
            inspect = WebShellUpdateRequest(str(uuid4()), "inspect_update")
            initial = request_installed_runtime_control(self.home, inspect)
            self.assertEqual(initial.state, "idle")
            self.assertEqual(initial.generation_id, owner.generation_id)
            prepare = WebShellUpdateRequest(
                str(uuid4()),
                "prepare_update",
                initial.generation_id,
                str(uuid4()),
                "a" * 64,
            )
            # The first request is sent but its acknowledgement is discarded.
            with _connect_control(self.home, 2.0) as channel:
                send_control_payload(channel, prepare.to_payload())
            deadline = time.monotonic() + 3
            while True:
                observed = request_installed_runtime_control(
                    self.home, replace(prepare, operation="inspect_update", request_id=str(uuid4()))
                )
                if observed.state != "preparing" or time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
            self.assertEqual(observed.state, "ready")
            self.assertEqual(client.get("/api/v1/events").status_code, 503)
            repeated = request_installed_runtime_control(
                self.home, replace(prepare, request_id=str(uuid4()))
            )
            self.assertEqual(repeated.state, "ready")
            self.assertEqual(len(owner._native_attempts), 1)
            wrong = request_installed_runtime_control(
                self.home, replace(prepare, operation="cancel_update", selection_digest="b" * 64)
            )
            self.assertEqual(wrong.state, "unavailable")
            cancelled = request_installed_runtime_control(
                self.home, replace(prepare, operation="cancel_update", request_id=str(uuid4()))
            )
            self.assertEqual(cancelled.state, "cancelled")
            response = client.get("/api/v1/events")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNone(response.json()["database_error"])
            repeated = request_installed_runtime_control(self.home, prepare)
            self.assertEqual(repeated.state, "cancelled")
