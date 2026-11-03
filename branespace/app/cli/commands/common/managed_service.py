"""Explicit captain entrypoints for a configured, closed managed Core service."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def register_managed_service_parsers(
    subcommands, *, add_home_argument, add_plugin_source_roots_argument
):
    from branespace.app.cli.commands.common.identity import (
        register_managed_service_identity_parsers,
    )
    from branespace.app.cli.commands.common.managed_service_nodes import (
        register_managed_service_node_parsers,
    )
    from branespace.app.cli.commands.common.managed_storage import register_managed_storage_parsers
    from branespace.app.cli.commands.managed_service.restore import register_restore_parsers
    from branespace.app.cli.commands.managed_service.setup import register_setup_parsers

    parser = subcommands.add_parser(
        "managed-service", help="Administer an explicitly configured managed Core service."
    )
    actions = parser.add_subparsers(dest="managed_service_action", required=True)
    for action in ("serve", "inspect", "drain", "resume", "cleanup"):
        command = actions.add_parser(action)
        add_home_argument(command)
        command.add_argument(
            "--configuration",
            required=True,
            type=Path,
            help="Private non-secret service policy JSON file.",
        )
        if action == "serve":
            add_plugin_source_roots_argument(command)
        command.set_defaults(func=run_managed_service_command)
    register_setup_parsers(
        actions,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )
    register_managed_storage_parsers(actions, add_home_argument=add_home_argument)
    register_restore_parsers(actions, add_home_argument=add_home_argument)
    register_managed_service_node_parsers(actions, add_home_argument=add_home_argument)
    register_managed_service_identity_parsers(actions, add_home_argument=add_home_argument)


def run_managed_service_command(args) -> int:
    from branespace.app.runtime.managed_service.composition import (
        reconcile_managed_service,
        run_managed_service,
    )
    from branespace.app.runtime.managed_service.configuration import load_service_configuration
    from branespace.app.runtime.storage.managed_maintenance import (
        inspect_managed_core_namespace,
        resume_managed_core,
    )
    from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
    from branespace.bootstrap.home.paths import resolve_home
    from branespace.bootstrap.storage.runtime import personal_storage_runtime
    from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

    try:
        home = resolve_home(args.home)
        configuration_file = args.configuration.absolute()
        if args.managed_service_action == "serve":
            return run_managed_service(
                home=home,
                configuration_file=configuration_file,
                plugin_source_roots=getattr(args, "plugin_source_roots", None) or (),
            )
        if args.managed_service_action == "cleanup":
            result = reconcile_managed_service(home=home, configuration_file=configuration_file)
            print(
                json.dumps(
                    {"completed": result.completed, "pending": result.pending}, sort_keys=True
                )
            )
            return 0
        load_service_configuration(configuration_file)
        if args.managed_service_action == "resume":
            stamp = resume_managed_core(home, vault=default_secret_vault_registry())
            print(
                json.dumps(
                    {
                        "store_id": stamp.store_id,
                        "history_id": stamp.history_id,
                        "generation": stamp.generation,
                        "phase": "ready",
                    },
                    sort_keys=True,
                )
            )
            return 0
        inspected = False
        cleanup_failed = False
        try:
            with (
                personal_storage_runtime(home),
                inspect_managed_core_namespace(
                    home, vault=default_secret_vault_registry()
                ) as namespace,
            ):
                if args.managed_service_action == "drain":
                    namespace.drain()
                stamp, phase = namespace.inspect()
                inspected = True
        except Exception:
            if not inspected:
                raise
            cleanup_failed = True
        print(
            json.dumps(
                {
                    "store_id": stamp.store_id,
                    "history_id": stamp.history_id,
                    "generation": stamp.generation,
                    "phase": phase,
                },
                sort_keys=True,
            )
        )
        if cleanup_failed:
            print(
                "Selected storage cleanup could not be confirmed. "
                "The namespace state is as reported above; inspect it before retrying.",
                file=sys.stderr,
            )
            return 1
        return 0
    except TransactionOutcomeUnknownError:
        print(
            "Managed operation outcome is unconfirmed; inspect before any retry.", file=sys.stderr
        )
    except Exception:
        print(
            "Managed service is unavailable; inspect configuration and storage admission.",
            file=sys.stderr,
        )
    return 1
