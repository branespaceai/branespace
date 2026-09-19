"""Trusted terminal Connect and local operation status/recovery commands."""

import asyncio
import json
import sys

from branespace.app.cli.commands.common.administration import plugin_source_roots_from_args
from branespace.app.server.application.main import DEFAULT_SERVER_PORT
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.authorizations.ceremony.discovery import (
    OAuthDiscoveryDeclined,
    OAuthDiscoveryOutcomeUnknown,
)
from branespace.app.services.governance.authorizations.lifecycle.commands import (
    connect_from_controlling_terminal,
    inspect_oauth_operation,
    operation_status,
)
from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    disconnect_oauth_authorization,
)
from branespace.app.services.governance.authorizations.lifecycle.reconciliation import (
    reconcile_oauth_operation,
    reconcile_stopped_tool_credential_use,
)
from branespace.bootstrap.home.paths import resolve_home


def register_oauth_authorization_parsers(
    subcommands, *, add_home_argument, add_plugin_source_roots_argument
):
    parser = subcommands.add_parser(
        "oauth", help="Connect an OAuth source and inspect its operation."
    )
    actions = parser.add_subparsers(dest="oauth_action", required=True)
    connect = actions.add_parser(
        "connect", help="Review two approvals on the controlling terminal and open sign-in."
    )
    reauthorize = actions.add_parser(
        "reauthorize",
        help="Review a new ceremony that explicitly replaces the current authorization.",
    )
    for action in (connect, reauthorize):
        action.add_argument("--source", required=True)
        action.add_argument("--expected-source-revision", type=int)
        action.add_argument("--connection", help="Exact connection for a plugin-declared source.")
        action.add_argument(
            "--consumer-class",
            choices=("remote_mcp", "typed_capability"),
            default="remote_mcp",
            help="Use a source id for MCP or a provider id for a typed capability.",
        )
        action.add_argument(
            "--allow-refresh",
            action="store_true",
            help="Include background refresh in the second review.",
        )
    show = actions.add_parser(
        "show", help="Inspect saved operation status without contacting the provider."
    )
    show.add_argument("operation_id")
    show.set_defaults(func=run_show)
    reconcile = actions.add_parser(
        "reconcile",
        help="Finish an interrupted, already validated local publication; never resend a token request.",
    )
    reconcile.add_argument("operation_id")
    recover_tool = actions.add_parser(
        "recover-tool-use",
        help="Witness Core stopping, then close one uncertain tool's local credential use only.",
    )
    recover_tool.add_argument("invocation_id")
    recover_tool.add_argument("--owner-pid", type=int, required=True)
    recover_tool.add_argument("--core-port", type=int, default=DEFAULT_SERVER_PORT)
    recover_tool.add_argument("--wait-seconds", type=int, default=180)
    recover_tool.add_argument(
        "--stopped-node-maintenance",
        action="store_true",
        required=True,
        help="Confirm all processes for this home will be stopped and stay stopped until this command finishes.",
    )
    add_home_argument(recover_tool)
    recover_tool.set_defaults(func=run_recover_tool_use)
    disconnect = actions.add_parser(
        "disconnect", help="Stop new OAuth use and remove all local credential bundles."
    )
    disconnect.add_argument("--connection", required=True)
    disconnect.set_defaults(func=run_disconnect)
    for action in (connect, reauthorize, show, reconcile, disconnect):
        add_home_argument(action)
    for action in (connect, reauthorize, reconcile):
        add_plugin_source_roots_argument(action)
        action.add_argument(
            "--core-port",
            type=int,
            default=DEFAULT_SERVER_PORT,
            help="Port of the running local Core listener; must match the client registration.",
        )
        action.set_defaults(func=run_with_runtime)


def _render(value):
    print(json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False))


def run_show(args):
    try:
        result = inspect_oauth_operation(home=args.home, operation_id=args.operation_id)
        if result is not None:
            _render(result)
            return 0
        print("OAuth operation not found.", file=sys.stderr)
    except Exception, KeyboardInterrupt:
        print("OAuth operation inspection unavailable.", file=sys.stderr)
    return 1


def run_disconnect(args):
    try:
        snapshot = disconnect_oauth_authorization(home=args.home, connection_id=args.connection)
        if snapshot is None:
            _render({"connection_id": args.connection, "lifecycle_state": "absent"})
            return 0
        intent = snapshot.disconnects[-1]
        _render(
            {
                "connection_id": args.connection,
                "authorization_id": snapshot.authorization_id,
                "operation_id": intent.request["operation_id"],
                "lifecycle_state": snapshot.lifecycle.state,
                "operation_stage": "settled"
                if intent.proof is not None
                else ("disconnecting" if intent.retirement is not None else "awaiting_writer"),
                "outcome": "succeeded" if intent.proof is not None else None,
                "diagnostic_code": "credentials_removed"
                if intent.proof is not None
                else "local_cleanup_pending",
            }
        )
        return 0 if intent.proof is not None else 3
    except Exception, KeyboardInterrupt:
        print("OAuth local disconnect unavailable.", file=sys.stderr)
        return 1


def run_with_runtime(args):
    mounted, exit_code = None, 1
    try:
        home, roots = resolve_home(args.home), plugin_source_roots_from_args(args)
        mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=roots)
        asyncio.run(mounted.start())
        context = dict(
            home=home, plugin_source_roots=roots, mounted_runtime=mounted, core_port=args.core_port
        )
        if args.oauth_action in ("connect", "reauthorize"):
            operation_id = connect_from_controlling_terminal(
                **context,
                source_id=args.source,
                expected_source_revision=args.expected_source_revision,
                connection_id=args.connection,
                consumer_class=args.consumer_class,
                allow_refresh=args.allow_refresh,
                replace_existing=args.oauth_action == "reauthorize",
            )
            _render(
                {
                    "operation_id": operation_id,
                    "next_step": "Complete sign-in in the browser, then inspect this operation.",
                }
            )
        else:
            result = reconcile_oauth_operation(**context, operation_id=args.operation_id)
            _render(operation_status(result, args.operation_id))
        exit_code = 0
    except OAuthDiscoveryDeclined:
        print("OAuth connection cancelled.", file=sys.stderr)
    except OAuthDiscoveryOutcomeUnknown as exc:
        _render({"operation_id": exc.operation_id, "outcome": "outcome_unknown"})
    except Exception, KeyboardInterrupt:
        print(
            "OAuth operation unavailable; inspect any saved operation before trying again.",
            file=sys.stderr,
        )
    finally:
        if mounted is not None:
            try:
                asyncio.run(mounted.stop())
            except Exception, KeyboardInterrupt:
                print("OAuth runtime shutdown failed.", file=sys.stderr)
                exit_code = 1
    return exit_code


def run_recover_tool_use(args):
    try:

        def captured():
            print(
                f"Owner PID {args.owner_pid} verified. Stop every Core process for this home now; "
                "keep the home stopped until this command finishes. The uncertain call will not be replayed.",
                file=sys.stderr,
                flush=True,
            )

        result = reconcile_stopped_tool_credential_use(
            home=args.home,
            invocation_id=args.invocation_id,
            owner_pid=args.owner_pid,
            core_port=args.core_port,
            wait_seconds=args.wait_seconds,
            node_will_remain_stopped=args.stopped_node_maintenance,
            owner_captured=captured,
        )
        _render(result)
        return 0
    except Exception, KeyboardInterrupt:
        print(
            "Tool credential-use recovery was not confirmed. Inspect saved state before continuing.",
            file=sys.stderr,
        )
        return 1
