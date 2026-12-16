from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.commands.common.web_shell import _open_browser_url
from branespace.app.cli.main import main, parse_args
from branespace.app.runtime.web_shell.control import (
    WebShellControlResult,
    WebShellControlUnavailableError,
)
from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch
from branespace.app.runtime.web_shell.supervisor import (
    WebShellLaunchError,
    WebShellRuntimeAlreadyActiveError,
)

TRUSTED_URL = (
    "http://127.0.0.1:49152/#branespace_handoff="
    + "a" * 43
    + "&branespace_presenter_handoff="
    + "b" * 43
)


class WebShellCliTests(unittest.TestCase):
    def test_native_status_uses_its_registered_cli_without_composing_http(self):
        script = """
import contextlib
import io
import json
import runpy
import sys
from pathlib import Path

root = Path(sys.argv[1])
argv = ["shell", "desktop", "status", "--resources", str(root / "absent"), "--home", str(root / "home")]
sys.argv = ["branespace", *argv]
native_output = io.StringIO()
with contextlib.redirect_stdout(native_output):
    try:
        runpy.run_module("branespace", run_name="__main__", alter_sys=True)
    except SystemExit as result:
        native_code = result.code
assert "branespace.app.cli.main" not in sys.modules
assert "branespace.app.server.application.main" not in sys.modules
from branespace.app.cli.main import main
ordinary_output = io.StringIO()
with contextlib.redirect_stdout(ordinary_output):
    ordinary_code = main(argv)
assert native_code == ordinary_code == 1
assert json.loads(native_output.getvalue()) == json.loads(ordinary_output.getvalue())
assert "branespace.app.server.application.main" not in sys.modules
assert not (root / "home").exists()
"""
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                [sys.executable, "-B", "-c", script, temporary],
                capture_output=True,
                text=True,
                timeout=300,
            )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cli_server_runner_preserves_explicit_options(self):
        from branespace.app.cli.main import run_server

        with patch("branespace.app.server.application.main.run_server", return_value=7) as server:
            self.assertEqual(run_server(app_home=Path("instance"), port=0), 7)
        server.assert_called_once_with(app_home=Path("instance"), port=0)

    def test_cli_metadata_import_does_not_require_posix_locking(self) -> None:
        # Check the base install without optional packages or POSIX primitives.
        script = """
import asyncio
import importlib.abc
import os
import sys
from pathlib import Path
from unittest.mock import patch

class NoFcntl(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "fcntl":
            raise ModuleNotFoundError("No module named 'fcntl'", name="fcntl")

sys.modules.pop("fcntl", None)
sys.meta_path.insert(0, NoFcntl())
for name in ("waitpid", "WNOHANG"):
    if hasattr(os, name):
        delattr(os, name)
from branespace.app.cli.main import main
from branespace.app.runtime.computer import process
from branespace.app.runtime.web_shell import installed_endpoints, supervisor

for argv in (["--version"], ["--help"]):
    try:
        main(argv)
    except SystemExit as result:
        assert result.code == 0
    else:
        raise AssertionError("CLI metadata did not complete")

with patch.object(installed_endpoints, "ensure_home") as create_home:
    try:
        supervisor._acquire_installed_runtime_lock(Path("unused-home"))
    except supervisor.WebShellLaunchError as result:
        assert "unsupported" in str(result)
    else:
        raise AssertionError("unavailable native locking was accepted")
    create_home.assert_not_called()

try:
    process._ExactChildCustody()
except RuntimeError as result:
    assert "unsupported" in str(result)
else:
    raise AssertionError("unavailable exact-child custody was accepted")
"""
        result = subprocess.run(
            [sys.executable, "-S", "-B", "-c", script],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("branespace", result.stdout)
        self.assertEqual(result.stderr, "")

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

    def test_first_launch_opens_secret_without_writing_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            stdout = io.StringIO()
            stderr = io.StringIO()

            def launch(_spec, *, trusted_launch_sink, setup_launch_sink):
                trusted_launch_sink(TrustedWebShellLaunch(TRUSTED_URL))
                return 0

            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control",
                    side_effect=WebShellControlUnavailableError("not running"),
                ),
                patch(
                    "branespace.app.cli.commands.common.web_shell.launch_web_shell",
                    side_effect=launch,
                ),
                patch("branespace.app.cli.commands.common.web_shell._open_browser_url") as open_url,
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                result = main(_argv(root))

            self.assertEqual(result, 0)
            open_url.assert_called_once_with(TRUSTED_URL, browser="default")
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")

    def test_failure_is_bounded_and_never_echoes_private_cause(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            stdout = io.StringIO()
            stderr = io.StringIO()
            secret_cause = WebShellLaunchError(TRUSTED_URL)
            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control",
                    side_effect=WebShellControlUnavailableError("not running"),
                ),
                patch(
                    "branespace.app.cli.commands.common.web_shell.launch_web_shell",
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

    def test_explicit_setup_uses_distinct_sink_without_attaching_or_disclosing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            setup_url = "http://127.0.0.1:49152/storage-setup#synthetic-private-setup"
            stdout, stderr = io.StringIO(), io.StringIO()

            def launch(spec, *, trusted_launch_sink, setup_launch_sink):
                self.assertTrue(spec.storage_setup)
                setup_launch_sink(setup_url)
                return 0

            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control"
                ) as control,
                patch(
                    "branespace.app.cli.commands.common.web_shell.launch_web_shell",
                    side_effect=launch,
                ),
                patch("branespace.app.cli.commands.common.web_shell._open_browser_url") as open_url,
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                result = main([*_argv(root), "--storage-setup"])
            self.assertEqual(result, 0)
            control.assert_not_called()
            open_url.assert_called_once_with(setup_url, browser="default")
            self.assertEqual(stdout.getvalue() + stderr.getvalue(), "")

    def test_explicit_setup_cannot_attach_to_a_concurrent_normal_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control"
                ) as control,
                patch(
                    "branespace.app.cli.commands.common.web_shell.launch_web_shell",
                    side_effect=WebShellRuntimeAlreadyActiveError("busy"),
                ),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(main([*_argv(root), "--storage-setup"]), 1)
            control.assert_not_called()

    def test_setup_and_origin_rebind_do_not_combine_authorities(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with (
                patch("branespace.app.cli.commands.common.web_shell.launch_web_shell") as launch,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                result = main(
                    [
                        *_argv(Path(temporary).resolve()),
                        "--storage-setup",
                        "--rebind-origin",
                        "--confirm-origin-rebind",
                    ]
                )
            self.assertEqual(result, 1)
            launch.assert_not_called()

    def test_concurrent_launch_race_attaches_to_the_winning_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()

            def control(_home, request):
                if control.calls == 0:
                    control.calls += 1
                    raise WebShellControlUnavailableError("not running yet")
                return WebShellControlResult(
                    request_id=request.request_id,
                    operation=request.operation,
                    state="ok",
                    shell_origin="http://127.0.0.1:49152",
                )

            control.calls = 0
            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control",
                    side_effect=control,
                ) as request_control,
                patch(
                    "branespace.app.cli.commands.common.web_shell.launch_web_shell",
                    side_effect=WebShellRuntimeAlreadyActiveError("won race"),
                ),
                patch("branespace.app.cli.commands.common.web_shell._open_browser_url") as open_url,
            ):
                result = main(_argv(root))

            self.assertEqual(result, 0)
            self.assertEqual(request_control.call_count, 2)
            open_url.assert_called_once_with(
                "http://127.0.0.1:49152",
                browser="default",
            )

    def test_open_attaches_without_minting_and_pair_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            open_result = WebShellControlResult(
                request_id="10000000-0000-4000-8000-000000000001",
                operation="open",
                state="ok",
                shell_origin="http://127.0.0.1:49152",
            )
            pair_result = WebShellControlResult(
                request_id="10000000-0000-4000-8000-000000000002",
                operation="pair",
                state="ok",
                shell_origin="http://127.0.0.1:49152",
                trusted_launch=TrustedWebShellLaunch(TRUSTED_URL),
                pairing_launch_id="10000000-0000-4000-8000-000000000003",
                expires_at="2026-09-05T12:05:00.000000Z",
            )

            def control(_home, request):
                source = open_result if request.operation == "open" else pair_result
                return WebShellControlResult(
                    request_id=request.request_id,
                    operation=request.operation,
                    state=source.state,
                    shell_origin=source.shell_origin,
                    trusted_launch=source.trusted_launch,
                    pairing_launch_id=source.pairing_launch_id,
                    expires_at=source.expires_at,
                )

            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control",
                    side_effect=control,
                ) as request_control,
                patch("branespace.app.cli.commands.common.web_shell._open_browser_url") as open_url,
            ):
                self.assertEqual(
                    main(
                        [
                            "shell",
                            "open",
                            "--home",
                            str(root / "home"),
                            "--browser",
                            "chrome",
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    main(
                        [
                            "shell",
                            "pair",
                            "--home",
                            str(root / "home"),
                            "--browser",
                            "safari",
                        ]
                    ),
                    0,
                )

            self.assertEqual(
                [call.args[1].operation for call in request_control.call_args_list],
                ["open", "pair"],
            )
            self.assertEqual(
                [call.args[1].target_browser for call in request_control.call_args_list],
                ["", "safari"],
            )
            self.assertEqual(
                open_url.call_args_list[0].args,
                ("http://127.0.0.1:49152",),
            )
            self.assertEqual(open_url.call_args_list[0].kwargs, {"browser": "chrome"})
            self.assertEqual(open_url.call_args_list[1].args, (TRUSTED_URL,))
            self.assertEqual(open_url.call_args_list[1].kwargs, {"browser": "safari"})

    def test_origin_rebind_requires_confirmation_then_restarts_as_fresh_pairing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            stderr = io.StringIO()
            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control"
                ) as request_control,
                patch("branespace.app.cli.commands.common.web_shell.launch_web_shell") as launch,
                contextlib.redirect_stderr(stderr),
            ):
                self.assertEqual(main([*_argv(root), "--rebind-origin"]), 1)
            request_control.assert_not_called()
            launch.assert_not_called()
            self.assertIn("explicit confirmation", stderr.getvalue())

            observed_specs = []

            def control(_home, request):
                return WebShellControlResult(
                    request_id=request.request_id,
                    operation="origin_rebind",
                    state="ok",
                    shell_origin="http://127.0.0.1:49152",
                    revoked_binding_count=1,
                )

            def start(spec, *, trusted_launch_sink, setup_launch_sink):
                del trusted_launch_sink
                observed_specs.append(spec)
                return 0

            with (
                patch(
                    "branespace.app.cli.commands.common.web_shell.request_installed_runtime_control",
                    side_effect=control,
                ),
                patch(
                    "branespace.app.cli.commands.common.web_shell.wait_for_web_shell_runtime_exit"
                ) as wait,
                patch(
                    "branespace.app.cli.commands.common.web_shell.launch_web_shell",
                    side_effect=start,
                ),
            ):
                result = main(
                    [
                        *_argv(root),
                        "--rebind-origin",
                        "--confirm-origin-rebind",
                    ]
                )

            self.assertEqual(result, 0)
            wait.assert_called_once_with((root / "home").resolve())
            self.assertTrue(observed_specs[0].rebind_origin)

    def test_windows_default_browser_is_delegated_without_a_child_browser(self):
        from branespace.app.runtime.desktop import windows

        with (
            patch("branespace.app.cli.commands.common.web_shell.sys.platform", "win32"),
            patch.object(windows, "open_default_browser") as open_url,
            patch("webbrowser.get", side_effect=AssertionError("child browser")),
        ):
            _open_browser_url(TRUSTED_URL, browser="default")
            open_url.assert_called_once_with(TRUSTED_URL)
            open_url.side_effect = OSError("unconfirmed")
            with self.assertRaisesRegex(OSError, "unconfirmed"):
                _open_browser_url(TRUSTED_URL, browser="default")
            self.assertEqual(open_url.call_count, 2)

    def test_windows_browser_handoff_is_stdin_data_in_a_closed_environment(self):
        import base64

        from branespace.app.runtime.desktop import windows

        context = (Path("/profile"), Path("/local"), Path("/system"))
        url = TRUSTED_URL + "&opaque='$(&not-code)'"
        with (
            patch.object(windows, "desktop_context", return_value=context),
            patch(
                "subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"opened")
            ) as run,
            patch.dict("os.environ", {"UNRELATED_SECRET": "not-for-browser-helper"}),
        ):
            windows.open_default_browser(url)
        args, options = run.call_args
        command = args[0]
        self.assertEqual(command[0], str(context[2] / "WindowsPowerShell/v1.0/powershell.exe"))
        self.assertIn("-Sta", command)
        script = base64.b64decode(command[-1]).decode("utf-16-le")
        self.assertIn("$desktop.Document.Application", script)
        self.assertNotIn(url, script)
        self.assertEqual(options["input"], url.encode())
        self.assertEqual(options["env"], windows.desktop_environment(context))
        self.assertNotIn("UNRELATED_SECRET", options["env"])
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertTrue(options["close_fds"])
        self.assertEqual(options["timeout"], 15)

    def test_windows_browser_rejects_nonlocal_and_malformed_urls_before_launch(self):
        from branespace.app.runtime.desktop import windows

        with patch.object(windows, "desktop_context") as context, patch("subprocess.run") as run:
            for url in (
                "",
                None,
                "file:///C:/Windows/notepad.exe",
                "https://example.com/",
                "http://localhost:49152/",
                "http://127.0.0.1:0/",
                "http://127.0.0.1:99999/",
                "http://user@127.0.0.1:49152/",
                "http://127.0.0.1:49152.evil/",
                TRUSTED_URL + "\nsecret",
                TRUSTED_URL + "\0secret",
                TRUSTED_URL + "x" * 16384,
            ):
                with (
                    self.subTest(url_type=type(url).__name__),
                    self.assertRaisesRegex(ValueError, "^Windows browser URL is invalid$"),
                ):
                    windows.open_default_browser(url)
            context.assert_not_called()
            run.assert_not_called()

    def test_windows_browser_uncertainty_is_redacted_and_never_retried(self):
        from branespace.app.runtime.desktop import windows

        context = (Path("/profile"), Path("/local"), Path("/system"))
        cases = (
            subprocess.CompletedProcess([], 75, b"private failure"),
            subprocess.CompletedProcess([], 0, b"opened but unexpected"),
            OSError(TRUSTED_URL),
            subprocess.TimeoutExpired([TRUSTED_URL], 15, output=b"private failure"),
        )
        for case in cases:
            with (
                patch.object(windows, "desktop_context", return_value=context),
                patch("subprocess.run") as run,
                self.assertRaisesRegex(
                    OSError, "^Windows browser launch was not confirmed$"
                ) as caught,
            ):
                if isinstance(case, Exception):
                    run.side_effect = case
                else:
                    run.return_value = case
                windows.open_default_browser(TRUSTED_URL)
            run.assert_called_once()
            self.assertTrue(caught.exception.__suppress_context__)

    def test_edge_uses_the_named_macos_controller(self) -> None:
        with (
            patch("branespace.app.cli.commands.common.web_shell.sys.platform", "darwin"),
            patch(
                "branespace.app.cli.commands.common.web_shell.webbrowser.MacOSXOSAScript",
                create=True,
            ) as controller_type,
        ):
            controller_type.return_value.open.return_value = True

            _open_browser_url("http://127.0.0.1:49152", browser="edge")

        controller_type.assert_called_once_with("Microsoft Edge")
        controller_type.return_value.open.assert_called_once_with(
            "http://127.0.0.1:49152",
            new=2,
            autoraise=True,
        )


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
