"""Captain's explicit node administration on the configured selected service."""

import json
import os
import stat
import sys
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def register_managed_service_node_parsers(actions, *, add_home_argument):
    parser = actions.add_parser("node", help="Enroll, inspect or revoke an origin node.")
    nodes = parser.add_subparsers(dest="managed_service_node_action", required=True)
    for action in ("enroll", "inspect", "revoke"):
        command = nodes.add_parser(action)
        add_home_argument(command)
        command.add_argument("--configuration", required=True, help="Service configuration file.")
        if action == "enroll":
            command.add_argument("--manifest", required=True, help="Public node digest manifest.")
        elif action == "inspect":
            selector = command.add_mutually_exclusive_group(required=True)
            selector.add_argument("--node-id")
            selector.add_argument(
                "--credential-id", help="Public manifest ID for uncertain enrollment."
            )
        else:
            command.add_argument("--node-id", required=True)
        if action == "revoke":
            command.add_argument("--expected-revision", required=True, type=int)
        command.set_defaults(func=run_managed_service_node)


def _read_manifest(path):
    from branespace.app.services.governance.identity.enrolled_nodes import (
        parse_node_enrollment_manifest,
    )

    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("A regular manifest file is required.")
        source = stream.read(16_385)
    return parse_node_enrollment_manifest(source)


def run_managed_service_node(args):
    try:
        from branespace.app.runtime.managed_service.composition import open_managed_operator
        from branespace.app.services.governance.identity.enrolled_nodes import (
            enroll_manifest_in_transaction,
            revoke_node_in_transaction,
        )
        from branespace.app.services.governance.managed_access.node_credentials import (
            admit_local_node_operator,
        )

        action = args.managed_service_node_action
        manifest = _read_manifest(args.manifest) if action == "enroll" else None
        with (
            open_managed_operator(
                home=resolve_home(args.home), configuration_file=Path(args.configuration).absolute()
            ) as selected,
            selected.storage.session() as session,
            selected.namespace.admission(session),
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)
            selected.namespace.validate_transaction(session, scope)
            if action == "enroll":
                result = enroll_manifest_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    namespace=selected.namespace,
                    operator=admit_local_node_operator(
                        actor_id="local.node.operator",
                        action="enroll",
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    ),
                    manifest=manifest,
                    service_origin=selected.public_origin,
                )
            else:
                if action == "inspect" and args.credential_id is not None:
                    result = session.enrolled_nodes.find_node_by_credential(
                        args.credential_id, scope=scope
                    )
                else:
                    result = session.enrolled_nodes.get_node(args.node_id, scope=scope)
                if result is None:
                    raise ValueError("The enrolled node was not found.")
                if action == "revoke":
                    result = revoke_node_in_transaction(
                        session=session,
                        transaction_scope=scope,
                        namespace=selected.namespace,
                        operator=admit_local_node_operator(
                            actor_id="local.node.operator",
                            action="revoke",
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        ),
                        authority_scope=result.authority_scope,
                        node_id=result.node_id,
                        expected_revision=args.expected_revision,
                    )
                elif action != "inspect":
                    raise ValueError("Unknown node operation.")
        # Release public facts only after the caller-owned commit has returned.
        print(
            json.dumps(
                {
                    "node_id": result.node_id,
                    "revision": result.revision,
                    "state": result.state,
                    "authority_scope": result.authority_scope.payload(),
                    "credential_id": result.credential_id,
                },
                sort_keys=True,
            )
        )
        return 0
    except TransactionOutcomeUnknownError:
        print("Node operation outcome is unconfirmed; inspect before retrying.", file=sys.stderr)
    except Exception:
        # Driver, configuration and vault messages are not a safe diagnostic surface.
        print(
            "Node operation failed; inspect the selected service and public manifest.",
            file=sys.stderr,
        )
    return 1
