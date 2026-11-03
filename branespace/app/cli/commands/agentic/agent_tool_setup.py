"""CLI setup through the same source, catalog and Profile authority services as HTTP."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict
from uuid import uuid4

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.cli.storage.lifetime import runtime_storage_arguments
from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def register_setup_parsers(groups, *, add_home_argument, add_plugin_source_roots_argument):
    for group, actions in (
        ("remote-clients", ("list", "select", "clear")),
        ("catalog-grant-requirement", ("show", "authorize", "revoke")),
        ("grant-requirements", ("list", "authorize-all", "revoke")),
    ):
        parent = groups.add_parser(group, help=f"Inspect and manage {group}.")
        commands = parent.add_subparsers(dest="setup_action", required=True)
        for action in actions:
            parser = commands.add_parser(action)
            _common(parser, group, action, add_home_argument, add_plugin_source_roots_argument)
            if group == "grant-requirements":
                parser.add_argument("--preset", required=True)
                parser.add_argument("--expected-preset-revision", required=True)
                parser.add_argument("--computer-allowance", type=int, required=True)
                parser.add_argument("--delegation-lifetime-seconds", type=int, required=True)
                parser.add_argument("--predicate-count", type=int, default=1)
            else:
                parser.add_argument("--source", required=True)
                parser.add_argument("--connection", required=True)
    for action in ("list", "refresh"):
        parser = groups.add_parser(
            action,
            help="Inspect saved catalog status."
            if action == "list"
            else "Read the granted MCP catalog once.",
        )
        _common(parser, "catalog", action, add_home_argument, add_plugin_source_roots_argument)
        parser.add_argument("--source", required=True)
        parser.add_argument("--connection", required=True)


def _common(parser, group, action, add_home, add_roots):
    add_home(parser)
    add_roots(parser)
    parser.add_argument("--idempotency-key")
    parser.set_defaults(func=run_setup, setup_group=group, setup_action=action)


def _json(value):
    def transport(item):
        if isinstance(item, Mapping):
            return {key: transport(nested) for key, nested in item.items()}
        if isinstance(item, Sequence) and not isinstance(item, str | bytes | bytearray):
            return [transport(nested) for nested in item]
        return to_json_compatible(item)

    return json.dumps(
        transport(value), ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2
    )


def _confirm(title, value, phrase):
    display = (
        title
        + "\n\n"
        + _json(value)
        + "\n\nType "
        + phrase
        + " to confirm, or any other line to cancel:\n"
    )
    with open_local_computer_execution_controlling_terminal() as terminal:
        accepted = terminal.present_and_confirm_prepared(
            display_bytes=display.encode("ascii"), expected_phrase=phrase.encode("ascii")
        )
    if accepted is not True:
        raise ValueError("agent_tool_setup_declined")


def _key(args):
    value = args.idempotency_key or str(uuid4())
    print(_json({"idempotency_key": value}), file=sys.stderr)
    return value


def run_setup(args, *, selected_storage=None):
    mounted, code = None, 1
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
        with ExitStack() as resources:
            authority = RemoteCatalogAuthority.for_controlling_terminal(
                storage_provider=runtime_storage_provider(home, mounted.loading_result),
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
            )
            resources.callback(authority.close)
            catalog = RemoteCatalogDiscovery(authority=authority)
            resources.callback(catalog.close)
            if args.setup_group == "grant-requirements":
                output = _profile_grants(args, resources, home, roots, mounted, catalog)
            elif args.setup_group == "remote-clients":
                output = _clients(args, authority)
            else:
                output = _catalog(args, authority, catalog)
            print(_json(output))
            code = 0
    except Exception, KeyboardInterrupt:
        print(
            "Tool setup could not complete. Inspect the saved source, selection, "
            "grants or catalog status before retrying.",
            file=sys.stderr,
        )
    finally:
        if mounted is not None:
            try:
                asyncio.run(mounted.stop())
            except Exception, KeyboardInterrupt:
                print("Tool setup runtime shutdown failed.", file=sys.stderr)
                code = 1
    return code


def _clients(args, authority):
    selectors = dict(source_id=args.source, connection_id=args.connection)
    saved = authority.read_client_selection(**selectors)
    previous = None if saved is None else saved.payload
    if args.setup_action == "list":
        return {"options": asdict(authority.client_options(**selectors)), "selection": previous}
    key = _key(args)
    values = dict(
        **selectors,
        expected_revision=0 if saved is None else previous["revision"],
        idempotency_key=key,
        command_origin="local.cli",
    )
    if args.setup_action == "clear":
        _confirm("Clear this exact MCP client selection.", previous, "CLEAR " + args.source)
        result = authority.clear_client_selection(**values)
    else:
        snapshot = authority.client_options(**selectors)
        if not snapshot.options:
            raise ValueError("remote_client_options_unavailable")
        phrases = tuple(("SELECT " + item.option_id).encode("ascii") for item in snapshot.options)
        display = (
            "Choose an MCP client for this exact source. Saving a choice grants no access.\n\n"
            + _json(asdict(snapshot))
            + "\n\n"
            + "\n".join(p.decode("ascii") for p in phrases)
            + "\nCANCEL\n"
        )
        with open_local_computer_execution_controlling_terminal() as terminal:
            selected = terminal.present_and_select_exact(
                display_bytes=display.encode("ascii"), accepted_phrases=phrases + (b"CANCEL",)
            )
        if selected == len(phrases):
            raise ValueError("remote_client_selection_declined")
        result = authority.save_client_selection(
            **values,
            remote_client_options_snapshot_id=snapshot.remote_client_options_snapshot_id,
            option_id=snapshot.options[selected].option_id,
        )
    return {"selection": result.selection.payload, "duplicate": result.duplicate}


def _catalog(args, authority, catalog):
    selectors = dict(source_id=args.source, connection_id=args.connection)
    if args.setup_group == "catalog" and args.setup_action == "list":
        result = catalog.inspect_latest(**selectors)
        return {
            "source_id": args.source,
            "connection_id": args.connection,
            "catalog": None if result is None else _catalog_result(result),
        }
    review = authority.inspect_saved(**selectors)
    if args.setup_action == "show":
        return asdict(review)
    values = dict(
        **selectors,
        authority_requirement_id=review.authority_requirement_id,
        expected_selection_revision=review.selection_revision,
        expected_grant_revision=review.grant_revision,
        idempotency_key=_key(args),
        command_origin="local.cli",
    )
    if args.setup_action == "refresh":
        return _catalog_result(catalog.discover_command(**values))
    if args.setup_action == "revoke" or review.recipient_review is None:
        _confirm(
            "Review this exact catalog permission.",
            asdict(review),
            args.setup_action.upper() + " " + review.authority_requirement_id,
        )
    operation = authority.authorize if args.setup_action == "authorize" else authority.revoke
    return asdict(operation(**values))


def _catalog_result(result):
    return {
        "operation_id": result.operation_id,
        "status": result.status,
        "dispatch_status": result.dispatch_status,
        "diagnostic_code": result.diagnostic_code,
        "expires_at_epoch_ms": result.expires_at_epoch_ms,
        "duplicate": result.duplicate,
        "response": None if result.response is None else result.response.payload,
    }


def _profile_grants(args, resources, home, roots, mounted, catalog):
    roles = resources.enter_context(
        prepare_function_tool_cli_roles(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            preset_id=args.preset,
            expected_revision=args.expected_preset_revision,
            predicate_count=args.predicate_count,
            computer_allowance=args.computer_allowance,
            delegation_lifetime_seconds=args.delegation_lifetime_seconds,
            remote_catalog=catalog,
        )
    )
    authority = FunctionToolProfileAuthority(
        profile=roles.profile, computer=roles.computer, memory=roles.memory
    )
    resources.callback(authority.close)
    review = authority.inspect()
    displayed_review = {
        key: value
        for key, value in asdict(review).items()
        if key != "compaction_configuration_revision"
    }
    if args.setup_action == "list":
        return displayed_review
    key = _key(args)
    if args.setup_action == "authorize-all":
        _confirm(
            "Review Profile permissions. This starts no Run. Reviewed permissions survive "
            "ordinary restarts while their exact scope is unchanged; "
            "run-tools checks current authority.",
            displayed_review,
            "AUTHORIZE " + review.grant_requirements_snapshot_id,
        )
        result = authority.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=key,
            command_origin="local.cli",
        )
    else:
        phrases = tuple(
            ("REVOKE " + item.requirement_id).encode("ascii") for item in review.requirements
        )
        display = (
            "Choose the exact permission to revoke. Other Profiles sharing it are also affected.\n\n"
            + _json(displayed_review)
            + "\n\n"
            + "\n".join(phrase.decode("ascii") for phrase in phrases)
            + "\nCANCEL\n"
        )
        with open_local_computer_execution_controlling_terminal() as terminal:
            selected = terminal.present_and_select_exact(
                display_bytes=display.encode("ascii"),
                accepted_phrases=phrases + (b"CANCEL",),
            )
        if selected == len(phrases):
            raise ValueError("profile_grant_revocation_declined")
        requirement = review.requirements[selected]
        result = authority.revoke(
            requirement_id=requirement.requirement_id,
            expected_preset_revision=review.preset_revision,
            expected_grant_revision=requirement.grant_revision,
            idempotency_key=key,
            command_origin="local.cli",
        )
    return {
        "preset_id": result.preset_id,
        "preset_revision": result.preset_revision,
        "operation": result.operation,
        "duplicate": result.duplicate,
    }
