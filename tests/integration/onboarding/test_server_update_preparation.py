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
        session._closed = False
        session._update_shutdown = None
        session._lifecycle_lock = threading.Lock()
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


@unittest.skipUnless(os.name == "posix", "Installed native Core process rehearsal")
class NativeUpdateShutdownTests(unittest.TestCase):
    @contextmanager
    def installed_pair(self, *, start_waiter=True, parent=None):
        import subprocess
        import sys
        from contextlib import ExitStack
        from unittest.mock import Mock

        from branespace.app.runtime.custody.application import application_child
        from branespace.app.runtime.web_shell.control import bind_installed_runtime_control
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import _Child
        from branespace.app.runtime.web_shell.protocol import receive_core_ready_v2_frame
        from branespace.app.runtime.web_shell.supervisor import WebShellSession
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        with tempfile.TemporaryDirectory(dir=parent) as directory, ExitStack() as stack:
            home = ensure_home(Path(directory) / "home")
            initialize_selected_core(home)
            runtime_lock = stack.enter_context(_acquire_installed_runtime_lock(home))
            storage_gate = stack.enter_context(ExitStack())
            native_storage = storage_gate.enter_context(personal_storage_runtime(home))
            core_listener = stack.enter_context(socket.socket())
            shell_listener = stack.enter_context(socket.socket())
            for listener in (core_listener, shell_listener):
                listener.bind(("127.0.0.1", 0))
            shell_listener.listen()
            metadata = InstalledRuntimeMetadata.create(shell_port=shell_listener.getsockname()[1])
            persist_installed_runtime_metadata(home, metadata)
            lifetime = str(uuid4())
            local, remote = socket.socketpair()
            stack.enter_context(local)
            stack.enter_context(remote)
            local.settimeout(2)
            ready_read, ready_write = os.pipe()
            death_read, death_write = os.pipe()
            owned = {ready_read, ready_write, death_read, death_write}
            children = []
            session = waiter = None
            log = stack.enter_context((Path(directory) / "core.log").open("w+b"))
            root = Path(__file__).resolve().parents[3]
            try:
                core = subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys; from branespace.app.runtime.web_shell.core_child import _core_child_main; "
                        "sys.exit(_core_child_main())",
                        "--home",
                        str(home),
                        "--listen-fd",
                        str(core_listener.fileno()),
                        "--ready-fd",
                        str(ready_write),
                        "--parent-death-fd",
                        str(death_read),
                        "--control-fd",
                        str(remote.fileno()),
                        "--shell-port",
                        str(metadata.shell_port),
                        "--installation-id",
                        metadata.installation_id,
                        "--supervisor-lifetime-id",
                        lifetime,
                        "--plugin-source-root",
                        str(root / "plugins"),
                    ],
                    cwd=root,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    **application_child(
                        dict(os.environ),
                        descriptors=(
                            core_listener.fileno(),
                            ready_write,
                            death_read,
                            remote.fileno(),
                        ),
                    ),
                    start_new_session=True,
                )
                children.append(_Child("Core", core, death_write, Mock(), Mock(), local))
                owned.remove(death_write)
                for descriptor in (ready_write, death_read):
                    owned.remove(descriptor)
                    os.close(descriptor)
                remote.close()
                owned.remove(ready_read)
                receive_core_ready_v2_frame(
                    ready_read, shell_origin=metadata.shell_origin, timeout_seconds=10.0
                )
                shell_read, shell_write = os.pipe()
                owned.update((shell_read, shell_write))
                # This fixture child models the Shell's parent-liveness EOF exit;
                # the actual assembled Core and its native controls run unchanged.
                shell = subprocess.Popen(
                    [sys.executable, "-B", "-c", "import sys; sys.stdin.buffer.read()"],
                    stdin=shell_read,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    **application_child(dict(os.environ)),
                    start_new_session=True,
                )
                children.append(_Child("Shell", shell, shell_write, Mock(), Mock()))
                owned.remove(shell_write)
                owned.remove(shell_read)
                os.close(shell_read)
                materialized = Path(directory) / "materialized"
                materialized.mkdir(mode=0o700)
                session = WebShellSession(
                    children=children,
                    materialized=Mock(),
                    runtime_parent=materialized,
                    core_listener=core_listener,
                    shell_listener=shell_listener,
                    runtime_lock=runtime_lock,
                    control_listener=bind_installed_runtime_control(home),
                    shell_origin=metadata.shell_origin,
                    spec=SimpleNamespace(app_home=home),
                    release=Mock(),
                    installation_id=metadata.installation_id,
                    supervisor_lifetime_id=lifetime,
                    storage_runtime_gate=storage_gate,
                    native_storage_custody=native_storage,
                )
                if start_waiter:
                    waiter = threading.Thread(target=session.wait, daemon=True)
                    waiter.start()
                yield home, session, waiter, core, shell
            finally:
                for child in children:
                    if child.process.poll() is None:
                        child.process.kill()
                    child.process.wait(timeout=2)
                if session is not None:
                    session.stop()
                for child in children:
                    with suppress(OSError):
                        os.close(child.parent_liveness_descriptor)
                for descriptor in owned:
                    with suppress(OSError):
                        os.close(descriptor)
                if waiter is not None:
                    waiter.join(timeout=2)
                    self.assertFalse(waiter.is_alive())

    def test_exact_stop_survives_lost_reply_and_keeps_supervisor_custody(self):
        from branespace.app.runtime.web_shell.control import (
            WebShellUpdateRequest,
            _connect_control,
            request_installed_runtime_control,
            send_control_payload,
        )
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with self.installed_pair() as (home, session, waiter, core, shell):
            initial = request_installed_runtime_control(
                home, WebShellUpdateRequest(str(uuid4()), "inspect_update")
            )
            request = WebShellUpdateRequest(
                str(uuid4()), "prepare_update", initial.generation_id, str(uuid4()), "a" * 64
            )
            request_installed_runtime_control(home, request)
            inspect = replace(request, operation="inspect_update")
            deadline = time.monotonic() + 5
            while True:
                state = request_installed_runtime_control(home, inspect).state
                if state != "preparing" or time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
            self.assertEqual(state, "ready")
            stop = replace(request, operation="stop_update")
            with _connect_control(home, 2.0) as channel:
                send_control_payload(channel, stop.to_payload())
            deadline = time.monotonic() + 10
            while True:
                state = request_installed_runtime_control(home, inspect).state
                if state == "stopped" or time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
            self.assertEqual(state, "stopped")
            self.assertEqual(core.poll(), 77)
            self.assertEqual(shell.poll(), 0)
            self.assertTrue(waiter.is_alive())
            self.assertFalse(session._closed)
            self.assertEqual(request_installed_runtime_control(home, stop).state, "stopped")
            self.assertEqual(
                request_installed_runtime_control(
                    home, replace(stop, generation_id=str(uuid4()))
                ).state,
                "unavailable",
            )
            self.assertEqual(
                request_installed_runtime_control(
                    home, replace(stop, operation="cancel_update")
                ).state,
                "unavailable",
            )
            with (
                self.assertRaises(WebShellRuntimeAlreadyActiveError),
                _acquire_installed_runtime_lock(home),
            ):
                pass
            with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(home):
                pass
