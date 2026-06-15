from __future__ import annotations

import argparse
import platform
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from branespace import __version__
from branespace.app.runtime.environment import (
    REQUIRED_PYTHON_SERIES,
    is_virtual_environment,
    python_target_status,
)
from branespace.app.runtime.plugin_sources import discover_source_plugins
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
    connect_database,
    database_path,
    initialize_database_with_result,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import (
    PluginLifecycleReadError,
    SQLitePluginLifecycleStore,
    read_plugin_lifecycle_records,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
)
from branespace.kernel.services.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord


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

    plugins_parser = subcommands.add_parser(
        "plugins",
        help="Inspect local plugin source and lifecycle state.",
    )
    plugin_subcommands = plugins_parser.add_subparsers(
        dest="plugin_command",
        required=True,
    )
    plugins_list_parser = plugin_subcommands.add_parser(
        "list",
        help="List source-discovered and durable plugin lifecycle state.",
    )
    add_home_argument(plugins_list_parser)
    add_plugin_source_roots_argument(plugins_list_parser)
    plugins_list_parser.set_defaults(func=run_plugins_list)

    plugins_install_parser = plugin_subcommands.add_parser(
        "install",
        help="Install a source-discovered plugin into durable local lifecycle state.",
    )
    plugins_install_parser.add_argument("plugin_id", help="Canonical plugin id to install.")
    add_home_argument(plugins_install_parser)
    add_plugin_source_roots_argument(plugins_install_parser)
    plugins_install_parser.set_defaults(func=run_plugins_install)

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


def run_plugins_list(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    source_roots = plugin_source_roots_from_args(args)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)

    print(f"Branespace home: {app_home}")
    if source_roots:
        print("Plugin source roots:")
        for source_root in source_roots:
            print(f"  - {source_root}")
    else:
        print("Plugin source roots: none")

    print(
        "Source manifests: "
        f"{len(discovery.records)} discovered, "
        f"{len(discovery.errors)} invalid, "
        f"{len(discovery.conflicts)} conflicts"
    )
    for error in discovery.errors:
        print(f"  invalid: {error.manifest_path} ({error.message})")
    for conflict in discovery.conflicts:
        print(f"  conflict: {conflict.canonical_id}")
        for manifest_path in conflict.manifest_paths:
            print(f"    - {manifest_path}")

    if lifecycle_error is None:
        print(
            f"Lifecycle registry: {len(lifecycle_records)} durable {record_word(lifecycle_records)}"
        )
    else:
        print(f"Lifecycle registry: unavailable ({lifecycle_error})")

    source_by_id = {record.manifest.id: record for record in discovery.records}
    lifecycle_by_id = {record.plugin_id: record for record in lifecycle_records}
    plugin_ids = tuple(sorted(set(source_by_id) | set(lifecycle_by_id)))
    if not plugin_ids:
        print("No plugins found.")
        return 0

    print("Plugins:")
    for plugin_id in plugin_ids:
        print_plugin_entry(
            plugin_id=plugin_id,
            source_record=source_by_id.get(plugin_id),
            lifecycle_record=lifecycle_by_id.get(plugin_id),
            lifecycle_unavailable=lifecycle_error is not None,
        )
    return 0


def run_plugins_install(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        print(
            "Branespace home is not initialized; run `branespace init` first.",
            file=sys.stderr,
        )
        return 1

    discovery = discover_source_plugins(plugin_source_roots_from_args(args))
    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            already_installed = lifecycle.get(args.plugin_id) is not None
            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            record = service.install_from_source_catalog(
                plugin_id=args.plugin_id,
                source_catalog=discovery,
                actor_id=None,
            )
    except PluginLifecycleValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if already_installed:
        print(f"Plugin already installed: {record.plugin_id}")
    else:
        print(f"Installed plugin: {record.plugin_id}")
    print(f"name: {record.name}")
    print(f"version: {record.version}")
    print(f"state: {record.state.value}")
    enabled = "yes" if record.state is PluginLifecycleState.ENABLED else "no"
    print(f"enabled: {enabled}")
    print("activated: no")
    print("runtime_loaded: no")
    return 0


def lifecycle_records_for_home(
    app_home: Path,
) -> tuple[tuple[PluginLifecycleRecord, ...], str | None]:
    db_path = database_path(app_home)
    if not db_path.exists():
        return (), "database missing"
    try:
        return read_plugin_lifecycle_records(db_path), None
    except PluginLifecycleReadError as exc:
        return (), str(exc)


def print_plugin_entry(
    *,
    plugin_id: str,
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
    lifecycle_unavailable: bool,
) -> None:
    print(plugin_id)
    print(f"  name: {plugin_name(source_record, lifecycle_record)}")
    print(f"  version: {plugin_version(source_record, lifecycle_record)}")
    if source_record is None:
        print("  source: not discovered")
    else:
        print("  source: discovered")
        print(f"  manifest: {source_record.manifest_path}")

    if lifecycle_unavailable:
        print("  installed: unavailable")
        print("  enabled: unavailable")
    elif lifecycle_record is None:
        print("  installed: no")
        print("  enabled: no")
    else:
        print("  installed: yes")
        print(f"  lifecycle_state: {lifecycle_record.state.value}")
        enabled = "yes" if lifecycle_record.state is PluginLifecycleState.ENABLED else "no"
        print(f"  enabled: {enabled}")

    print("  activated: no")
    print("  runtime_loaded: no")


def plugin_name(
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
) -> str:
    if source_record is not None:
        return source_record.manifest.name
    if lifecycle_record is not None:
        return lifecycle_record.name
    return "unknown"


def plugin_version(
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
) -> str:
    if source_record is not None:
        return source_record.manifest.version
    if lifecycle_record is not None:
        return lifecycle_record.version
    return "unknown"


def record_word(records: Sequence[PluginLifecycleRecord]) -> str:
    return "record" if len(records) == 1 else "records"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
