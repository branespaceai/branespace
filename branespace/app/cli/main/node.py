from __future__ import annotations

import argparse
import json
import platform
import shlex
import sys
from collections.abc import Callable, Sequence
from contextlib import ExitStack, nullcontext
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
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.runtime.storage_setup.admission import is_storage_setup_launch
from branespace.app.runtime.web_shell.processes import WebShellLaunchError
from branespace.app.server.application.local_transport import (
    DEFAULT_SERVER_HOST,
    DEFAULT_SERVER_PORT,
    ServerDependencyError,
)
from branespace.app.server.application.shell_launch import (
    SHELL_AUTHORITY_HANDOFF_CODE_ERROR,
    SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR,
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
    EMPTY_HOME_REQUIRED,
    default_home,
    expected_directories,
    resolve_home,
)
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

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
    init_parser.add_argument(
        "--storage-engine",
        help="Select the new instance's admitted storage engine (default: sqlite).",
    )
    init_parser.add_argument(
        "--destination",
        type=Path,
        help="Private non-secret destination JSON for the selected adapter.",
    )
    init_parser.add_argument(
        "--storage-provider", help="Select an explicitly admitted storage package."
    )
    init_parser.set_defaults(func=run_init)

    maintain_parser = subcommands.add_parser(
        "storage-maintain",
        help="Admit updated selected storage code after stopping personal Core.",
    )
    add_home_argument(maintain_parser)
    maintain_parser.set_defaults(func=run_storage_maintain)

    provider_parser = subcommands.add_parser(
        "storage-provider", help="Inspect or explicitly admit trusted storage infrastructure."
    )
    provider_commands = provider_parser.add_subparsers(dest="storage_action", required=True)
    host_parser = provider_commands.add_parser(
        "host", help="Show the current storage API fingerprint."
    )
    host_parser.set_defaults(func=run_storage_provider)
    list_parser = provider_commands.add_parser(
        "list", help="Show this home's admitted package pins."
    )
    add_home_argument(list_parser)
    list_parser.set_defaults(func=run_storage_provider)
    inspect_parser = provider_commands.add_parser(
        "inspect", help="Inspect package bytes without loading code."
    )
    inspect_parser.add_argument("--package", type=Path, required=True)
    inspect_parser.set_defaults(func=run_storage_provider)
    admit_parser = provider_commands.add_parser(
        "admit", help="Pin reviewed bytes while personal Core is stopped."
    )
    add_home_argument(admit_parser)
    admit_parser.add_argument("--package", type=Path, required=True)
    admit_parser.add_argument(
        "--artifact", required=True, help="Exact artifact digest reported by inspect."
    )
    admit_parser.set_defaults(func=run_storage_provider)

    dev_parser = subcommands.add_parser(
        "dev",
        help="Prepare for the local development server.",
    )
    add_home_argument(dev_parser)
    dev_parser.add_argument(
        "--storage-engine",
        help="Select the new instance's admitted storage engine (default: sqlite).",
    )
    dev_parser.add_argument(
        "--destination",
        type=Path,
        help="Private non-secret destination JSON for the selected adapter.",
    )
    dev_parser.add_argument(
        "--storage-provider", help="Select an explicitly admitted storage package."
    )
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
        "--storage-setup",
        action="store_true",
        help="Explicitly reopen database setup or recovery; requires --shell-url.",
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
    requested_home = args.home if args.home is not None else default_home()
    app_home = resolve_home(requested_home)
    already_initialized = (app_home / "config").exists(follow_symlinks=False)
    if not already_initialized and requested_home.expanduser().is_symlink():
        raise CoreStorageUnavailable(EMPTY_HOME_REQUIRED)
    database = initialize_selected_core(
        app_home,
        engine=getattr(args, "storage_engine", None),
        destination=getattr(args, "destination", None),
        provider_id=getattr(args, "storage_provider", None),
        require_empty_home=not already_initialized and app_home.exists(),
    )

    state = "already initialized" if already_initialized else "initialized"
    print(f"Branespace home {state} at {app_home}")
    print("Expected directories:")
    for relative_dir in BRANESPACE_HOME_DIRS:
        print(f"  - {relative_dir}")
    label = storage_location_label(database.engine)
    print(f"{label} initialized at {database.location}")
    print(f"Applied migrations: {database.applied_count}")
    return 0


def run_storage_maintain(args: argparse.Namespace) -> int:
    from branespace.app.runtime.storage.maintenance import maintain_selected_core

    result = maintain_selected_core(resolve_home(args.home))
    print(f"Core storage maintenance settled at {result.location}")
    print(f"Forward migrations applied this run: {result.applied_count}")
    return 0


def storage_location_label(engine: str) -> str:
    return {"sqlite": "SQLite database", "postgresql": "PostgreSQL namespace"}.get(
        engine, f"{engine} Core storage"
    )


def run_storage_provider(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from branespace.app.runtime.storage.package_manifest import storage_api_digest
    from branespace.app.runtime.storage.packages import (
        admit_storage_package,
        inspect_storage_package,
        list_storage_packages,
    )
    from branespace.kernel.ports.infrastructure.core_storage import CORE_STORAGE_CONTRACT

    if args.storage_action == "host":
        result = {"contract_id": CORE_STORAGE_CONTRACT, "api_digest": storage_api_digest()}
    elif args.storage_action == "list":
        result = [asdict(pin) for pin in list_storage_packages(resolve_home(args.home))]
    elif args.storage_action == "inspect":
        manifest, digest = inspect_storage_package(args.package)
        result = {
            **asdict(manifest.pin(digest)),
            "api_digest": manifest.api_digest,
            "dependencies": dict(manifest.dependencies),
        }
    elif args.storage_action == "admit":
        result = asdict(admit_storage_package(resolve_home(args.home), args.package, args.artifact))
    else:
        raise ValueError("Unknown storage provider command")
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


def run_dev(args: argparse.Namespace) -> int:
    app_home = resolve_home(args.home)
    database = initialize_selected_core(
        app_home,
        engine=getattr(args, "storage_engine", None),
        destination=getattr(args, "destination", None),
        provider_id=getattr(args, "storage_provider", None),
    )
    status = local_kernel_status(
        app_home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )
    status_label = "healthy" if status.healthy else "unhealthy"

    print(f"Branespace development home ready at {app_home}")
    label = storage_location_label(database.engine)
    print(f"{label}: {database.location}")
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

    with ExitStack() as resources:
        selected = None
        try:
            selected = resources.enter_context(select_core_storage(app_home))
            print(f"Core storage: {selected.engine} (ready)")
        except CoreStorageUnavailable:
            print("Core storage: unavailable (initialization or recovery required)")
        status = local_kernel_status(
            app_home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            storage_provider=None if selected is None else selected.conversation_storage(),
        )
        status_label = "healthy" if status.healthy else "unhealthy"
        print(f"Kernel status: {status_label}")
        for check in status.checks:
            print(f"  - {check.name}: {check.state.value} ({check.detail})")
        return 0


def run_serve(args: argparse.Namespace, *, server_runner: ServerRunner) -> int:
    app_home = resolve_home(args.home)
    plugin_source_roots = plugin_source_roots_from_args(args)
    explicit_setup = getattr(args, "storage_setup", False)
    if explicit_setup and args.shell_url is None:
        print("Storage setup requires --shell-url.", file=sys.stderr)
        return 1
    setup = args.shell_url is not None and is_storage_setup_launch(
        app_home, explicit=explicit_setup
    )
    options = dict(
        server_runner=server_runner,
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        setup=setup,
    )
    with nullcontext() if setup else personal_storage_runtime(app_home):
        if not setup:
            validate_existing_database_before_serve(app_home)
        print(f"Starting Branespace HTTP server at http://{args.host}:{args.port}")
        print(f"Branespace home: {app_home}")
        if not setup:
            warn_pending_plugin_release_replacements(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                managed_shell=args.shell_url is not None,
            )
        if args.shell_url is None:
            return _run_serve(args, **options)
    # The native supervisor owns the long-lived gate and its maintenance
    # transition. These CLI checks are preflight, not startup authority; the
    # supervisor and child independently acquire custody and validate storage.
    return _run_serve(args, **options)


def _run_serve(args, *, server_runner, app_home, plugin_source_roots, setup):
    try:
        setup_options = {"storage_setup": True} if setup else {}
        return server_runner(
            app_home=app_home,
            host=args.host,
            port=args.port,
            plugin_source_roots=plugin_source_roots,
            shell_launch_url=args.shell_url,
            **setup_options,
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


def owns_native_runtime_admission(args: argparse.Namespace) -> bool:
    """Native owners compose admission; lifecycle controls do not open storage."""
    return (args.command == "serve" and getattr(args, "shell_url", None) is not None) or (
        args.command == "shell"
        and getattr(args, "shell_command", None) in {"launch", "service", "desktop"}
    )


def validate_existing_database_before_serve(app_home: Path) -> None:
    """Refuse stale or unrecognized homes without mutating them from `serve`."""

    select_core_storage(app_home).close()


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
    "plugin_release_replacement_command",
    "register_node_parsers",
    "run_dev",
    "run_doctor",
    "run_init",
    "run_serve",
    "validate_existing_database_before_serve",
    "warn_pending_plugin_release_replacements",
]
