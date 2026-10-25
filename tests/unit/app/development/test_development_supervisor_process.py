"""Disposable real-process lifecycle and browser-binding recovery rehearsal."""

from __future__ import annotations

import errno
import http.client
import json
import queue
import select
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import unittest
import venv
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.runtime.web_shell.supervisor import _reserve_loopback_listener
from branespace.kernel.domain.extensions.plugins import PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
from tests.integration.domain_records import test_domain_record_commands as record_fixture
from tests.integration.governance.authority import (
    test_development_shell_recovery as browser_fixture,
)

ROOT = Path(__file__).resolve().parents[4]
PLUGIN_SOURCE = ROOT.parent / "branespace_plugins" / "core.connections"
PLUGIN_ID = "ai.branespace.core.connections"


class DevelopmentSupervisorProcessTests(unittest.TestCase):
    def test_reusable_development_address_still_refuses_a_live_listener(self):
        with _reserve_loopback_listener(reuse_address=True) as listener:
            listener.listen()
            with self.assertRaises(OSError) as rejected:
                _reserve_loopback_listener(listener.getsockname()[1], reuse_address=True)
            self.assertEqual(rejected.exception.errno, errno.EADDRINUSE)

    def test_real_cli_rollover_preserves_browser_binding_listener_and_lifetime(self):
        self._assert_real_cli_rollover("ai.branespace.core.conversations")

    @unittest.skipUnless(
        (PLUGIN_SOURCE / "plugin.json").is_file(), "actual Core Connections plugin is unavailable"
    )
    def test_actual_connection_plugin_rollover_drains_pending_browser_reads(self):
        self._assert_real_cli_rollover(
            PLUGIN_ID, additional_plugin_source=PLUGIN_SOURCE, runtime_after_activation=True
        )

    def test_record_activation_handoff_prepares_then_activates_after_process_settlement(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "catalog"
        record_fixture._write_plugin(source)
        plugin = source / "catalog_item"
        (plugin / "runtime_fixture.py").write_text("def register(context):\n    pass\n")
        manifest_path = plugin / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["entrypoints"] = {"python": "runtime_fixture:register"}
        manifest["runtime_artifacts"] = ["runtime_fixture.py"]
        manifest_path.write_text(json.dumps(manifest) + "\n")
        self._assert_real_cli_rollover(
            record_fixture.PLUGIN_ID,
            additional_plugin_source=plugin,
            runtime_after_activation=True,
            record_preparation=True,
        )

    def _assert_real_cli_rollover(
        self,
        plugin_id,
        *,
        additional_plugin_source=None,
        runtime_after_activation=False,
        record_preparation=False,
        operations=("install", "enable", "activate", "disable"),
    ):
        proof = browser_fixture.DevelopmentShellRecoveryTests()
        frozen = Path(self.enterContext(tempfile.TemporaryDirectory())) / "source"
        shutil.copytree(
            ROOT / "branespace",
            frozen / "branespace",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        # The real supervisor starts its child with -I from /. Freeze both
        # processes through one disposable interpreter, not merely CLI cwd.
        environment = frozen.parent / "environment"
        venv.EnvBuilder(with_pip=False).create(environment)
        site = (
            environment
            / "lib"
            / f"python{sys.version_info.major}.{sys.version_info.minor}"
            / "site-packages"
        )
        (site / "branespace-proof.pth").write_text(
            str(frozen) + "\n" + sysconfig.get_path("purelib") + "\n"
        )
        executable = str(environment / "bin" / "python")

        def initialize(home):
            result = subprocess.run(
                [executable, "-B", "-m", "branespace", "init", "--home", str(home)],
                cwd=frozen,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        proof.initialize_storage = initialize
        proof.setUp()
        self.addCleanup(proof.doCleanups)
        additional_source_arguments = []
        if additional_plugin_source is not None:
            catalog = proof.home.parent / "plugin-sources"
            shutil.copytree(
                additional_plugin_source,
                catalog / additional_plugin_source.name,
                ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
            )
            additional_source_arguments = ["--plugin-source-root", str(catalog)]
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        command = [
            executable,
            "-m",
            "branespace",
            "serve",
            "--home",
            str(proof.home),
            "--plugin-source-root",
            str(ROOT / "plugins"),
            *additional_source_arguments,
            "--port",
            str(port),
            "--shell-url",
            f"{browser_fixture.ORIGIN}/",
        ]
        process = subprocess.Popen(
            command,
            cwd=frozen,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop, process)
        lines = queue.Queue()
        diagnostics = []
        drain_failures = []

        def drain(stream, *, ready=False):
            for line in stream:
                if ready:
                    lines.put(line)
                else:
                    diagnostics.append(line)
                    del diagnostics[:-30]
                    if any(
                        marker in line
                        for marker in (
                            "timeout graceful shutdown exceeded",
                            "Exception in ASGI application",
                            "CancelledError",
                        )
                    ):
                        drain_failures.append(line.strip())

        output_thread = threading.Thread(
            target=drain, args=(process.stdout,), kwargs={"ready": True}, daemon=True
        )
        error_thread = threading.Thread(target=drain, args=(process.stderr,), daemon=True)
        output_thread.start()
        error_thread.start()
        deadline = time.monotonic() + 20
        launch = None
        while time.monotonic() < deadline:
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                if process.poll() is not None:
                    break
                continue
            if line.startswith("Trusted Web Shell launch URL: "):
                launch = parse_qs(urlsplit(line.split(": ", 1)[1].strip()).fragment)
                break
        # Never expose launch material through test failure diagnostics.
        self.assertIsNotNone(
            launch, "real CLI did not publish a trusted launch; " + "".join(diagnostics)
        )
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3) as client:
            proof.pair(client, launch)
            current = proof.renew(client)
            first_lifetime = current["supervisor_lifetime_id"]
            first_generation = current["generation_id"]
            for operation in operations:
                headers = {
                    **browser_fixture.CONTEXT,
                    "Authorization": f"Bearer {current['authority_token']}",
                }
                listing = client.get("/api/v1/plugins", headers=headers)
                self.assertEqual(listing.status_code, 200)
                entry = next(
                    item for item in listing.json()["entries"] if item["plugin_id"] == plugin_id
                )
                identity = {
                    f"expected_{key}": entry[key]
                    for key in (
                        "source_version",
                        "source_manifest_digest",
                        "lifecycle_version",
                        "lifecycle_state",
                    )
                }
                pending_reads = []
                if operation != "install":
                    # The supported maximum cursor keeps these metadata-only
                    # requests pending even when this lifecycle event advances
                    # the corpus. They must observe drain, not time out or rely
                    # on the client disconnecting, while the browser stays open.
                    for _ in range(2):
                        pending = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        self.addCleanup(pending.close)
                        pending.request(
                            "GET",
                            "/api/v1/agent-sessions/corpus-revision"
                            f"?after_revision={2**63 - 1}&wait_ms=20000",
                            headers=headers,
                        )
                        pending_reads.append(pending)
                    for pending in pending_reads:
                        self.assertEqual(select.select([pending.sock], [], [], 0.1)[0], [])
                result = client.post(
                    f"/api/v1/plugins/{plugin_id}/{operation}", json=identity, headers=headers
                )
                pending_preparation = record_preparation and operation == "activate"
                self.assertEqual(
                    result.status_code,
                    202 if pending_preparation else 200,
                    f"{operation} rejected: {result.text}",
                )
                if pending_preparation:
                    self.assertTrue(result.json()["preparation_accepted"])
                    self.assertNotIn("activated", result.json())
                    self.assertEqual(result.headers["cache-control"], "no-store")
                    self.assertRegex(
                        result.json()["runtime_artifact_revision"], r"^sha256:[0-9a-f]{64}$"
                    )
                if operation == "install":
                    self.assertEqual(result.json()["runtime_reconciliation"], "not_required")
                    continue
                self.assertEqual(
                    result.json()["runtime_reconciliation"],
                    "managed_reconnect",
                    f"{operation}: {result.json()}",
                )
                for pending in pending_reads:
                    drained = pending.getresponse()
                    self.assertEqual(drained.status, 200, f"{operation}: pending read failed")
                    drained.read()
                    pending.close()
                old_generation = current["generation_id"]
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    try:
                        renewed = proof.renew(client)
                    except httpx.HTTPError, AssertionError:
                        time.sleep(0.1)
                        continue
                    if renewed["generation_id"] != old_generation:
                        current = renewed
                        break
                    time.sleep(0.1)
                self.assertNotEqual(
                    current["generation_id"],
                    old_generation,
                    f"{operation}: Core generation was not replaced; " + "".join(diagnostics),
                )
                self.assertEqual(current["supervisor_lifetime_id"], first_lifetime)
                self.assertEqual(current["presenter_session"]["binding_id"], proof.binding_id)
                refreshed = client.get(
                    "/api/v1/plugins",
                    headers={
                        **browser_fixture.CONTEXT,
                        "Authorization": f"Bearer {current['authority_token']}",
                    },
                )
                self.assertEqual(refreshed.status_code, 200)
                active = next(
                    item for item in refreshed.json()["entries"] if item["plugin_id"] == plugin_id
                )
                self.assertEqual(active["source_version"], entry["source_version"])
                self.assertEqual(active["source_manifest_digest"], entry["source_manifest_digest"])
                self.assertEqual(
                    active["lifecycle_state"], "disabled" if operation == "disable" else "enabled"
                )
                self.assertEqual(active["activated"], operation == "activate")
                self.assertEqual(
                    active["runtime_loaded"], runtime_after_activation and operation == "activate"
                )
                if pending_preparation:
                    storage = select_core_storage(proof.home).conversation_storage()
                    with storage.runtime_session(readonly=True) as session, session.read_snapshot():
                        successes = [
                            event
                            for event in session.events.list_events()
                            if event.event_type == PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
                            and event.payload["plugin_id"] == plugin_id
                        ]
                    self.assertEqual(len(successes), 1)
                    self.assertEqual(successes[0].actor_id, "local.node.operator")
                self.assertEqual(drain_failures, [], "request drain emitted an ASGI failure")
            self.assertNotEqual(current["generation_id"], first_generation)
            # No replacement minted a second trusted launch, and Vite was never owned.
            self.assertFalse(
                any("Trusted Web Shell launch URL:" in line for line in list(lines.queue))
            )
        # Leave an HTTP keep-alive open during shutdown so Core closes first and
        # its fixed port enters TIME_WAIT. The immediately following launch must
        # reclaim that closed connection without waiting for the OS timeout.
        keepalive = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(keepalive.close)
        keepalive.request("GET", "/api/v1/status")
        response = keepalive.getresponse()
        self.assertEqual(response.status, 200)
        response.read()
        self.assertIsNotNone(keepalive.sock)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=15), 0)
        self.assertEqual(keepalive.sock.recv(1), b"")
        keepalive.close()
        output_thread.join(timeout=2)
        error_thread.join(timeout=2)
        self.assertEqual(drain_failures, [], "request drain emitted an ASGI failure")
        with self.assertRaises(OSError) as prior_behavior:
            _reserve_loopback_listener(port)
        self.assertEqual(prior_behavior.exception.errno, errno.EADDRINUSE)
        with socket.socket() as connection:
            self.assertNotEqual(connection.connect_ex(("127.0.0.1", port)), 0)

        process = subprocess.Popen(
            command,
            cwd=frozen,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop, process)
        lines = queue.Queue()
        output_thread = threading.Thread(
            target=drain, args=(process.stdout,), kwargs={"ready": True}, daemon=True
        )
        error_thread = threading.Thread(target=drain, args=(process.stderr,), daemon=True)
        output_thread.start()
        error_thread.start()
        restarted = False
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and process.poll() is None:
            try:
                line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if line.startswith("Trusted Web Shell launch URL: "):
                restarted = True
                break
        self.assertTrue(restarted, "rapid full restart failed; " + "".join(diagnostics))
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3) as client:
            # The old browser binding renews without consuming the new launch.
            resumed = proof.renew(client)
            self.assertNotEqual(resumed["supervisor_lifetime_id"], first_lifetime)
            self.assertEqual(resumed["presenter_session"]["binding_id"], proof.binding_id)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=15), 0)
        output_thread.join(timeout=2)
        error_thread.join(timeout=2)

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
