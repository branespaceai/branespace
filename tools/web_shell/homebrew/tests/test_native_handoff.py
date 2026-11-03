"""Native helper custody at the disposable rehearsal boundary; no sudo required."""

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.web_shell.homebrew.experiments.native_handoff import Rehearsal, main


@unittest.skipUnless(sys.platform == "darwin" and os.getuid() != 0, "ordinary macOS account")
class NativeHandoffFixtureTests(unittest.TestCase):
    def test_rerun_refuses_to_overwrite_retained_failure_evidence(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        result = directory / "result.json"
        result.write_text('{"status": "failed"}\n')
        with (
            patch("sys.argv", ["fixture", "--run", "--prepared", str(directory)]),
            patch("sys.stderr"),
            patch("subprocess.run") as command,
            self.assertRaises(SystemExit) as refused,
        ):
            main()
        self.assertEqual(refused.exception.code, 2)
        self.assertEqual(result.read_text(), '{"status": "failed"}\n')
        command.assert_not_called()

    def test_fixture_helper_satisfies_the_existing_native_image_check(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = directory / "probe.c"
        source.write_text(
            '#include "update_custody.h"\n'
            "int main(void) { return branespace_validate_package_guard_image() ? 0 : 75; }\n"
        )
        native = Path(__file__).resolve().parents[2] / "native"
        executable = directory / "probe"
        subprocess.run(
            [
                "/usr/bin/clang",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(native),
                str(source),
                str(native / "update_custody.c"),
                "-o",
                str(executable),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        rehearsal = Rehearsal(
            directory,
            {
                "helper": str(executable),
                "sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            },
        )
        # Run the real fixture initialization as this account, with the real
        # native image validator. Only elevation is omitted; no guard is stubbed.
        rehearsal.root = directory / "fixture"
        rehearsal.helper = rehearsal.root / rehearsal.helper.relative_to(rehearsal.app.parent)

        def ordinary_command(*arguments):
            self.assertIn(arguments[0], {"/bin/mkdir", "/usr/bin/install"})
            return subprocess.run(
                list(map(str, arguments)), check=True, capture_output=True, timeout=5
            )

        rehearsal.root_command = ordinary_command
        rehearsal.initialize()
        result = subprocess.run([str(rehearsal.helper)], capture_output=True, timeout=5)
        self.assertEqual(
            result.returncode, 0, "fixture helper violates native private-image custody"
        )
        rehearsal.helper.parent.chmod(0o755)
        rejected = subprocess.run([str(rehearsal.helper)], capture_output=True, timeout=5)
        self.assertEqual(rejected.returncode, 75, "public helper holder must remain forbidden")
