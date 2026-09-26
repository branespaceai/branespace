from __future__ import annotations

import argparse
import platform
import shlex
import sys
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

from branespace import __version__
from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.runtime.inspection.environment import (
    REQUIRED_PYTHON_SERIES,
    is_virtual_environment,
    python_target_status,
    tls_trust_store_status,
)
from branespace.app.runtime.inspection.status import local_kernel_status
from branespace.app.runtime.web_shell.processes import WebShellLaunchError
from branespace.app.server.application.main import (
    DEFAULT_SERVER_HOST,
    DEFAULT_SERVER_PORT,
    SHELL_AUTHORITY_HANDOFF_CODE_ERROR,
    SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR,
    ServerDependencyError,
    ShellAuthorityHandoffCodeError,
    ShellAuthorityHandoffLaunchUrlError,
)
from branespace.app.services.extensions.management.lifecycle import list_plugins
from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
)
from branespace.bootstrap.home.installed_runtime import InstalledRuntimeMetadataError
from branespace.bootstrap.home.paths import (
    BRANESPACE_HOME_DIRS,
    ensure_home,
    expected_directories,
    resolve_home,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    MIGRATION_TABLE,
    MigrationError,
    applied_migrations,
    connect_readonly_database,
    database_path,
    initialize_database_with_result,
    inspect_database,
    load_migrations,
)

CommandHandler = Callable[[argparse.Namespace], int]
ParserArgumentAdder = Callable[[argparse.ArgumentParser], None]
ServerRunner = Callable[..., int]


def register_node_parsers(
    subcommands: argparse._SubParsersAction[argparse.ArgumentParser],
    *,
    add_home_argument: ParserArgumentAdder,
    add_plugin_source_roots_argument: ParserArgumentAdder,
    run_init: CommandHandler,
    run_dev: CommandHandler,
    run_doctor: CommandHandler,
    run_serve: CommandHandler,
) -> None:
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
    serve_parser.add_argument(
        "--shell-url",
        default=None,
        help=(
            "Print a trusted Web Shell launch URL containing a one-time "
            "handoff code, and supervise Core replacement after plugin changes. "
            "Use http://127.0.0.1:<port>/ and Core host 127.0.0.1. "
            "Vite remains separately owned. The authority token is never printed."
        ),
    )
    serve_parser.set_defaults(func=run_serve)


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


def run_doctor(
    args: argparse.Namespace,
    *,
    tls_trust_store_status_reader: Callable[[], str] = tls_trust_store_status,
) -> int:
    app_home = resolve_home(args.home)
    print(f"Branespace version: {__version__}")
    print(f"Python version: {platform.python_version()}")
    print(f"Required Python: {REQUIRED_PYTHON_SERIES}")
    print(f"Python target: {python_target_status()}")
    venv_state = "active" if is_virtual_environment() else "inactive"
    print(f"Virtual environment: {venv_state}")
    print(f"Python TLS trust store: {tls_trust_store_status_reader()}")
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


def run_serve(args: argparse.Namespace, *, server_runner: ServerRunner) -> int:
    app_home = resolve_home(args.home)
    plugin_source_roots = plugin_source_roots_from_args(args)
    try:
        validate_existing_database_before_serve(app_home)
    except MigrationError as exc:
        print(
            f"Branespace database readiness check failed; server was not started: {exc}",
            file=sys.stderr,
        )
        return 1
    except DATABASE_OPERATION_ERRORS as exc:
        print(
            f"Branespace database readiness check failed; server was not started: {exc}",
            file=sys.stderr,
        )
        return 1

    print(f"Starting Branespace HTTP server at http://{args.host}:{args.port}")
    print(f"Branespace home: {app_home}")
    warn_pending_plugin_release_replacements(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        managed_shell=args.shell_url is not None,
    )
    try:
        return server_runner(
            app_home=app_home,
            host=args.host,
            port=args.port,
            plugin_source_roots=plugin_source_roots,
            shell_launch_url=args.shell_url,
        )
    except ServerDependencyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ShellAuthorityHandoffLaunchUrlError:
        print(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR, file=sys.stderr)
        return 1
    except ShellAuthorityHandoffCodeError:
        print(SHELL_AUTHORITY_HANDOFF_CODE_ERROR, file=sys.stderr)
        return 1
    except InstalledRuntimeMetadataError as exc:
        print(f"Shell browser connection could not be prepared: {exc}", file=sys.stderr)
        return 1
    except WebShellLaunchError as exc:
        print(f"Branespace development launch could not continue: {exc}", file=sys.stderr)
        return 1


def validate_existing_database_before_serve(app_home: Path) -> None:
    """Refuse stale or unrecognized homes without mutating them from `serve`."""

    db_path = database_path(app_home)
    if db_path.is_symlink():
        raise MigrationError(
            "Database path is a symbolic link. Refusing to use an indirect database."
        )
    if not db_path.is_file():
        return

    inspection = inspect_database(db_path)
    if not inspection.reachable:
        raise MigrationError("Existing database could not be inspected.")
    if MIGRATION_TABLE not in inspection.tables:
        raise MigrationError(
            "Existing database has no Branespace migration ledger. "
            "Refusing to initialize it implicitly from `serve`."
        )
    if inspection.migration_problem is None:
        return

    if has_recognized_missing_migration_tail(db_path):
        upgrade_command = shlex.join(("branespace", "init", "--home", str(app_home)))
        raise MigrationError(
            f"{inspection.migration_problem} "
            "Stop every process using this home, then run: "
            f"{upgrade_command}"
        )

    raise MigrationError(
        f"{inspection.migration_problem} "
        "Keep the node stopped, preserve the affected home privately, and "
        "restore a separately verified pre-failure snapshot or diagnose the "
        "migration ledger. Do not run migrations against this home."
    )


def has_recognized_missing_migration_tail(db_path: Path) -> bool:
    """Return true only for an exact packaged-migration prefix missing its tail."""

    expected = load_migrations()
    with closing(connect_readonly_database(db_path)) as connection:
        applied = applied_migrations(connection)

    if not applied or len(applied) >= len(expected):
        return False
    return all(
        existing.version == packaged.version
        and existing.name == packaged.name
        and existing.checksum == packaged.checksum
        for existing, packaged in zip(applied, expected, strict=False)
    )


def warn_pending_plugin_release_replacements(
    *,
    app_home: Path,
    plugin_source_roots: Sequence[Path],
    managed_shell: bool = False,
) -> None:
    result = list_plugins(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    pending = tuple(
        entry
        for entry in result.entries
        if entry.installed is True
        and entry.source_version is not None
        and entry.lifecycle_version is not None
        and entry.source_version != entry.lifecycle_version
    )
    if not pending:
        return

    print(
        "Warning: plugin source releases differ from durable installed releases:",
        file=sys.stderr,
    )
    for entry in pending:
        print(
            f"  - {entry.plugin_id}: installed {entry.lifecycle_version}, "
            f"source {entry.source_version}",
            file=sys.stderr,
        )
    if managed_shell:
        print(
            "Review these releases in System → Settings → Plugins. "
            "The supervised launcher applies approved lifecycle changes "
            "through Core replacement and browser reconnection.",
            file=sys.stderr,
        )
        return

    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    print(
        "Restarting Branespace does not replace or reactivate plugin releases. "
        "Stop this process, then run the state-aware replacement commands below "
        "before restarting `branespace serve`:",
        file=sys.stderr,
    )
    for entry in pending:
        print(
            "  "
            + shlex.join(
                plugin_release_replacement_command(
                    action="install",
                    plugin_id=entry.plugin_id,
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                )
            ),
            file=sys.stderr,
        )
        if entry.enabled is True:
            print(
                "  "
                + shlex.join(
                    plugin_release_replacement_command(
                        action="enable",
                        plugin_id=entry.plugin_id,
                        app_home=app_home,
                        plugin_source_roots=(),
                    )
                ),
                file=sys.stderr,
            )
        activation_status = activation_statuses.get(entry.plugin_id)
        if (
            entry.enabled is True
            and activation_status is not None
            and activation_status.activated
            and activation_status.version == entry.lifecycle_version
        ):
            print(
                "  "
                + shlex.join(
                    plugin_release_replacement_command(
                        action="activate",
                        plugin_id=entry.plugin_id,
                        app_home=app_home,
                        plugin_source_roots=plugin_source_roots,
                    )
                ),
                file=sys.stderr,
            )
    if activation_error is not None:
        print(
            "Activation history is unavailable, so no activation commands were "
            "inferred. Inspect `branespace plugins preflight` before activating.",
            file=sys.stderr,
        )


def plugin_release_replacement_command(
    *,
    action: str,
    plugin_id: str,
    app_home: Path,
    plugin_source_roots: Sequence[Path],
) -> tuple[str, ...]:
    command = [
        "branespace",
        "plugins",
        action,
        plugin_id,
        "--home",
        str(app_home),
    ]
    for root in plugin_source_roots:
        command.extend(("--plugin-source-root", str(root)))
    return tuple(command)


__all__ = [
    "has_recognized_missing_migration_tail",
    "plugin_release_replacement_command",
    "register_node_parsers",
    "run_dev",
    "run_doctor",
    "run_init",
    "run_serve",
    "validate_existing_database_before_serve",
    "warn_pending_plugin_release_replacements",
]
