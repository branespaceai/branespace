"""Reversible update admission through the assembled personal server."""

import os
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout, suppress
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


class InstalledRecordPreparationTests(unittest.TestCase):
    """Real selected storage and native Core preparation; OS manager is a test seam."""

    def setUp(self):
        import sys

        from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )
        from tests.integration.domain_records.test_plugin_record_activation import (
            SQLiteRecordSchemaPreparationTests,
        )

        # macOS's long default temporary prefix exceeds AF_UNIX's path bound.
        with patch.object(
            tempfile, "tempdir", "/tmp" if os.name == "posix" else tempfile.gettempdir()
        ):
            SQLiteRecordSchemaPreparationTests.setUp(self)
        self._catalog_count = lambda: SQLiteRecordSchemaPreparationTests.catalog_count(self)
        user = self.home.parent / "desktop-user"
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import ensure_private_home

            ensure_private_home(user, ())
            self.paths = ServicePaths(self.home, user, "win32", user / "AppData/Local")
        else:
            user.mkdir(mode=0o700)
            self.paths = ServicePaths(self.home, user)
        self.paths.prepare()
        metadata = persist_installed_runtime_metadata(
            self.home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        self.selection = DesktopSelection(
            WebShellLaunchSpec(
                compatibility_record_path=user / "release.json",
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                compatibility_lock_path=user / "lock.json",
                shell_archive_path=user / "shell.tar.gz",
                core_wheel_path=user / "core.whl",
                integration_contract_path=user / "contract.md",
                app_home=self.home,
                plugin_source_roots=(self.sources,),
            ),
            metadata.installation_id,
            Path(sys.executable).absolute(),
        )
        save(self.paths, self.selection)
        self.stops = self.starts = 0
        self.before_stop = lambda: None
        self.after_stop = lambda: None
        self.after_start = lambda: None

    def cli(self):
        import io

        from branespace.app.cli.main import main

        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(
                [
                    "plugins",
                    "activate",
                    self.plugin_id,
                    "--home",
                    str(self.home),
                    "--plugin-source-root",
                    str(self.sources),
                ]
            )
        return code, output.getvalue(), errors.getvalue()

    @contextmanager
    def installed(self):
        from unittest.mock import Mock

        from branespace.app.runtime.custody import record_activation
        from branespace.app.runtime.desktop import management
        from branespace.app.runtime.desktop.selection import DesktopSelection
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        server = ExitStack()
        self.addCleanup(server.close)
        server.enter_context(personal_storage_runtime(self.home))
        with patch(
            "branespace.app.server.application.main._generate_http_command_authority_secret",
            return_value="disposable-record-preparation",
        ):
            app = create_server_app(app_home=self.home, plugin_source_roots=(self.sources,))
        client = server.enter_context(
            TestClient(app, headers={"Authorization": "Bearer disposable-record-preparation"})
        )
        server.enter_context(ServerUpdatePreparationTests.native_control(self, client))
        running = True

        def stop(paths):
            nonlocal running
            self.assertEqual(paths, self.paths)
            self.assertEqual(client.get("/api/v1/events").status_code, 503)
            self.assertEqual(self._catalog_count(), 0)
            self.before_stop()
            self.stops += 1
            server.close()
            running = False
            self.after_stop()

        def start(paths, manager):
            self.assertEqual(paths, self.paths)
            # Restart admission must happen after exclusive maintenance releases.
            with (
                personal_storage_runtime(self.home, require_existing=True),
                self.storage.runtime_session(readonly=True) as session,
                session.read_snapshot(),
            ):
                session.record_fields.require_prepared(self.request)
            self.starts += 1
            self.after_start()

        with (
            patch.object(record_activation, "paths_for", return_value=self.paths),
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "manager", return_value=Mock()),
            patch.object(management, "_runner_active", side_effect=lambda _: running),
            patch.object(management, "_origin", return_value="http://127.0.0.1:49152"),
            patch.object(management, "_stop", side_effect=stop),
            patch.object(management, "_start", side_effect=start),
        ):
            try:
                yield client, app.state.update_preparation
            finally:
                server.close()

    def test_cli_prepares_idle_service_then_restarts_with_current_activation(self):
        from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin

        with self.installed():
            code, output, errors = self.cli()
        self.assertEqual(code, 0, output + errors)
        self.assertEqual((self.stops, self.starts), (1, 1))
        self.assertGreater(self._catalog_count(), 0)
        result = activate_plugin(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
        )
        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)
        # A fresh assembled Core can load the prepared activation; it performs no DDL.
        with (
            TestClient(create_server_app(app_home=self.home, plugin_source_roots=(self.sources,))),
            self.storage.runtime_session(readonly=True) as session,
            session.read_snapshot(),
        ):
            session.record_fields.require_prepared(self.request)

    def test_active_work_postpones_without_stop_and_reopens_intake(self):
        with (
            self.installed() as (client, owner),
            patch.object(owner._computer, "has_active_work", return_value=True),
        ):
            code, output, errors = self.cli()
            self.assertEqual(code, 1, output + errors)
            self.assertIn("postpones plugin activation", errors)
            self.assertEqual(client.get("/api/v1/events").status_code, 200)
            self.assertEqual((self.stops, self.starts), (0, 0))
            self.assertEqual(self._catalog_count(), 0)

    def test_changed_declaration_after_stop_never_prepares_or_restarts(self):
        import json

        from branespace.app.runtime.desktop.runner import read_state

        def change():
            path = self.sources / "catalog_item/plugin.json"
            value = json.loads(path.read_text())
            value["name"] = "Changed after inspection"
            path.write_text(json.dumps(value))

        self.after_stop = change
        with self.installed():
            code, output, errors = self.cli()
        self.assertEqual(code, 1, output + errors)
        self.assertIn("changed before record schema preparation", errors)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertEqual(self._catalog_count(), 0)
        self.assertEqual(read_state(self.paths)["reason"], "plugin_preparation_failed")

    def test_another_runtime_prevents_ddl_after_service_stop(self):
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        other = ExitStack()
        self.addCleanup(other.close)
        self.after_stop = lambda: other.enter_context(personal_storage_runtime(self.home))
        with self.installed():
            code, output, errors = self.cli()
        self.assertEqual(code, 1, output + errors)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertEqual(self._catalog_count(), 0)

    def test_stopped_instance_needs_no_desktop_registration(self):
        from branespace.app.runtime.custody import record_activation
        from branespace.app.runtime.desktop import management

        self.paths.selection.unlink()
        with (
            patch.object(record_activation, "paths_for", return_value=self.paths),
            patch.object(management, "_stop") as stop,
            patch.object(management, "_start") as start,
        ):
            code, output, errors = self.cli()
        self.assertEqual(code, 0, output + errors)
        self.assertGreater(self._catalog_count(), 0)
        stop.assert_not_called()
        start.assert_not_called()

    @contextmanager
    def registered_without_core(self, *, starting=False):
        from unittest.mock import Mock

        from branespace.app.runtime.custody import record_activation
        from branespace.app.runtime.desktop import management
        from branespace.app.runtime.desktop.selection import DesktopSelection

        with (
            patch.object(record_activation, "paths_for", return_value=self.paths),
            patch.object(DesktopSelection, "verify_release"),
            patch.object(management, "manager", return_value=Mock()),
            patch.object(management, "_runner_active", return_value=starting),
            patch.object(management, "_origin", return_value=None),
            patch.object(management, "_stop") as stop,
            patch.object(management, "_start") as start,
        ):
            yield
        stop.assert_not_called()
        start.assert_not_called()

    def test_registered_starting_service_postpones_before_runtime_gate_exists(self):
        with self.registered_without_core(starting=True):
            code, output, errors = self.cli()
        self.assertEqual(code, 1, output + errors)
        self.assertIn("not ready for preparation", errors)
        self.assertEqual(self._catalog_count(), 0)

    def test_pending_update_review_prevents_plugin_maintenance(self):
        from branespace.app.runtime.desktop.runner import UPDATE_REVIEW_PENDING, read_state, record

        record(self.paths, "needs_attention", attempts=[], reason=UPDATE_REVIEW_PENDING)
        with self.registered_without_core():
            code, output, errors = self.cli()
        self.assertEqual(code, 1, output + errors)
        self.assertEqual(self._catalog_count(), 0)
        self.assertEqual(read_state(self.paths)["reason"], UPDATE_REVIEW_PENDING)

    def test_registered_stopped_service_excludes_startup_and_remains_stopped(self):
        from branespace.app.runtime.custody import record_activation
        from branespace.app.runtime.desktop.files import is_locked

        prepare = record_activation.prepare_record_schema_under_maintenance

        def guarded_preparation(**kwargs):
            self.assertTrue(is_locked(self.paths.directory / "runner.lock"))
            return prepare(**kwargs)

        with (
            self.registered_without_core(),
            patch.object(
                record_activation,
                "prepare_record_schema_under_maintenance",
                side_effect=guarded_preparation,
            ),
        ):
            code, output, errors = self.cli()
        self.assertEqual(code, 0, output + errors)
        self.assertGreater(self._catalog_count(), 0)
        self.assertFalse(is_locked(self.paths.directory / "runner.lock"))

    def test_unconfirmed_stop_does_not_prepare_or_restart(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError
        from branespace.app.runtime.desktop.runner import read_state

        def unknown_stop():
            raise DesktopServiceError("service_stop_unverified")

        self.after_stop = unknown_stop
        with self.installed():
            code, output, errors = self.cli()
        self.assertEqual(code, 1, output + errors)
        self.assertEqual((self.stops, self.starts), (1, 0))
        self.assertEqual(self._catalog_count(), 0)
        self.assertEqual(read_state(self.paths)["reason"], "plugin_preparation_failed")

    def test_failed_restart_preserves_activation_without_replaying_preparation(self):
        from branespace.app.runtime.desktop.files import DesktopServiceError
        from branespace.app.runtime.desktop.runner import read_state
        from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin

        def unknown_start():
            raise DesktopServiceError("service_start_unverified")

        self.after_start = unknown_start
        with self.installed():
            code, output, errors = self.cli()
        self.assertEqual(code, 1, output + errors)
        self.assertEqual((self.stops, self.starts), (1, 1))
        self.assertGreater(self._catalog_count(), 0)
        self.assertEqual(read_state(self.paths)["reason"], "plugin_preparation_failed")
        result = activate_plugin(
            home=self.home,
            plugin_id=self.plugin_id,
            plugin_source_roots=(self.sources,),
            command_origin="local.cli",
        )
        self.assertTrue(result.activated)
        self.assertTrue(result.already_activated)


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
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec, _Child
        from branespace.app.runtime.web_shell.protocol import receive_core_ready_v2_frame
        from branespace.app.runtime.web_shell.supervisor import WebShellSession
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        with tempfile.TemporaryDirectory(dir=parent) as directory, ExitStack() as stack:
            t_start = time.monotonic()
            home = ensure_home(Path(directory) / "home")
            initialize_selected_core(home)
            t_initialized = time.monotonic()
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
                try:
                    receive_core_ready_v2_frame(
                        ready_read, shell_origin=metadata.shell_origin, timeout_seconds=25.0
                    )
                except Exception as exc:
                    log.flush()
                    log.seek(0)
                    raw_log = log.read(8192).decode("utf-8", errors="replace")
                    markers = [
                        token
                        for token in ("Traceback", "Error", "PermissionError", "EACCES", "OSError")
                        if token in raw_log
                    ]
                    raise RuntimeError(
                        f"installed_pair Core ready failed (init={t_initialized - t_start:.2f}s, "
                        f"total={time.monotonic() - t_start:.2f}s, exit={core.poll()}, "
                        f"exc={type(exc).__name__}, markers={markers})"
                    ) from exc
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
                    # Release verification is a fixture seam here; keep the same
                    # complete launch coordinates consumed by the real supervisor.
                    spec=WebShellLaunchSpec(
                        compatibility_record_path=Path(directory) / "release/record.json",
                        expected_compatibility_record_sha256="sha256:" + "a" * 64,
                        compatibility_lock_path=Path(directory) / "release/lock.json",
                        shell_archive_path=Path(directory) / "release/shell.tar.gz",
                        core_wheel_path=Path(directory) / "release/core.whl",
                        integration_contract_path=Path(directory) / "release/contract.md",
                        app_home=home,
                        plugin_source_roots=(root / "plugins",),
                    ),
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
