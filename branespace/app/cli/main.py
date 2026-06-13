from __future__ import annotations

import argparse
import platform
import sys
from collections.abc import Sequence
from pathlib import Path

from branespace import __version__
from branespace.app.runtime.environment import (
    REQUIRED_PYTHON_SERIES,
    is_virtual_environment,
    python_target_status,
)
from branespace.app.runtime.status import local_kernel_status
from branespace.app.server.main import (
    DEFAULT_SERVER_HOST,
    DEFAULT_SERVER_PORT,
    ServerDependencyError,
    run_server,
)
from branespace.bootstrap.home.paths import (
    BRANESPACE_HOME_DIRS,
    ensure_home,
    expected_directories,
    resolve_home,
)
from branespace.data_layer.sqlite.database.manager import (
    MIGRATION_TABLE,
    database_path,
    initialize_database_with_result,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="branespace",
        description="Branespace local-first semantic operating substrate.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subcommands = parser.add_subparsers(dest="command", required=True)

    init_parser = subcommands.add_parser(
        "init",
        help="Create the local Branespace home directory scaffold.",
    )
    add_home_argument(init_parser)
    init_parser.set_defaults(func=run_init)

    dev_parser = subcommands.add_parser(
        "dev",
        help="Prepare for the local development server.",
    )
    add_home_argument(dev_parser)
    add_plugin_source_roots_argument(dev_parser)
    dev_parser.set_defaults(func=run_dev)

    doctor_parser = subcommands.add_parser(
        "doctor",
        help="Report local Branespace environment status.",
    )
    add_home_argument(doctor_parser)
    add_plugin_source_roots_argument(doctor_parser)
    doctor_parser.set_defaults(func=run_doctor)

    serve_parser = subcommands.add_parser(
        "serve",
        help="Run the local Branespace HTTP status surface.",
    )
    add_home_argument(serve_parser)
    add_plugin_source_roots_argument(serve_parser)
    serve_parser.add_argument(
        "--host",
        default=DEFAULT_SERVER_HOST,
        help="HTTP bind host. Defaults to loopback only.",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_SERVER_PORT,
        help="HTTP bind port.",
    )
    serve_parser.set_defaults(func=run_serve)

    return parser


def add_home_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Override the Branespace home directory.",
    )


def add_plugin_source_roots_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--plugin-source-root",
        dest="plugin_source_roots",
        action="append",
        type=Path,
        default=None,
        help="Explicit plugin source catalog root to inspect. May be repeated.",
    )


def plugin_source_roots_from_args(args: argparse.Namespace) -> tuple[Path, ...]:
    return tuple(args.plugin_source_roots or ())


def run_init(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    already_initialized = app_home.exists()
    ensure_home(app_home)
    database = initialize_database_with_result(app_home)

    state = "already initialized" if already_initialized else "initialized"
    print(f"Branespace home {state} at {app_home}")
    print("Expected directories:")
    for relative_dir in BRANESPACE_HOME_DIRS:
        print(f"  - {relative_dir}")
    print(f"SQLite database initialized at {database.path}")
    print(f"Migration table: {MIGRATION_TABLE}")
    print(f"Applied migrations: {database.applied_count}")
    return 0


def run_dev(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    ensure_home(app_home)
    database = initialize_database_with_result(app_home)
    status = local_kernel_status(
        app_home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )
    status_label = "healthy" if status.healthy else "unhealthy"

    print(f"Branespace development home ready at {app_home}")
    print(f"SQLite database: {database.path}")
    print(f"Applied migrations this run: {database.applied_count}")
    print(f"Kernel status: {status_label}")
    for check in status.checks:
        print(f"  - {check.name}: {check.state.value} ({check.detail})")
    print("No HTTP server started by this command.")
    print(f"Run local HTTP status surface: branespace serve --home {app_home}")
    return 0 if status.healthy else 1


def run_doctor(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    print(f"Branespace version: {__version__}")
    print(f"Python version: {platform.python_version()}")
    print(f"Required Python: {REQUIRED_PYTHON_SERIES}")
    print(f"Python target: {python_target_status()}")
    venv_state = "active" if is_virtual_environment() else "inactive"
    print(f"Virtual environment: {venv_state}")
    print(f"Branespace home: {app_home}")

    if not app_home.exists():
        print("Status: not initialized (run `branespace init`).")
        return 0

    missing_dirs = [
        relative_dir
        for relative_dir, directory in zip(
            BRANESPACE_HOME_DIRS,
            expected_directories(app_home),
            strict=True,
        )
        if not directory.is_dir()
    ]
    if missing_dirs:
        print("Status: incomplete initialization.")
        print("Missing directories:")
        for relative_dir in missing_dirs:
            print(f"  - {relative_dir}")
    else:
        print("Status: initialized.")

    db_path = database_path(app_home)
    database_state = "present" if db_path.exists() else "not created yet"
    print(f"SQLite database: {database_state}")
    status = local_kernel_status(
        app_home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )
    status_label = "healthy" if status.healthy else "unhealthy"
    print(f"Kernel status: {status_label}")
    for check in status.checks:
        print(f"  - {check.name}: {check.state.value} ({check.detail})")
    return 0


def run_serve(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    print(f"Starting Branespace HTTP server at http://{args.host}:{args.port}")
    print(f"Branespace home: {app_home}")
    try:
        return run_server(
            app_home=app_home,
            host=args.host,
            port=args.port,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ServerDependencyError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
