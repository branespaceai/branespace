"""Production Web Shell launch command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from branespace.app.cli.commands.administration import plugin_source_roots_from_args
from branespace.app.runtime.web_shell_protocol import TrustedWebShellLaunch
from branespace.app.runtime.web_shell_supervisor import (
    WebShellLaunchError,
    WebShellLaunchSpec,
    launch_web_shell,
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
    add_home_argument(launch_parser)
    add_plugin_source_roots_argument(launch_parser)
    launch_parser.add_argument("--shell-artifact", type=Path, required=True)
    launch_parser.add_argument("--shell-compatibility", type=Path, required=True)
    launch_parser.add_argument(
        "--expected-shell-compatibility-sha256",
        required=True,
        help="Exact authenticated sha256:<hex> digest of the compatibility record.",
    )
    launch_parser.add_argument("--core-compatibility-lock", type=Path, required=True)
    launch_parser.add_argument("--core-wheel", type=Path, required=True)
    launch_parser.add_argument("--integration-contract", type=Path, required=True)
    launch_parser.set_defaults(func=run_web_shell_launch)


def run_web_shell_launch(args: argparse.Namespace) -> int:
    spec = WebShellLaunchSpec(
        compatibility_record_path=_absolute(args.shell_compatibility),
        expected_compatibility_record_sha256=args.expected_shell_compatibility_sha256,
        compatibility_lock_path=_absolute(args.core_compatibility_lock),
        shell_archive_path=_absolute(args.shell_artifact),
        core_wheel_path=_absolute(args.core_wheel),
        integration_contract_path=_absolute(args.integration_contract),
        app_home=resolve_home(args.home),
        plugin_source_roots=tuple(_absolute(root) for root in plugin_source_roots_from_args(args)),
    )
    try:
        return launch_web_shell(spec, trusted_launch_sink=_write_trusted_launch)
    except OSError, WebShellLaunchError, ValueError:
        print("Production Web Shell launch failed.", file=sys.stderr)
        return 1


def _write_trusted_launch(launch: TrustedWebShellLaunch) -> None:
    if type(launch) is not TrustedWebShellLaunch:
        raise WebShellLaunchError("trusted Web Shell launch is unavailable.")
    line = f"{launch.url}\n"
    written = sys.stdout.write(line)
    if written != len(line):
        raise OSError("trusted Web Shell launch output was incomplete")
    sys.stdout.flush()


def _absolute(path: Path) -> Path:
    return path.expanduser().absolute()
