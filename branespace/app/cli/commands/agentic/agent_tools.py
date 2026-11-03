"""Local source intent and inspection through the shared application services."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict
from uuid import uuid4

from branespace.app.cli.commands.agentic.agent_tool_consents import register_consent_parsers
from branespace.app.cli.commands.agentic.agent_tool_setup import register_setup_parsers
from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.cli.storage.lifetime import runtime_storage_arguments
from branespace.app.services.agents.tools.authority.consent_management import (
    RememberedToolConsentService,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
    RemoteSourceInventory,
    custom_remote_source_metadata,
)
from branespace.bootstrap.home.paths import resolve_home


def register_agent_tool_parsers(
    subcommands, *, add_home_argument, add_plugin_source_roots_argument
):
    tools = subcommands.add_parser("agent-tools", help="Manage Agent tool sources.")
    groups = tools.add_subparsers(dest="agent_tool_group", required=True)
    register_consent_parsers(
        groups, add_home_argument=add_home_argument, service_factory=_consent_service
    )
    register_setup_parsers(
        groups,
        add_home_argument=add_home_argument,
        add_plugin_source_roots_argument=add_plugin_source_roots_argument,
    )
    sources = groups.add_parser(
        "remote-sources", help="Inspect and manage local MCP source intent."
    )
    actions = sources.add_subparsers(dest="remote_source_action", required=True)
    for action in ("list", "create", "update", "disable", "delete"):
        parser = actions.add_parser(action, help=f"{action.capitalize()} remote source intent.")
        add_home_argument(parser)
        add_plugin_source_roots_argument(parser)
        parser.set_defaults(func=run_remote_sources)
        if action == "list":
            parser.add_argument("--limit", type=int, default=50)
            parser.add_argument("--after-source-id")
            continue
        parser.add_argument(
            "--idempotency-key", help="Reuse this exact key to inspect a repeated command."
        )
        if action != "create":
            parser.add_argument("source_id")
            parser.add_argument("--expected-source-revision", required=True, type=int)
        if action in ("create", "update"):
            parser.add_argument("--connection", required=True)
            parser.add_argument("--display-name", required=True)
            parser.add_argument("--endpoint-setting-field", default="endpoint")
            parser.add_argument(
                "--authentication", required=True, choices=("none", "static_bearer", "oauth_bearer")
            )


def _consent_service(home, *, storage_provider):
    return RememberedToolConsentService(storage_provider=storage_provider)


def run_remote_sources(args, *, selected_storage=None):
    mounted, exit_code = None, 1
    try:
        home, roots = (
            resolve_home(args.home),
            plugin_source_roots_from_args(
                args,
                storage_provider=(
                    None
                    if selected_storage is None
                    else selected_storage.plugin_configuration_storage()
                ),
            ),
        )
        mounted = load_and_mount_plugin_runtime(
            home=home,
            plugin_source_roots=roots,
            **runtime_storage_arguments(selected_storage),
        )
        asyncio.run(mounted.start())
        if args.remote_source_action == "list":
            result = RemoteSourceInventory(
                storage_provider=runtime_storage_provider(home, mounted.loading_result),
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
            ).list(limit=args.limit, after_source_id=args.after_source_id)
            payload = asdict(result)
        else:
            key = str(uuid4()) if args.idempotency_key is None else args.idempotency_key
            # Print the key as escaped JSON before the attempt, for unknown-outcome inspection.
            print(json.dumps({"idempotency_key": key}, ensure_ascii=True), file=sys.stderr)
            arguments = {"idempotency_key": key, "command_origin": "local.cli"}
            if args.remote_source_action != "create":
                arguments |= {
                    "source_brane_id": args.source_id,
                    "expected_revision": args.expected_source_revision,
                }
            if args.remote_source_action in ("create", "update"):
                arguments |= {
                    "connection_id": args.connection,
                    "public_name": args.display_name,
                    "endpoint_setting_field": args.endpoint_setting_field,
                    "authentication_class": args.authentication,
                }
            commands = CustomRemoteSourceCommands(
                storage_provider=runtime_storage_provider(home, mounted.loading_result),
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
            )
            operation = {
                "create": commands.create,
                "update": commands.update,
                "disable": commands.disable,
                "delete": commands.delete,
            }[args.remote_source_action]
            result = operation(**arguments)
            payload = {
                "source": asdict(custom_remote_source_metadata(result.source)),
                "source_content_digest": result.source.content.digest,
                "source_binding_digest": result.source.binding.digest,
                "duplicate": result.duplicate,
            }
        print(json.dumps(payload, sort_keys=True, ensure_ascii=True, allow_nan=False))
        exit_code = 0
    except Exception, KeyboardInterrupt:
        print(
            "Remote source command unavailable; inspect the exact command key before retrying.",
            file=sys.stderr,
        )
    finally:
        if mounted is not None:
            try:
                asyncio.run(mounted.stop())
            except Exception, KeyboardInterrupt:
                print("Remote source runtime shutdown failed.", file=sys.stderr)
                exit_code = 1
    return exit_code
