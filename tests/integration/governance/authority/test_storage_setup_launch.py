"""Native setup owner over a real loopback listener, before any Core database."""

import asyncio
import http.client
import json
import os
import queue
import signal
import socket
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from branespace.app.runtime.storage.selection import selected_core_binding
from branespace.app.runtime.storage_setup.admission import is_storage_setup_launch
from branespace.app.runtime.storage_setup.native_control import storage_setup_control
from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
from branespace.app.runtime.web_shell.control import (
    WebShellControlRequest,
    bind_installed_runtime_control,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.supervisor import (
    WebShellLaunchError,
    WebShellRuntimeAlreadyActiveError,
    _acquire_installed_runtime_lock,
)
from branespace.app.server.application.storage_setup import run_storage_setup_server
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.surfaces.http.features.governance.storage_setup.routes import (
    get_storage_setup_services,
)

ORIGIN = "http://127.0.0.1:39281"


class StorageSetupLaunchTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(temporary).resolve() / "home"
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.addCleanup(self.listener.close)
        self.port = self.listener.getsockname()[1]
        self.live = threading.Event()
        self.live.set()
        self.launched = queue.Queue()
        self.results = queue.Queue()

    def start(self, sink=None, *, native_control=False):
        def run():
            try:
                with ExitStack() as stack:
                    cancelled = threading.Event()
                    if native_control:
                        ensure_home(self.home)
                        stack.callback(_acquire_installed_runtime_lock(self.home).close)
                        control = bind_installed_runtime_control(self.home)
                        stack.callback(control.close)
                        cancelled = stack.enter_context(storage_setup_control(control, ORIGIN))
                    self.results.put(
                        run_storage_setup_server(
                            home=self.home,
                            listener=self.listener,
                            shell_origin=ORIGIN,
                            launch_sink=sink or self.launched.put,
                            is_alive=lambda: self.live.is_set() and not cancelled.is_set(),
                        )
                    )
            except BaseException as error:
                self.results.put(error)

        self.thread = threading.Thread(target=run)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.live.clear()
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive(), "setup owner did not stop")

    def post(self, operation, body, token=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        headers = {
            "Host": f"127.0.0.1:{self.port}",
            "Branespace-Shell-Host": urlsplit(ORIGIN).netloc,
            "Origin": ORIGIN,
            "Content-Type": "application/json",
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        try:
            connection.request(
                "POST", f"/api/v1/storage-setup/{operation}", json.dumps(body), headers
            )
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def snapshot(self, token):
        # Fresh native storage and its private vault can take longer on Windows.
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            status, snapshot = self.post("inspect", {}, token)
            self.assertEqual(status, 200)
            if snapshot["operation"]["state"] != "running":
                return snapshot
            time.sleep(0.02)
        self.fail("setup operation did not settle")

    def assert_reusable_listener(self):
        # The following Core must be able to activate and use this same endpoint,
        # not merely observe an open descriptor after setup closes its duplicate.
        self.listener.listen(socket.SOMAXCONN)
        self.listener.settimeout(2)
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as client:
            connection, _ = self.listener.accept()
            with connection:
                client.sendall(b"next-core")
                connection.settimeout(2)
                with connection.makefile("rb") as stream:
                    self.assertEqual(stream.read(9), b"next-core")

    def test_blank_sqlite_to_explicit_continue_retains_listener_and_retires_setup(self):
        self.start()
        launch = self.launched.get(timeout=10)
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())
        grant = urlsplit(launch).fragment.split("=", 1)[1]
        status, authority = self.post("authority-handoff", {"handoff_code": grant})
        self.assertEqual(status, 200)
        token = authority["authority_token"]
        self.assertEqual(self.post("authority-handoff", {"handoff_code": grant})[0], 401)
        choice = next(item for item in self.snapshot(token)["profiles"] if item["is_default"])
        self.assertEqual(
            self.post(
                "prepare",
                {
                    "profile": choice["id"],
                    "provider_id": choice["provider_id"],
                    "artifact_digest": choice["artifact_digest"],
                    "destination": None,
                },
                token,
            )[0],
            200,
        )
        prepared = self.snapshot(token)
        self.assertEqual(prepared["intent"]["state"], "planned")
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())
        self.post(
            "create",
            {
                "intent_id": prepared["intent"]["intent_id"],
                "expected_revision": prepared["intent"]["revision"],
                "passwords": {},
            },
            token,
        )
        created = self.snapshot(token)
        self.assertEqual(created["state"], "personal_ready")
        self.assertEqual(created["intent"]["state"], "published")
        self.assertTrue(self.thread.is_alive(), "Create must not automatically enter Core")
        status, result = self.post(
            "continue",
            {
                "intent_id": created["intent"]["intent_id"],
                "expected_revision": created["intent"]["revision"],
            },
            token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["state"], "personal_handoff_requested")
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive())
        self.assertIs(self.results.get(timeout=1), True)
        self.assertEqual(self.listener.getsockname()[1], self.port)
        self.assertGreaterEqual(self.listener.fileno(), 0)
        self.assert_reusable_listener()
        with personal_storage_maintenance(self.home):
            selected_core_binding(self.home)

    @unittest.skipUnless(os.name == "nt", "Windows private directory ACLs")
    def test_first_use_rejects_an_inherited_data_folder_before_publishing_locks(self):
        from branespace.bootstrap.windows.custody import ensure_private_home

        ensure_private_home(self.home, ("config",))
        (self.home / "data").mkdir()
        with self.assertRaisesRegex(WebShellLaunchError, "runtime lock is unavailable"):
            _acquire_installed_runtime_lock(self.home).close()
        self.assertEqual(list((self.home / "config").iterdir()), [])
        self.assertEqual(list((self.home / "data").iterdir()), [])

    def test_private_shutdown_closes_setup_without_database_or_runtime_authority(self):
        self.start(native_control=True)
        self.launched.get(timeout=10)
        for operation in ("status", "open", "pair"):
            with self.subTest(operation=operation):
                result = request_installed_runtime_control(
                    self.home,
                    WebShellControlRequest.create(
                        operation, target_browser="default" if operation == "pair" else ""
                    ),
                )
                self.assertEqual(
                    (result.state, result.error_code), ("error", "operation_unavailable")
                )
        result = request_installed_runtime_control(
            self.home, WebShellControlRequest.create("shutdown")
        )
        self.assertEqual(result.state, "ok")
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive())
        self.assertIs(self.results.get(timeout=1), False)
        self.assertFalse(any((self.home / "data").iterdir()))
        _acquire_installed_runtime_lock(self.home).close()

    def test_private_shutdown_retains_custody_until_entered_operation_settles(self):
        entered, release, closing = threading.Event(), threading.Event(), threading.Event()
        original_close = StorageSetupOwner.close

        def perform(*args):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("fixture operation did not settle")

        def close(owner):
            closing.set()
            original_close(owner)

        with (
            patch.object(StorageSetupOwner, "_perform", side_effect=perform),
            patch.object(StorageSetupOwner, "close", close),
        ):
            self.start(native_control=True)
            launch = self.launched.get(timeout=10)
            grant = urlsplit(launch).fragment.split("=", 1)[1]
            status, authority = self.post("authority-handoff", {"handoff_code": grant})
            self.assertEqual(status, 200)
            token = authority["authority_token"]
            choice = next(item for item in self.snapshot(token)["profiles"] if item["is_default"])
            try:
                self.assertEqual(
                    self.post(
                        "prepare",
                        {
                            "profile": choice["id"],
                            "provider_id": choice["provider_id"],
                            "artifact_digest": choice["artifact_digest"],
                            "destination": None,
                        },
                        token,
                    )[0],
                    200,
                )
                self.assertTrue(entered.wait(5))
                result = request_installed_runtime_control(
                    self.home, WebShellControlRequest.create("shutdown")
                )
                self.assertEqual(result.state, "ok")
                self.assertTrue(closing.wait(5))
                self.assertTrue(self.thread.is_alive())
                with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                    _acquire_installed_runtime_lock(self.home)
            finally:
                release.set()
                self.stop()
        self.assertIs(self.results.get(timeout=1), False)
        _acquire_installed_runtime_lock(self.home).close()

    def test_closed_native_launch_does_not_initialize_or_enter_core(self):
        self.start()
        self.launched.get(timeout=10)
        self.stop()
        self.assertIs(self.results.get(timeout=1), False)
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())
        self.assertEqual(self.listener.getsockname()[1], self.port)
        self.assert_reusable_listener()

    def test_failed_disclosure_closes_setup_without_reissuing_or_exposing_grant(self):
        calls = []

        def failed_sink(url):
            calls.append(url)
            raise ValueError(url)

        self.start(failed_sink)
        result = self.results.get(timeout=10)
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(str(result), "Storage setup launch disclosure failed.")
        self.assertEqual(len(calls), 1)
        self.assertNotIn(calls[0], str(result))
        self.assertIsNone(result.__context__)
        self.assertIsNone(result.__cause__)
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())


class StorageSetupRunnerFailureTests(unittest.TestCase):
    class Listener:
        def __init__(self):
            self.closed = False
            self.copy = None

        def listen(self, backlog):
            pass

        def dup(self):
            self.copy = StorageSetupRunnerFailureTests.Listener()
            return self.copy

        def getsockname(self):
            return ("127.0.0.1", 39282)

        def close(self):
            self.closed = True

    class Server:
        instances = []

        def __init__(self, config):
            self.started = False
            self.should_exit = False
            self.config = config
            self.check_at_drain = lambda: None
            self.instances.append(self)

        def handle_exit(self, sig, frame):
            self.should_exit = True

        async def serve(self, sockets):
            self.started = True
            while not self.should_exit:
                await asyncio.sleep(0.001)
            # Uvicorn may drain requests before reaching lifespan shutdown.
            self.check_at_drain()

    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(self.directory) / "home"
        self.listener = self.Listener()
        self.Server.instances = []
        self.enterContext(patch("uvicorn.Server", self.Server))

    def test_failed_sink_does_not_retain_grant_in_exception_graph(self):
        def failed(url):
            raise ValueError(url)

        with self.assertRaises(RuntimeError) as caught:
            run_storage_setup_server(
                home=self.home,
                listener=self.listener,
                shell_origin=ORIGIN,
                launch_sink=failed,
            )
        self.assertEqual(str(caught.exception), "Storage setup launch disclosure failed.")
        self.assertIsNone(caught.exception.__context__)
        self.assertIsNone(caught.exception.__cause__)
        self.assertFalse(self.listener.closed)
        self.assertTrue(self.listener.copy.closed)

    def test_native_close_and_signal_revoke_before_request_drain(self):
        for shutdown in ("native-close", "signal"):
            with self.subTest(shutdown=shutdown):
                live, observed = [True], []

                def launch(url, live=live, observed=observed, shutdown=shutdown):
                    server = self.Server.instances[-1]

                    async def stop():
                        services = await server.config.app.dependency_overrides[
                            get_storage_setup_services
                        ]()
                        authority = services.authority
                        grant = urlsplit(url).fragment.split("=", 1)[1]
                        issued = authority.redeem(grant, [ORIGIN], [urlsplit(ORIGIN).netloc])
                        self.assertIsNotNone(issued)

                        def check():
                            observed.append(
                                authority.authorize(
                                    ["Bearer " + issued["authority_token"]],
                                    [ORIGIN],
                                    [urlsplit(ORIGIN).netloc],
                                )
                            )

                        server.check_at_drain = check
                        if shutdown == "native-close":
                            live[0] = False
                        else:
                            server.handle_exit(signal.SIGTERM, None)

                    asyncio.create_task(stop())

                continued = run_storage_setup_server(
                    home=self.home,
                    listener=self.listener,
                    shell_origin=ORIGIN,
                    launch_sink=launch,
                    is_alive=lambda live=live: live[0],
                )
                self.assertFalse(continued)
                self.assertEqual(observed, [False])
                self.assertFalse(self.listener.closed)
                self.assertTrue(self.listener.copy.closed)


class StorageSetupRoutingTests(unittest.TestCase):
    def test_only_absent_or_known_empty_scaffold_is_first_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve() / "home"
            self.assertTrue(is_storage_setup_launch(home))
            ensure_home(home)
            self.assertTrue(is_storage_setup_launch(home))
            (home / "config" / "interrupted-intent").write_text("synthetic")
            self.assertFalse(is_storage_setup_launch(home))
            self.assertTrue(is_storage_setup_launch(home, explicit=True))

    def test_launcher_files_do_not_mask_storage_or_interrupted_setup(self):
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )

        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary).resolve() / "home")
            persist_installed_runtime_metadata(
                home, InstalledRuntimeMetadata.create(shell_port=5173)
            )
            # Use the actual launcher/storage lock publishers. On Windows,
            # Path.touch inherits a different ACL instead of private custody.
            _acquire_installed_runtime_lock(home).close()
            with personal_storage_maintenance(home):
                pass
            self.assertTrue(is_storage_setup_launch(home))
            for relative in (
                "data/existing-database",
                "config/core-storage.json",
                "config/core-storage.staged.json",
                "config/core-storage.setup.json",
                "config/unknown",
                "objects/existing-artifact",
            ):
                with self.subTest(relative=relative):
                    path = home / relative
                    path.touch(mode=0o600)
                    self.assertFalse(is_storage_setup_launch(home))
                    path.unlink()

    @unittest.skipUnless(os.name == "nt", "Windows private file ACLs")
    def test_windows_inherited_lock_acl_does_not_qualify_as_launcher_custody(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary).resolve() / "home")
            (home / "config" / "installed-runtime.lock").touch(mode=0o600)
            self.assertFalse(is_storage_setup_launch(home))

    def test_nonempty_or_indirect_launcher_lock_requires_explicit_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary).resolve() / "home")
            path = home / "config" / "core-storage.lock"
            path.touch(mode=0o600)
            path.write_text("unexpected content")
            self.assertFalse(is_storage_setup_launch(home))
            path.unlink()
            path.symlink_to(Path(temporary) / "missing")
            self.assertFalse(is_storage_setup_launch(home))

    def test_invalid_or_previously_paired_launcher_metadata_is_not_first_run(self):
        from branespace.bootstrap.home.installed_runtime import (
            InstalledRuntimeMetadata,
            persist_installed_runtime_metadata,
        )

        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary).resolve() / "home")
            metadata = InstalledRuntimeMetadata.create(
                shell_port=5173
            ).mark_initial_pairing_issued()
            persist_installed_runtime_metadata(home, metadata)
            self.assertFalse(is_storage_setup_launch(home))
            path = home / "config" / "installed-runtime.json"
            path.write_text("{}")
            self.assertFalse(is_storage_setup_launch(home))
            path.unlink()
            path.symlink_to(Path(temporary) / "missing")
            self.assertFalse(is_storage_setup_launch(home))

    def test_unknown_entries_and_indirect_scaffolds_never_look_blank(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve() / "home"
            home.mkdir()
            (home / "unknown").mkdir()
            self.assertFalse(is_storage_setup_launch(home))
            (home / "unknown").rmdir()
            (home / "data").symlink_to(Path(temporary))
            self.assertFalse(is_storage_setup_launch(home))
