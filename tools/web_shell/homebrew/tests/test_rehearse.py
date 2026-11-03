"""Fault checks for the disposable observer, without running Homebrew."""

import json
import os
import shlex
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tools.web_shell.homebrew.experiments.rehearse import Probe


@unittest.skipUnless(os.name == "posix", "The observer owns POSIX fixture process groups")
class ProbeFailureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="brane-brew-observer-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.probe = Probe(self.root)
        (self.root / "results").mkdir()
        (self.probe.prefix / "bin").mkdir(parents=True)

    def script(self, content):
        path = self.probe.prefix / "bin/brew"
        path.write_text("#!/bin/sh\nset -eu\n" + content)
        path.chmod(0o700)

    def test_timeout_stops_owned_group_and_keeps_log(self):
        child_file = self.root / "child"
        self.script(
            "trap '' TERM\n"
            "/bin/sleep 60 &\n"
            f"printf '%s' \"$!\" > {shlex.quote(str(child_file))}\n"
            "echo 'fixture ready'\nwait\n"
        )
        self.probe.deadline = time.monotonic() + 0.5
        with self.assertRaises(subprocess.TimeoutExpired):
            self.probe.run("timeout", [])
        self.assertIn("fixture ready", (self.root / "results/timeout.log").read_text())
        self.assertEqual(json.loads((self.root / "progress.json").read_text())["stage"], "timeout")
        child = int(child_file.read_text())
        # A terminated child may briefly remain a zombie until its OS adopter
        # reaps it. It must no longer execute, including with TERM ignored.
        for _ in range(40):
            status = subprocess.run(
                ["/bin/ps", "-o", "stat=", "-p", str(child)],
                capture_output=True,
                text=True,
                timeout=2,
            ).stdout.strip()
            if not status or status.startswith("Z"):
                break
            time.sleep(0.025)
        self.assertTrue(not status or status.startswith("Z"), status)

    def test_command_failure_is_recorded_before_assertion(self):
        self.script("echo 'fixture refused' >&2\nexit 7\n")
        with self.assertRaisesRegex(AssertionError, "fixture refused"):
            self.probe.run("failure", [])
        commands = json.loads((self.root / "commands.json").read_text())
        self.assertEqual(commands, [{"label": "failure", "arguments": [], "exit_code": 7}])
        self.assertIn("fixture refused", (self.root / "results/failure.log").read_text())

    def test_exhausted_budget_does_not_start_another_command(self):
        self.script("echo unexpected\n")
        self.probe.deadline = time.monotonic() - 1
        with self.assertRaises(TimeoutError):
            self.probe.run("never-started", [])
        self.assertFalse((self.root / "results/never-started.log").exists())


if __name__ == "__main__":
    unittest.main()
