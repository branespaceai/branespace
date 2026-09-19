"""Disposable process tests for the developer shutdown script; no real homes used."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[4] / "tools/development/stop-dev-services.sh"
CORE_FIXTURE = """
import json, signal, socket, subprocess, sys, time
listener = socket.socket()
listener.bind(('127.0.0.1', 0))
listener.listen()
child = None
if sys.argv[2] == 'stubborn':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen([sys.executable, '-c',
        'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(120)'])
print(json.dumps({'port': listener.getsockname()[1], 'child': child.pid if child else None}), flush=True)
while True:
    time.sleep(1)
"""


@unittest.skipUnless(shutil.which("lsof") and shutil.which("ps"), "requires local process tools")
class StopDevServicesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-stop-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "branespace"
        (self.root / "tools/development").mkdir(parents=True)
        (self.root / ".venv/bin").mkdir(parents=True)
        (self.root / ".venv/bin/python").symlink_to(sys.executable)
        self.script = self.root / "tools/development/stop-dev-services.sh"
        shutil.copyfile(SCRIPT, self.script)
        self.core_script = self.root / "branespace"
        self.core_script.write_text(CORE_FIXTURE)

    def start(self, argv):
        process = subprocess.Popen(
            argv,
            cwd=self.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.addCleanup(self.stop_fixture, process)
        self.assertIsNotNone(process.stdout)
        ready = json.loads(process.stdout.readline())
        process.stdout.close()
        if ready.get("child"):
            self.addCleanup(self.kill_child, ready["child"])
        return process, ready

    @staticmethod
    def kill_child(pid):
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

    @staticmethod
    def stop_fixture(process):
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)

    def run_stop(self, port, *extra):
        return subprocess.run(
            ["bash", str(self.script), "--timeout", "0.4", "--ports", str(port), *extra],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_dry_run_then_graceful_shutdown_and_repeat(self):
        process, ready = self.start([sys.executable, str(self.core_script), "serve", "normal"])
        preview = self.run_stop(ready["port"], "--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("Would stop Core", preview.stdout)
        self.assertIsNone(process.poll())
        stopped = self.run_stop(ready["port"])
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(process.wait(timeout=5), -signal.SIGTERM)
        repeated = self.run_stop(ready["port"])
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertIn("Verified free TCP ports", repeated.stdout)

    def test_force_stops_stubborn_service_and_child(self):
        process, ready = self.start([sys.executable, str(self.core_script), "serve", "stubborn"])
        stopped = self.run_stop(ready["port"])
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertIn("Grace period ended", stopped.stdout)
        self.assertEqual(process.wait(timeout=5), -signal.SIGKILL)
        child = subprocess.run(
            ["ps", "-p", str(ready["child"]), "-o", "stat="],
            capture_output=True,
            text=True,
        )
        self.assertTrue(not child.stdout.strip() or "Z" in child.stdout, child.stdout)

    @unittest.skipUnless(shutil.which("node"), "requires Node for the unrelated server regression")
    def test_unrelated_server_in_same_cwd_is_preserved_and_port_conflict_fails(self):
        other = self.root / "unrelated/server.mjs"
        other.parent.mkdir()
        other.write_text(
            "import net from 'node:net';\n"
            "const s = net.createServer();\n"
            "s.listen(0, '127.0.0.1', () => console.log(JSON.stringify({port:s.address().port})));\n"
        )
        process, ready = self.start([shutil.which("node"), str(other)])
        stopped = self.run_stop(ready["port"])
        self.assertEqual(stopped.returncode, 1, stopped.stderr)
        self.assertIn("Port still occupied", stopped.stderr)
        self.assertNotIn("Stopping", stopped.stdout)
        self.assertIsNone(process.poll())

    @unittest.skipUnless(shutil.which("node"), "requires Node for the Shell server regression")
    def test_current_and_previous_shell_server_paths_are_identified_and_stopped(self):
        for relative in ("shell/web/serving/server.mjs", "shell/web/server.mjs"):
            with self.subTest(path=relative):
                server = self.root / relative
                server.parent.mkdir(parents=True, exist_ok=True)
                server.write_text(
                    "import net from 'node:net';\n"
                    "const s = net.createServer();\n"
                    "s.listen(0, '127.0.0.1', () => console.log(JSON.stringify({port:s.address().port})));\n"
                )
                process, ready = self.start([shutil.which("node"), str(server)])
                preview = self.run_stop(ready["port"], "--dry-run")
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertIn("Would stop Web Shell server", preview.stdout)
                self.assertIsNone(process.poll())
                stopped = self.run_stop(ready["port"])
                self.assertEqual(stopped.returncode, 0, stopped.stderr)
                self.assertIn("Stopping Web Shell server", stopped.stdout)
                self.assertEqual(process.wait(timeout=5), -signal.SIGTERM)


if __name__ == "__main__":
    unittest.main()
