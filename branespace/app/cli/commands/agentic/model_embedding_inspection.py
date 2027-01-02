"""Read a recorded embedding permission without selecting a target for mutation."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from branespace.app.cli.presenters.rendering_values import print_sanitized_fields
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN


def register_inspection(
    subcommands: Any, *, add_home_argument: Callable[[argparse.ArgumentParser], None]
) -> None:
    inspect_parser = subcommands.add_parser(
        "inspect",
        help="Read one recorded text permission without contacting the model provider.",
    )
    add_home_argument(inspect_parser)
    inspect_parser.add_argument("--caller-plugin-id", required=True)
    inspect_parser.add_argument("--authority-scope-digest", required=True)
    inspect_parser.set_defaults(func=run_inspection)


def run_inspection(args: argparse.Namespace, *, command) -> int:
    try:
        result = command(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            authority_scope_digest=args.authority_scope_digest,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    except RuntimeError:
        print("Model embedding authority inspection unavailable.", file=sys.stderr)
        return 1
    print_sanitized_fields(
        result, "app_home", "caller_plugin_id", "authority_scope_digest", "event_revision", "status"
    )
    return 0
