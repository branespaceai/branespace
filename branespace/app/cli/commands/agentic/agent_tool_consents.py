"""Local inspection and exact withdrawal of remembered Agent tool consent."""

import json
import sys

from branespace.app.services.agents.tools.authority.consent_management import (
    list_remembered_tool_consents,
    revoke_remembered_tool_consent,
)


def register_consent_parsers(groups, *, add_home_argument):
    commands = groups.add_parser(
        "remembered-approvals", help="Inspect or revoke remembered MCP approvals."
    )
    actions = commands.add_subparsers(dest="consent_action", required=True)
    for action in ("list", "revoke"):
        parser = actions.add_parser(action)
        add_home_argument(parser)
        parser.add_argument("--profile", required=True)
        parser.set_defaults(func=run_consents)
        if action == "list":
            parser.add_argument("--after-id")
        else:
            parser.add_argument("consent_id")
            parser.add_argument("--expected-revision", type=int, required=True)


def run_consents(args):
    try:
        values = {"home": args.home, "profile_id": args.profile}
        result = (
            list_remembered_tool_consents(**values, after_id=args.after_id)
            if args.consent_action == "list"
            else revoke_remembered_tool_consent(
                **values,
                consent_id=args.consent_id,
                expected_revision=args.expected_revision,
                command_origin="local.cli",
            )
        )
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except Exception:
        print(
            "Remembered approval command could not be confirmed. Inspect its current state.",
            file=sys.stderr,
        )
        return 1
