"""Disposable real-process lifecycle and browser-binding recovery rehearsal."""

from __future__ import annotations

import errno
import http.client
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from branespace.app.runtime.web_shell.supervisor import _reserve_loopback_listener
from tests.integration.governance.authority import (
    test_development_shell_recovery as browser_fixture,
)

ROOT = Path(__file__).resolve().parents[4]
PLUGIN_ID = "ai.branespace.core.conversations"


class DevelopmentSupervisorProcessTests(unittest.TestCase):
    def test_reusable_development_address_still_refuses_a_live_listener(self):
        with _reserve_loopback_listener(reuse_address=True) as listener:
            listener.listen()
            with self.assertRaises(OSError) as rejected:
                _reserve_loopback_listener(listener.getsockname()[1], reuse_address=True)
            self.assertEqual(rejected.exception.errno, errno.EADDRINUSE)

    def test_real_cli_rollover_preserves_browser_binding_listener_and_lifetime(self):
        proof = browser_fixture.DevelopmentShellRecoveryTests()
        proof.setUp()
        self.addCleanup(proof.doCleanups)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        command = [
            sys.executable,
            "-m",
            "branespace",
            "serve",
            "--home",
            str(proof.home),
            "--plugin-source-root",
            str(ROOT / "plugins"),
            "--port",
            str(port),
            "--shell-url",
            f"{browser_fixture.ORIGIN}/",
        ]
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.stop, process)
        lines = queue.Queue()
        diagnostics = []

        def drain(stream, *, ready=False):
            for line in stream:
                if ready:
                    lines.put(line)
                else:
                    diagnostics.append(line)
                    del diagnostics[:-30]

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
            for operation in ("install", "enable", "activate", "disable"):
                headers = {
                    **browser_fixture.CONTEXT,
                    "Authorization": f"Bearer {current['authority_token']}",
                }
                listing = client.get("/api/v1/plugins", headers=headers)
                self.assertEqual(listing.status_code, 200)
                entry = next(
                    item for item in listing.json()["entries"] if item["plugin_id"] == PLUGIN_ID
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
                result = client.post(
                    f"/api/v1/plugins/{PLUGIN_ID}/{operation}", json=identity, headers=headers
                )
                self.assertEqual(result.status_code, 200, f"{operation} rejected: {result.text}")
                if operation == "install":
                    self.assertEqual(result.json()["runtime_reconciliation"], "not_required")
                    continue
                self.assertEqual(
                    result.json()["runtime_reconciliation"],
                    "managed_reconnect",
                    f"{operation}: {result.json()}",
                )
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
                    current["generation_id"], old_generation, "Core generation was not replaced"
                )
                self.assertEqual(current["supervisor_lifetime_id"], first_lifetime)
                self.assertEqual(current["presenter_session"]["binding_id"], proof.binding_id)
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
        with self.assertRaises(OSError) as prior_behavior:
            _reserve_loopback_listener(port)
        self.assertEqual(prior_behavior.exception.errno, errno.EADDRINUSE)
        with socket.socket() as connection:
            self.assertNotEqual(connection.connect_ex(("127.0.0.1", port)), 0)

        process = subprocess.Popen(
            command,
            cwd=ROOT,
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
