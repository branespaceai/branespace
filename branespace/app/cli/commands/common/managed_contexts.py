"""Explicit personal-node join and leave; no SQL credentials or persisted login."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from dataclasses import asdict
from typing import TYPE_CHECKING

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.managed_identity import ManagedIdentityError

if TYPE_CHECKING:
    from branespace.kernel.domain.governance.managed_identity import ManagedContextConfiguration


def register_managed_context_parsers(subcommands, *, add_home_argument):
    from branespace.app.cli.commands.common.managed_nodes import register_managed_node_parsers

    parser = subcommands.add_parser(
        "managed", help="Join or leave an explicitly trusted Core service."
    )
    actions = parser.add_subparsers(dest="managed_action", required=True)
    for action in ("join", "inspect", "leave", "rejoin"):
        command = actions.add_parser(action)
        add_home_argument(command)
        if action == "join":
            command.add_argument(
                "--configuration", required=True, help="Non-secret trust configuration JSON file."
            )
        if action in {"leave", "rejoin", "inspect"}:
            command.add_argument(
                "--context", required=action != "inspect", help="Local managed context UUID."
            )
        if action in {"leave", "rejoin"}:
            command.add_argument("--expected-revision", type=int, required=True)
        command.set_defaults(func=run_managed_context)
    register_managed_node_parsers(actions, add_home_argument=add_home_argument)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Repeated configuration member.")
        result[key] = value
    return result


def read_managed_configuration(path: str) -> ManagedContextConfiguration:
    """One bounded regular file; no token, client secret or ambient URL trust."""
    from branespace.kernel.domain.governance.managed_identity import ManagedContextConfiguration

    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Configuration must be a regular file.")
        value = stream.read(16_385)
    if len(value) > 16_384:
        raise ValueError("Configuration exceeds its bound.")
    payload = json.loads(value, object_pairs_hook=_unique_object)
    return ManagedContextConfiguration.from_payload(payload)


def run_managed_context(args: argparse.Namespace, *, storage_provider=None) -> int:
    # Lazy import keeps optional managed-auth dependencies out of ordinary
    # offline CLI startup. Import errors are bounded installation guidance.
    try:
        from branespace.app.services.governance.identity.contexts import (
            LocalManagedContextError,
            inspect_managed_contexts,
            join_managed_context,
            leave_managed_context,
            rejoin_managed_context,
        )
    except ImportError:
        print("Managed access requires the identity installation extra.", file=sys.stderr)
        return 1
    try:
        home = resolve_home(args.home)
        common = {
            "home": home,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
            "storage_provider": storage_provider,
        }
        if args.managed_action == "join":
            configuration = read_managed_configuration(args.configuration)
            result = join_managed_context(configuration=configuration, **common)
        elif args.managed_action == "inspect":
            records = inspect_managed_contexts(**common)
            if args.context is None:
                result = records
            else:
                result = next(
                    (record for record in records if record.context_id == args.context), None
                )
                if result is None:
                    raise LocalManagedContextError("Managed context was not found.")
        else:
            operation = (
                leave_managed_context if args.managed_action == "leave" else rejoin_managed_context
            )
            result = operation(
                context_id=args.context, expected_revision=args.expected_revision, **common
            )
    except OSError, ValueError, ManagedIdentityError, LocalManagedContextError:
        # A parser or provider exception may contain caller configuration. Never
        # print it; uncertain mutation remains explicitly distinct below.
        from branespace.app.services.governance.identity.contexts import (
            LocalManagedContextOutcomeUnknown,
        )

        if isinstance(sys.exception(), LocalManagedContextOutcomeUnknown):
            print("Local context outcome is unconfirmed; inspect before retrying.", file=sys.stderr)
        else:
            print(
                "Managed context operation failed; inspect the selected context and explicit trust configuration.",
                file=sys.stderr,
            )
        return 1
    payload = [asdict(record) for record in result] if isinstance(result, tuple) else asdict(result)
    print(json.dumps(payload, sort_keys=True))
    return 0
