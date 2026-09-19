"""Metadata-only CLI reads over the same durable tool inspection services."""

import sys

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


def add_page_arguments(parser):
    parser.add_argument(
        "--after-sequence", default="0", help="Return items strictly after this sequence."
    )
    parser.add_argument("--page-limit", default="256", help="Return 1 through 256 items.")


def run_function_tool_inspect(args):
    try:
        result = inspect_function_tool_run(home=args.home, job_id=args.job_id, **_page(args))
        if result is None:
            print("Agent Run was not found.", file=sys.stderr)
            return 1
        print(canonical_json_bytes(result).decode("utf-8"))
        return 0 if result["classification"] in {"running", "completed"} else 1
    except Exception:
        print(
            "Function-tool Run inspection is unavailable or its query is invalid.", file=sys.stderr
        )
        return 1


def run_tool_receipts(args):
    try:
        result = read_function_tool_turn_receipts(
            home=args.home,
            session_id=args.session_id,
            turn_id=args.turn_id,
            **_page(args),
        )
        if result is None:
            print("Conversation turn was not found in this session.", file=sys.stderr)
            return 1
        print(canonical_json_bytes(result).decode("utf-8"))
        return (
            0
            if result["state"] in {"queued", "running", "cancellation_requested", "completed"}
            else 1
        )
    except Exception:
        print(
            "Function-tool turn receipts are unavailable or the query is invalid.", file=sys.stderr
        )
        return 1


def _page(args):
    result = {}
    for name, minimum, maximum in (("after_sequence", 0, 2**63 - 1), ("page_limit", 1, 256)):
        value = getattr(args, name)
        if (
            type(value) is not str
            or not 1 <= len(value) <= 19
            or not value.isascii()
            or not value.isdecimal()
        ):
            raise ValueError
        parsed = int(value)
        if not minimum <= parsed <= maximum:
            raise ValueError
        result[name] = parsed
    return result
