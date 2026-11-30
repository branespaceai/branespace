"""Optional Core-native counters; provider wire details stay in this plugin."""

import json
from collections.abc import Mapping
from contextlib import suppress


def report_token_usage(context, response, *, embedding=False):
    recorder = getattr(context, "record_native_stats", None)
    if not callable(recorder):
        return
    try:
        if isinstance(response, bytes):
            response = json.loads(response, object_pairs_hook=_unique_object)
        if not isinstance(response, Mapping) or not isinstance(response.get("usage"), Mapping):
            return
        usage = response["usage"]
        inputs = usage.get("prompt_tokens" if embedding else "input_tokens")
        outputs = 0 if embedding else usage.get("output_tokens")
        if any(
            type(value) is not int or not 0 <= value <= 2**53 - 1 for value in (inputs, outputs)
        ):
            return
        total = inputs + outputs
        if total > 2**53 - 1:
            return
        if "total_tokens" in usage and (
            type(usage["total_tokens"]) is not int or usage["total_tokens"] != total
        ):
            return
        # Input/output totals already include cached/reasoning subsets.
        with suppress(Exception):
            recorder({"ai.tokens.input": inputs, "ai.tokens.output": outputs})
    except ValueError, TypeError, UnicodeError, RecursionError:
        return


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate provider response field.")
        result[key] = value
    return result
