"""Disposable real-launch proof of confirmed restart and browser reattachment."""

from __future__ import annotations

import queue
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from tests.integration.governance.authority import test_development_shell_recovery as fixture
from tests.unit.app.development import test_development_supervisor_process as process_fixture

ROOT = Path(__file__).resolve().parents[4]


class OperatorRestartProcessTests(unittest.TestCase):
    def test_confirmed_restart_replaces_core_and_recovers_same_browser_twice(self):
        proof = fixture.DevelopmentShellRecoveryTests()
        proof.setUp()
        self.addCleanup(proof.doCleanups)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        process = subprocess.Popen(
            [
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
                f"{fixture.ORIGIN}/",
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(process_fixture.DevelopmentSupervisorProcessTests.stop, process)
        launches = queue.Queue()
        errors = []

        def drain_stdout():
            for line in process.stdout:
                if line.startswith("Trusted Web Shell launch URL: "):
                    launches.put(parse_qs(urlsplit(line.split(": ", 1)[1].strip()).fragment))

        def drain_stderr():
            for line in process.stderr:
                # Retain only static diagnostic classifications, never launch material.
                if any(value in line for value in ("Traceback", "ERROR", "CancelledError")):
                    errors.append("runtime shutdown/startup error")

        threads = [
            threading.Thread(target=drain_stdout, daemon=True),
            threading.Thread(target=drain_stderr, daemon=True),
        ]
        for thread in threads:
            thread.start()
        try:
            launch = launches.get(timeout=25)
        except queue.Empty:
            self.fail("disposable Core did not become ready")
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3) as client:
            proof.pair(client, launch)
            current = proof.renew(client)
            for _ in range(2):
                old = current
                headers = {**fixture.CONTEXT, "Authorization": f"Bearer {old['authority_token']}"}
                response = client.post(
                    "/api/v1/shell/runtime/restart",
                    headers=headers,
                    json={
                        "expected_generation_id": old["generation_id"],
                        "confirmed": True,
                    },
                )
                self.assertEqual(response.status_code, 202, "confirmed restart rejected")
                self.assertEqual(response.json()["generation_id"], old["generation_id"])
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    try:
                        current = proof.renew(client)
                    except httpx.HTTPError, AssertionError:
                        time.sleep(0.1)
                        continue
                    if current["generation_id"] != old["generation_id"]:
                        break
                    time.sleep(0.1)
                self.assertNotEqual(current["generation_id"], old["generation_id"])
                self.assertNotEqual(
                    current["supervisor_lifetime_id"], old["supervisor_lifetime_id"]
                )
                self.assertEqual(current["presenter_session"]["binding_id"], proof.binding_id)
                replay = client.post(
                    "/api/v1/shell/runtime/restart",
                    headers=headers,
                    json={
                        "expected_generation_id": old["generation_id"],
                        "confirmed": True,
                    },
                )
                self.assertEqual(replay.status_code, 401)
                stale = client.post(
                    "/api/v1/shell/runtime/restart",
                    headers={
                        **fixture.CONTEXT,
                        "Authorization": f"Bearer {current['authority_token']}",
                    },
                    json={"expected_generation_id": old["generation_id"], "confirmed": True},
                )
                self.assertEqual(stale.status_code, 409)
                self.assertEqual(proof.renew(client)["generation_id"], current["generation_id"])
        self.assertTrue(launches.empty(), "restart unexpectedly minted another pairing launch")
        process_fixture.DevelopmentSupervisorProcessTests.stop(process)
        for thread in threads:
            thread.join(timeout=2)
        self.assertEqual(errors, [])
