"""Local inspection and exact withdrawal of remembered Agent tool consent."""

import json
import sys
from functools import partial


def register_consent_parsers(groups, *, add_home_argument, service_factory):
    commands = groups.add_parser(
        "remembered-approvals", help="Inspect or revoke remembered tool approvals."
    )
    actions = commands.add_subparsers(dest="consent_action", required=True)
    for action in ("list", "revoke"):
        parser = actions.add_parser(action)
        add_home_argument(parser)
        parser.add_argument("--profile", required=True)
        parser.set_defaults(func=partial(run_consents, service_factory=service_factory))
        if action == "list":
            parser.add_argument("--after-id")
        else:
            parser.add_argument("consent_id")
            parser.add_argument("--expected-revision", type=int, required=True)


def run_consents(args, *, service_factory):
    try:
        service = service_factory(args.home)
        values = {"profile_id": args.profile}
        result = (
            service.list(**values, after_id=args.after_id)
            if args.consent_action == "list"
            else service.revoke(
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
