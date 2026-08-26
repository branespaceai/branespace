from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main, parse_args
from branespace.app.runtime.web_shell_protocol import TrustedWebShellLaunch
from branespace.app.runtime.web_shell_supervisor import WebShellLaunchError

TRUSTED_URL = (
    "http://127.0.0.1:49152/#branespace_handoff="
    + "a" * 43
    + "&branespace_presenter_handoff="
    + "b" * 43
)


class WebShellCliTests(unittest.TestCase):
    def test_parser_registers_closed_production_launch_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            argv = _argv(root)

            args = parse_args(argv)

            self.assertEqual(args.command, "shell")
            self.assertEqual(args.shell_command, "launch")
            self.assertEqual(args.shell_artifact, root / "shell.tar.gz")
            self.assertEqual(args.core_wheel, root / "core.whl")
            self.assertEqual(args.expected_shell_compatibility_sha256, "sha256:" + "1" * 64)

    def test_success_writes_only_one_trusted_launch_line(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            stdout = io.StringIO()
            stderr = io.StringIO()

            def launch(_spec, *, trusted_launch_sink):
                trusted_launch_sink(TrustedWebShellLaunch(TRUSTED_URL))
                return 0

            with (
                patch("branespace.app.cli.commands.web_shell.launch_web_shell", side_effect=launch),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                result = main(_argv(root))

            self.assertEqual(result, 0)
            self.assertEqual(stdout.getvalue(), f"{TRUSTED_URL}\n")
            self.assertEqual(stderr.getvalue(), "")

    def test_failure_is_bounded_and_never_echoes_private_cause(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            stdout = io.StringIO()
            stderr = io.StringIO()
            secret_cause = WebShellLaunchError(TRUSTED_URL)
            with (
                patch(
                    "branespace.app.cli.commands.web_shell.launch_web_shell",
                    side_effect=secret_cause,
                ),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                result = main(_argv(root))

            self.assertEqual(result, 1)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "Production Web Shell launch failed.\n")
            self.assertNotIn(TRUSTED_URL, stderr.getvalue())


def _argv(root: Path) -> list[str]:
    return [
        "shell",
        "launch",
        "--shell-artifact",
        str(root / "shell.tar.gz"),
        "--shell-compatibility",
        str(root / "shell-compatibility.json"),
        "--expected-shell-compatibility-sha256",
        "sha256:" + "1" * 64,
        "--core-compatibility-lock",
        str(root / "compatibility-lock.json"),
        "--core-wheel",
        str(root / "core.whl"),
        "--integration-contract",
        str(root / "integration.md"),
        "--home",
        str(root / "home"),
        "--plugin-source-root",
        str(root / "plugins"),
    ]


if __name__ == "__main__":
    unittest.main()
