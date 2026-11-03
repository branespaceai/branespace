"""Origin-only enrollment custody; stdout contains a public digest manifest."""

import asyncio
import json
import sys

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN


def register_managed_node_parsers(actions, *, add_home_argument):
    parser = actions.add_parser("node", help="Prepare and prove this origin's enrolled node.")
    nodes = parser.add_subparsers(dest="managed_node_action", required=True)
    for action in ("prepare", "inspect", "prove"):
        command = nodes.add_parser(action)
        add_home_argument(command)
        command.add_argument("--context", required=True, help="Local managed context UUID.")
        if action == "prepare":
            command.add_argument("--expected-context-revision", required=True, type=int)
        if action == "prove":
            command.add_argument("--expected-revision", required=True, type=int)
            command.add_argument(
                "--node-id", required=True, help="Captain-provided candidate node UUID."
            )
            command.add_argument("--node-revision", required=True, type=int)
        command.set_defaults(func=run_managed_node)


def run_managed_node(args, *, storage_provider=None):
    try:
        from branespace.app.services.governance.identity.local_nodes import (
            LocalNodeBindingOutcomeUnknown,
            inspect_local_node_binding,
            prepare_local_node_binding,
            prove_local_node_binding,
        )
    except ImportError:
        print("Managed access requires the identity installation extra.", file=sys.stderr)
        return 1
    try:
        common = {
            "home": resolve_home(args.home),
            "storage_provider": storage_provider,
            "context_id": args.context,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        }
        if args.managed_node_action == "prepare":
            result = prepare_local_node_binding(
                **common, expected_context_revision=args.expected_context_revision
            )
        elif args.managed_node_action == "inspect":
            result = inspect_local_node_binding(**common)
        else:
            result = asyncio.run(
                prove_local_node_binding(
                    **common,
                    expected_revision=args.expected_revision,
                    node_id=args.node_id,
                    node_revision=args.node_revision,
                )
            )
    except LocalNodeBindingOutcomeUnknown:
        print(
            "Node custody is unconfirmed; inspect this context before proceeding.", file=sys.stderr
        )
        return 1
    except OSError, ValueError, RuntimeError:
        print(
            "Node operation failed; inspect the context, vault and captain enrollment.",
            file=sys.stderr,
        )
        return 1
    value = (
        None
        if result is None
        else {
            "binding_id": result.binding_id,
            "context_id": result.context_id,
            "context_revision": result.context_revision,
            "revision": result.revision,
            "state": result.state,
            "vault_confirmed": result.vault_confirmed,
            "node_id": result.node_id,
            "node_revision": result.node_revision,
            "manifest": result.manifest.payload() if result.vault_confirmed else None,
        }
    )
    if args.managed_node_action == "prepare":
        value = result.manifest.payload()
    print(json.dumps(value, sort_keys=True))
    return 0
