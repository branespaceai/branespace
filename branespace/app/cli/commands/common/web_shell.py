"""Production Web Shell launch command."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.runtime.web_shell.control import (
    WEB_SHELL_CONTROL_BROWSER_TARGETS,
    WebShellControlRequest,
    WebShellControlUnavailableError,
    request_installed_runtime_control,
)
from branespace.app.runtime.web_shell.protocol import TrustedWebShellLaunch
from branespace.app.runtime.web_shell.supervisor import (
    WebShellLaunchError,
    WebShellLaunchSpec,
    WebShellRuntimeAlreadyActiveError,
    launch_web_shell,
    wait_for_web_shell_runtime_exit,
)
from branespace.bootstrap.home.paths import resolve_home

ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]


def register_web_shell_parsers(
    subcommands: Any,
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
) -> None:
    shell_parser = subcommands.add_parser(
        "shell",
        help="Launch the exact compatible production Web Shell and Core pair.",
    )
    shell_commands = shell_parser.add_subparsers(dest="shell_command", required=True)
    launch_parser = shell_commands.add_parser(
        "launch",
        help="Verify and supervise one production Web Shell release.",
    )
    add_release_arguments(
        launch_parser,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )
    launch_parser.add_argument(
        "--rebind-origin",
        action="store_true",
        help="Choose a new stable Shell origin and revoke old-origin browser bindings.",
    )
    launch_parser.add_argument(
        "--confirm-origin-rebind",
        action="store_true",
        help="Confirm that every browser profile must be paired again.",
    )
    launch_parser.add_argument(
        "--storage-setup",
        action="store_true",
        help="Explicitly open database setup for an interrupted or existing home.",
    )
    launch_parser.add_argument(
        "--browser",
        choices=WEB_SHELL_CONTROL_BROWSER_TARGETS,
        default="default",
    )
    launch_parser.set_defaults(func=run_web_shell_launch)

    open_parser = shell_commands.add_parser(
        "open",
        help="Open the running installed Shell without minting authority.",
    )
    add_home_argument(open_parser)
    open_parser.add_argument(
        "--browser",
        choices=WEB_SHELL_CONTROL_BROWSER_TARGETS,
        default="default",
    )
    open_parser.set_defaults(func=run_web_shell_open)

    pair_parser = shell_commands.add_parser(
        "pair",
        help="Explicitly pair one browser profile with the running Shell.",
    )
    add_home_argument(pair_parser)
    pair_parser.add_argument(
        "--browser",
        choices=WEB_SHELL_CONTROL_BROWSER_TARGETS,
        default="default",
    )
    pair_parser.set_defaults(func=run_web_shell_pair)

    status_parser = shell_commands.add_parser(
        "status",
        help="Check the running installed Shell control endpoint.",
    )
    add_home_argument(status_parser)
    status_parser.set_defaults(func=run_web_shell_status)

    shutdown_parser = shell_commands.add_parser(
        "shutdown",
        help="Stop the running installed Shell under native control custody.",
    )
    add_home_argument(shutdown_parser)
    shutdown_parser.set_defaults(func=run_web_shell_shutdown)

    from branespace.app.cli.commands.desktop.service import register_service_parsers

    register_service_parsers(
        shell_commands,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )
    from branespace.app.cli.commands.desktop.application import register_app_parser

    register_app_parser(shell_commands, add_home_argument=add_home_argument)


def add_release_arguments(parser, *, add_home_argument, add_plugin_source_roots_argument) -> None:
    add_home_argument(parser)
    add_plugin_source_roots_argument(parser)
    parser.add_argument("--shell-artifact", type=Path, required=True)
    parser.add_argument("--shell-compatibility", type=Path, required=True)
    parser.add_argument(
        "--expected-shell-compatibility-sha256",
        required=True,
        help="Exact authenticated sha256:<hex> digest of the compatibility record.",
    )
    parser.add_argument("--core-compatibility-lock", type=Path, required=True)
    parser.add_argument("--core-wheel", type=Path, required=True)
    parser.add_argument("--integration-contract", type=Path, required=True)


def launch_spec_from_args(args: argparse.Namespace) -> WebShellLaunchSpec:
    return WebShellLaunchSpec(
        compatibility_record_path=_absolute(args.shell_compatibility),
        expected_compatibility_record_sha256=args.expected_shell_compatibility_sha256,
        compatibility_lock_path=_absolute(args.core_compatibility_lock),
        shell_archive_path=_absolute(args.shell_artifact),
        core_wheel_path=_absolute(args.core_wheel),
        integration_contract_path=_absolute(args.integration_contract),
        app_home=resolve_home(args.home),
        plugin_source_roots=tuple(_absolute(root) for root in plugin_source_roots_from_args(args)),
        rebind_origin=getattr(args, "rebind_origin", False),
        storage_setup=getattr(args, "storage_setup", False),
    )


def run_web_shell_launch(args: argparse.Namespace) -> int:
    if args.rebind_origin != args.confirm_origin_rebind:
        print("Production Web Shell origin rebind requires explicit confirmation.", file=sys.stderr)
        return 1
    if args.storage_setup and args.rebind_origin:
        print("Database setup and origin rebind require separate launches.", file=sys.stderr)
        return 1
    spec = launch_spec_from_args(args)
    try:
        if args.rebind_origin:
            _request_running_origin_rebind(spec.app_home)
        elif not args.storage_setup and _open_running_shell(spec.app_home, browser=args.browser):
            return 0
        try:
            return launch_web_shell(
                spec,
                trusted_launch_sink=lambda launch: _open_trusted_launch(
                    launch,
                    browser=args.browser,
                ),
                setup_launch_sink=lambda url: _open_browser_url(url, browser=args.browser),
            )
        except WebShellRuntimeAlreadyActiveError:
            if (
                not args.rebind_origin
                and not args.storage_setup
                and _open_running_shell(
                    spec.app_home,
                    browser=args.browser,
                )
            ):
                return 0
            raise
    except OSError, WebShellControlUnavailableError, WebShellLaunchError, ValueError:
        print("Production Web Shell launch failed.", file=sys.stderr)
        return 1


def _request_running_origin_rebind(home: Path) -> None:
    try:
        result = request_installed_runtime_control(
            home,
            WebShellControlRequest.create(
                "origin_rebind",
                confirm_origin_rebind=True,
            ),
        )
    except WebShellControlUnavailableError:
        return
    if result.state != "ok":
        raise WebShellControlUnavailableError("origin rebind is unavailable")
    wait_for_web_shell_runtime_exit(home)


def run_web_shell_open(args: argparse.Namespace) -> int:
    try:
        if not _open_running_shell(resolve_home(args.home), browser=args.browser):
            raise WebShellControlUnavailableError("runtime is unavailable")
        return 0
    except OSError, ValueError, WebShellControlUnavailableError:
        print("Installed Web Shell is unavailable.", file=sys.stderr)
        return 1


def run_web_shell_pair(args: argparse.Namespace) -> int:
    try:
        result = request_installed_runtime_control(
            resolve_home(args.home),
            WebShellControlRequest.create(
                "pair",
                target_browser=args.browser,
            ),
        )
        if result.state != "ok" or result.trusted_launch is None:
            raise WebShellControlUnavailableError("pairing is unavailable")
        _open_trusted_launch(result.trusted_launch, browser=args.browser)
        return 0
    except OSError, ValueError, WebShellControlUnavailableError:
        print("Installed Web Shell pairing failed.", file=sys.stderr)
        return 1


def run_web_shell_status(args: argparse.Namespace) -> int:
    try:
        result = request_installed_runtime_control(
            resolve_home(args.home),
            WebShellControlRequest.create("status"),
        )
        if result.state != "ok":
            raise WebShellControlUnavailableError("runtime is unavailable")
        print(f"Installed Web Shell is running at {result.shell_origin}")
        return 0
    except OSError, ValueError, WebShellControlUnavailableError:
        print("Installed Web Shell is unavailable.", file=sys.stderr)
        return 1


def run_web_shell_shutdown(args: argparse.Namespace) -> int:
    try:
        result = request_installed_runtime_control(
            resolve_home(args.home),
            WebShellControlRequest.create("shutdown"),
        )
        if result.state != "ok":
            raise WebShellControlUnavailableError("shutdown is unavailable")
        return 0
    except OSError, ValueError, WebShellControlUnavailableError:
        print("Installed Web Shell shutdown failed.", file=sys.stderr)
        return 1


def _open_running_shell(home: Path, *, browser: str) -> bool:
    try:
        result = request_installed_runtime_control(
            home,
            WebShellControlRequest.create("open"),
        )
    except WebShellControlUnavailableError:
        return False
    if result.state != "ok":
        raise WebShellControlUnavailableError("runtime is unavailable")
    _open_browser_url(result.shell_origin, browser=browser)
    return True


def _open_trusted_launch(launch: TrustedWebShellLaunch, *, browser: str) -> None:
    if type(launch) is not TrustedWebShellLaunch:
        raise WebShellLaunchError("trusted Web Shell launch is unavailable.")
    _open_browser_url(launch.url, browser=browser)


def _open_browser_url(url: str, *, browser: str) -> None:
    if type(url) is not str or not url or browser not in WEB_SHELL_CONTROL_BROWSER_TARGETS:
        raise ValueError("browser launch is invalid")
    if browser == "default" and sys.platform == "win32":
        from branespace.app.runtime.desktop.windows import open_default_browser

        open_default_browser(url)
        return
    if browser == "default":
        controller = webbrowser.get()
    elif browser == "edge" and sys.platform == "darwin":
        macos_controller = getattr(webbrowser, "MacOSXOSAScript", None)
        if macos_controller is None:
            raise OSError("browser controller is unavailable")
        controller = macos_controller("Microsoft Edge")
    else:
        controller = webbrowser.get("microsoft-edge" if browser == "edge" else browser)
    if not controller.open(url, new=2, autoraise=True):
        raise OSError("browser did not accept the Shell launch")


def _absolute(path: Path) -> Path:
    return path.expanduser().absolute()
