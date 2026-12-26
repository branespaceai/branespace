"""Canonical native-tool compatibility receipts shared by the selected storage adapters."""

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_ACTOR_ID,
    NATIVE_TOOL_CHECK_BRANE_TYPE,
    NATIVE_TOOL_CHECK_DISPATCHED_EVENT,
    NATIVE_TOOL_CHECK_SETTLED_EVENT,
    NATIVE_TOOL_CHECK_SOURCE,
    NATIVE_TOOL_CHECK_TERMINAL_STATES,
    NativeToolCheckUnavailable,
    validate_native_tool_check_record,
)


def _invalid():
    return NativeToolCheckUnavailable("native_tool_check_unavailable")


def decode_check_receipt(operation_id, rows, brane):
    if not rows:
        if brane is not None:
            raise _invalid()
        return None, False
    if (
        len(rows) > 2
        or brane is None
        or (
            brane.brane_type != NATIVE_TOOL_CHECK_BRANE_TYPE
            or brane.source_event_id != rows[0]["id"]
        )
    ):
        raise _invalid()
    records = []
    for index, row in enumerate(rows):
        if (
            row["event_type"]
            != (
                NATIVE_TOOL_CHECK_DISPATCHED_EVENT
                if index == 0
                else NATIVE_TOOL_CHECK_SETTLED_EVENT
            )
            or row["source"] != NATIVE_TOOL_CHECK_SOURCE
            or row["actor_id"] != NATIVE_TOOL_CHECK_ACTOR_ID
            or (index and row["sequence"] <= rows[index - 1]["sequence"])
        ):
            raise _invalid()
        try:
            record = validate_native_tool_check_record(
                parse_bounded_json(row["payload_json"], maximum_bytes=8_192), operation_id
            )
        except TypeError, ValueError:
            raise _invalid() from None
        if not index and record["state"] != "outcome_unknown":
            raise _invalid()
        if index and any(record[key] != records[0][key] for key in ("scope", "scope_digest")):
            raise _invalid()
        records.append(record)
    return records[-1], len(rows) == 2


def require_supported_model(current, terminal, route_digest, model_id):
    if (
        current is None
        or not terminal
        or (model_id is not None and current["scope"]["model_id"] != model_id)
        or current["state"] != "supported"
        or current["scope"]["route_digest"] != route_digest
    ):
        raise _invalid()


def dispatch_record(operation_id, scope):
    return {
        "operation_id": operation_id,
        "scope": scope,
        "scope_digest": scoped_authority_scope_digest(scope),
        "state": "outcome_unknown",
    }


def require_settlement(operation_id, scope_digest, state):
    require_correlation_id(operation_id)
    require_digest(scope_digest)
    if type(state) is not str or state not in NATIVE_TOOL_CHECK_TERMINAL_STATES:
        raise _invalid()
