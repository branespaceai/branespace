"""Local setup and foreground hosting for explicitly paired message channels."""

import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import fields, is_dataclass
from uuid import uuid4

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.cli.storage.lifetime import run_storage_command
from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_channel_grants,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.app.services.governance.remote_channels.commands import _ChannelRouteTransport
from branespace.app.services.governance.remote_channels.queries import (
    _channel_provider,
    _channel_records,
)
from branespace.app.services.governance.remote_channels.setup import (
    _ChannelGrantReview,
    channel_provider_calls,
    inspect_channel_destinations,
    pair_channel,
)
from branespace.app.services.governance.remote_channels.worker import ChannelConversationHost
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.channel_transport import CHANNEL_TRANSPORT_CAPABILITIES
from branespace.kernel.domain.governance.remote_channels import (
    ChannelHostPolicy,
    ChannelRouteConfiguration,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def register_channel_parsers(subcommands, *, add_home_argument, add_plugin_source_roots_argument):
    parser = subcommands.add_parser(
        "channels", help="Pair a message channel with a saved Agent Profile."
    )
    commands = parser.add_subparsers(dest="channel_command", required=True)
    for name in (
        "list",
        "inspect",
        "pair",
        "authorize-transport",
        "enable",
        "pause",
        "revoke",
        "run",
    ):
        leaf = commands.add_parser(name)
        add_home_argument(leaf)
        add_plugin_source_roots_argument(leaf)
        leaf.set_defaults(func=run)
        if name in ("enable", "pause", "revoke", "run"):
            leaf.add_argument("route_id")
        if name in ("inspect", "pair", "authorize-transport"):
            leaf.add_argument("--plugin-id", required=True)
        if name in ("inspect", "pair"):
            leaf.add_argument(
                "--settings-file",
                required=True,
                help="Bounded provider settings JSON; never credentials.",
            )
            leaf.add_argument("--direction", choices=("incoming", "self"), default="incoming")
        if name == "pair":
            leaf.add_argument("--account-id", required=True)
            leaf.add_argument("--chat-id", required=True)
            leaf.add_argument("--profile-id", required=True)
            leaf.add_argument("--profile-revision", required=True)
            for flag in ("allow-submission", "allow-replies", "allow-approval-details"):
                leaf.add_argument("--" + flag, action="store_true")
        if name == "authorize-transport":
            leaf.add_argument(
                "--capability",
                action="append",
                choices=sorted(CHANNEL_TRANSPORT_CAPABILITIES),
                required=True,
            )
        if name == "run":
            leaf.add_argument(
                "--exact-executable",
                action="append",
                required=True,
                help="Locally selected executable; every execution still needs phone approval.",
            )
            leaf.add_argument("--computer-allowance", type=int, default=16)
            leaf.add_argument("--lifetime-seconds", type=int, default=900)


def _display_value(value):
    # Durable records contain frozen mappings; dataclasses.asdict deep-copies
    # those and cannot serialize them. Keep this conversion at the CLI boundary.
    if type(value) in (ChannelHostPolicy, ChannelRouteConfiguration):
        return value.payload()
    if is_dataclass(value):
        return {field.name: _display_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {key: _display_value(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_display_value(item) for item in value]
    return to_json_compatible(value)


def _confirm(text, value, phrase):
    display = (
        text
        + "\n"
        + json.dumps(_display_value(value), ensure_ascii=True, indent=2)
        + "\nType exactly: "
        + phrase
        + "\n"
    ).encode("ascii")
    with open_local_computer_execution_controlling_terminal() as terminal:
        if (
            terminal.present_and_confirm_prepared(
                display_bytes=display,
                expected_phrase=phrase.encode("ascii"),
                interruption_event=None,
            )
            is not True
        ):
            raise RuntimeError("channel_local_review_declined")


def run(args, *, selected_storage=None):
    return run_storage_command(
        args,
        _run,
        selector=select_core_storage,
        selected_storage=selected_storage,
    )


def _run(args, *, selected_storage):
    try:
        home, roots = (
            resolve_home(args.home),
            plugin_source_roots_from_args(
                args, storage_provider=selected_storage.plugin_configuration_storage()
            ),
        )
        storage_provider = selected_storage.conversation_storage()
        command = args.channel_command
        if command == "list":
            with _channel_records(storage_provider) as (authority, _):
                print(
                    json.dumps(
                        [_display_value(route) for route in authority.routes()],
                        ensure_ascii=True,
                        indent=2,
                    )
                )
            return 0
        if command in ("enable", "pause", "revoke"):
            with _channel_records(storage_provider, readonly=False) as (authority, tx):
                route = authority.route(args.route_id)
                if command == "enable":
                    _confirm(
                        "Enable this exact route and its saved disclosure consent:",
                        route,
                        "ENABLE CHANNEL",
                    )
                with tx.transaction() as scope:
                    changed = authority.transition_route(
                        args.route_id,
                        expected_revision=route.revision,
                        state={"enable": "enabled", "pause": "paused", "revoke": "revoked"}[
                            command
                        ],
                        actor_id="local.node.operator",
                        scope=scope,
                    )
            print(f"Channel {changed.state}.")
            return 0
        with ExitStack() as resources:
            mounted = load_and_mount_plugin_runtime(
                home=home,
                plugin_source_roots=roots,
                storage_provider=storage_provider,
                memory_native_vector_layouts=selected_storage.memory_native_vector_layouts(),
            )
            resources.callback(lambda: asyncio.run(mounted.stop()))
            asyncio.run(mounted.start())
            if command == "run":
                with _channel_records(storage_provider) as (authority, _):
                    route = authority.route(args.route_id)
                plugin_id = route.configuration.plugin_id
            else:
                plugin_id = args.plugin_id
            calls = channel_provider_calls(
                home=home, roots=roots, mounted=mounted, plugin_id=plugin_id
            )
            if command == "authorize-transport":
                providers = [
                    _channel_provider(calls.runtime, plugin_id, name)
                    for name in sorted(set(args.capability))
                ]
                _confirm(
                    "Authorize these transport capabilities. Inspection reads chat metadata; "
                    "reception reads fresh paired messages; sending discloses host-selected text. "
                    "Pairing and Profile permissions remain separate.",
                    {
                        "plugin_id": plugin_id,
                        "capabilities": [p.capability_name for p in providers],
                        "risk": "high",
                    },
                    "AUTHORIZE CHANNEL TRANSPORT",
                )
                for provider in providers:
                    grant_permission(
                        home=home,
                        storage_provider=storage_provider,
                        caller_plugin_id=plugin_id,
                        capability_name=provider.capability_name,
                        risk_class="high",
                        command_origin="local.cli",
                        actor_id="local.node.operator",
                    )
                print("Transport permissions authorized.")
                return 0
            if command in ("inspect", "pair"):
                with open(args.settings_file, "rb") as stream:
                    encoded = stream.read(8193)
                if len(encoded) > 8192:
                    raise ValueError
                settings = json.loads(encoded)
                destinations = inspect_channel_destinations(
                    calls, settings=settings, direction=args.direction
                )
                if command == "inspect":
                    print(json.dumps(to_json_compatible(destinations), ensure_ascii=True, indent=2))
                    return 0
                selected = [
                    d
                    for d in destinations
                    if (d["account_id"], d["chat_id"]) == (args.account_id, args.chat_id)
                ]
                if len(selected) != 1:
                    raise ValueError
                disclosure = dict(
                    allow_submit=args.allow_submission,
                    allow_reply=args.allow_replies,
                    allow_review=args.allow_approval_details,
                )
                _confirm(
                    "Pair this exact chat to a fresh conversation. Full remote use needs all three consents. "
                    "Self-chat authorizes every device on the Apple Account. "
                    "Approval details and final replies leave through the messaging service.",
                    {
                        "destination": selected[0],
                        "profile_id": args.profile_id,
                        "profile_revision": args.profile_revision,
                        **disclosure,
                    },
                    "PAIR CHANNEL",
                )
                catalog = _catalog(resources, calls)
                paired = pair_channel(
                    calls,
                    destination=selected[0],
                    inspection_settings=settings,
                    profile_id=args.profile_id,
                    profile_revision=args.profile_revision,
                    remote_catalog=catalog,
                    **disclosure,
                )
                print(
                    f"Paired inactive channel: {paired.configuration.route_id}\nEnable it, then run the channel host."
                )
                return 0
            predicates = tuple(
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": index,
                    "approval_requirement": "per_operation",
                    "predicate_kind": "exact_executable",
                    "executable": executable,
                }
                for index, executable in enumerate(args.exact_executable, start=1)
            )
            catalog = _catalog(resources, calls)
            review = _ChannelGrantReview(calls, args.route_id)
            with prepare_function_tool_channel_grants(
                review=review,
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                preset_id=route.configuration.profile_id,
                expected_revision=route.configuration.profile_revision,
                predicate_count=len(predicates),
                computer_allowance=args.computer_allowance,
                delegation_lifetime_seconds=args.lifetime_seconds,
                remote_catalog=catalog,
            ) as roles:
                authority = FunctionToolProfileAuthority.from_prepared_roles(roles)
                try:
                    snapshot = authority.inspect()
                    if any(item.grant_status != "active" for item in snapshot.requirements):
                        _confirm(
                            "Review persistent permissions for this paired Profile:",
                            snapshot,
                            "AUTHORIZE CHANNEL PROFILE",
                        )
                        review.require_current()
                        authority.authorize_all(
                            grant_requirements_snapshot_id=snapshot.grant_requirements_snapshot_id,
                            expected_preset_revision=snapshot.preset_revision,
                            idempotency_key=str(uuid4()),
                            command_origin="local.cli",
                        )
                finally:
                    authority.close()
            host = ChannelConversationHost(
                _ChannelRouteTransport(calls, args.route_id),
                computer_predicates=predicates,
                computer_allowance=args.computer_allowance,
                lifetime_seconds=args.lifetime_seconds,
            )
            print(
                "Channel listening. Keep this Mac awake and this process running. Ctrl-C stops listening."
            )
            print(
                "Phone commands: /status, /cancel, /new, /approve CODE, /deny CODE. "
                "Self-chat requires !brane before every message."
            )
            host.run()
            return 0
    except KeyboardInterrupt:
        return 0
    except Exception:
        print(
            "Channel unavailable. Check its state, exact plugin/helper identity, Profile and permissions. "
            "Inspect the local conversation before retrying an uncertain action.",
            file=sys.stderr,
        )
        return 1


def _catalog(resources, calls):
    authority = RemoteCatalogAuthority(
        storage_provider=runtime_storage_provider(calls.home, calls.runtime),
        home=calls.home,
        plugin_source_roots=calls.roots,
        mounted_runtime=calls.mounted,
    )
    resources.callback(authority.close)
    catalog = RemoteCatalogDiscovery(authority=authority, vault=default_secret_vault_registry())
    resources.callback(catalog.close)
    return catalog
