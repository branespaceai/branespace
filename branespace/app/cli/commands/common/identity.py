"""Explicit local operator enrollment; these commands perform no issuer login."""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedIdentityError,
    ManagedMembership,
)


def register_identity_parsers(
    subcommands: argparse._SubParsersAction,
    *,
    add_home_argument: Callable[[argparse.ArgumentParser], None],
) -> None:
    parser = subcommands.add_parser("identity", help="Explicitly manage deployment membership.")
    actions = parser.add_subparsers(dest="identity_action", required=True)
    for action in ("provision", "activate", "revoke", "inspect"):
        command = actions.add_parser(action)
        add_home_argument(command)
        command.add_argument("--context", required=True)
        command.add_argument("--issuer", required=True)
        command.add_argument("--subject", required=True)
        if action in {"activate", "revoke"}:
            command.add_argument("--expected-revision", type=int, required=True)
        command.set_defaults(func=run_identity)


def run_identity(
    args: argparse.Namespace,
    *,
    command: Callable[..., ManagedMembership],
    inspector: Callable[..., ManagedMembership | None],
) -> int:
    try:
        key = ExternalIdentityKey(args.context, args.issuer, args.subject)
        if args.identity_action == "inspect":
            membership = inspector(
                key=key,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            if membership is None:
                raise ManagedIdentityError("Managed identity is not provisioned.")
        else:
            membership = command(
                key=key,
                action=args.identity_action,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                expected_revision=getattr(args, "expected_revision", None),
            )
    except ManagedIdentityError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "principal_id": membership.principal_scope.principal_id,
                "private_space_id": membership.principal_scope.private_space_id,
                "state": membership.state,
                "revision": membership.revision,
            },
            sort_keys=True,
        )
    )
    return 0


def register_managed_service_identity_parsers(actions, *, add_home_argument):
    parser = actions.add_parser("identity", help="Explicitly manage service membership.")
    membership = parser.add_subparsers(dest="managed_identity_action", required=True)
    for action in ("provision", "inspect", "activate", "revoke"):
        command = membership.add_parser(action)
        add_home_argument(command)
        command.add_argument("--configuration", required=True, type=Path)
        command.add_argument(
            "--subject", required=True, help="Exact subject from the trusted issuer."
        )
        if action in ("activate", "revoke"):
            command.add_argument("--expected-revision", required=True, type=int)
        command.set_defaults(func=run_managed_service_identity)


def run_managed_service_identity(args) -> int:
    from branespace.app.runtime.managed_service.composition import open_managed_operator
    from branespace.app.services.governance.identity.managed import (
        run_managed_identity_in_transaction,
    )
    from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

    try:
        with (
            open_managed_operator(
                home=resolve_home(args.home), configuration_file=args.configuration.absolute()
            ) as selected,
            selected.storage.session() as session,
            selected.namespace.admission(session),
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)
            selected.namespace.validate_transaction(session, scope)
            policy = selected.identity_policy
            key = ExternalIdentityKey(policy.context_id, policy.issuer, args.subject)
            if args.managed_identity_action == "inspect":
                result = session.managed_identities.get_binding(key)
                if result is None:
                    raise ManagedIdentityError("Membership is unavailable.")
            else:
                result = run_managed_identity_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    key=key,
                    action=args.managed_identity_action,
                    actor_id="local.node.operator",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    expected_revision=getattr(args, "expected_revision", None),
                )
        print(
            json.dumps(
                {
                    "principal_id": result.principal_scope.principal_id,
                    "private_space_id": result.principal_scope.private_space_id,
                    "state": result.state,
                    "revision": result.revision,
                },
                sort_keys=True,
            )
        )
        return 0
    except TransactionOutcomeUnknownError:
        print("Membership outcome is unconfirmed; inspect before any retry.", file=sys.stderr)
    except Exception:
        print(
            "Managed membership is unavailable; inspect the selected issuer and service.",
            file=sys.stderr,
        )
    return 1
