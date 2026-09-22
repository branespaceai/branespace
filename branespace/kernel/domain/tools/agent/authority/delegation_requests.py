"""Finite materialized read sets for initial consent; these values grant nothing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from branespace.kernel.domain.governance.computer_delegation_policy import (
    computer_delegation_deadline,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_TOOL_CALLS,
    AgentToolContractValidationError,
    require_correlation_id,
    tool_timestamp,
)

_FIELDS = frozenset({"binding_id", "maximum_call_count", "requests"})
_INVALID = "tool_delegation_request_set_invalid"


def validate_tool_delegation_requests(value, *, bindings=None, displayed=False):
    """Validate syntax, then the complete ordered binding join when available.

    Live application preparation additionally reproduces every complete request
    with the current capability projection. No callable or inferred predicate is
    a member of this finite set.
    """
    try:
        entries = bounded_json_value(value, maximum_bytes=131_072)
        if not isinstance(entries, Sequence) or isinstance(entries, str | bytes | Mapping):
            raise ValueError
        if not 1 <= len(entries) <= MAX_TOOL_CALLS:
            raise ValueError
        fields = _FIELDS | {"destination"} if displayed else _FIELDS
        ids, requests, calls = [], 0, 0
        for entry in entries:
            if not isinstance(entry, Mapping) or set(entry) != fields:
                raise ValueError
            ids.append(require_correlation_id(entry["binding_id"]))
            count = entry["maximum_call_count"]
            items = entry["requests"]
            if (
                type(count) is not int
                or not 1 <= count <= MAX_TOOL_CALLS
                or not isinstance(items, Sequence)
                or isinstance(items, str | bytes | Mapping)
                or not 1 <= len(items) <= MAX_TOOL_CALLS
            ):
                raise ValueError
            calls += count
            requests += len(items)
            for request in items:
                if (
                    not isinstance(request, Mapping)
                    or type(request.get("schema_version")) is not int
                    or not 1 <= request["schema_version"] < 2**63
                ):
                    raise ValueError
            if displayed and (
                type(entry["destination"]) is not str
                or not 1 <= len(entry["destination"].encode("utf-8")) <= 4096
            ):
                raise ValueError
        if len(set(ids)) != len(ids) or max(requests, calls) > MAX_TOOL_CALLS:
            raise ValueError
        if bindings is not None:
            if type(bindings) is not SavedToolBindingSet:
                raise ValueError
            delegated = tuple(
                binding
                for binding in bindings.bindings
                if binding.payload["effective_policy"]["operation_approval_class"]
                == "run_delegated"
            )
            if ids != [binding.payload["binding_id"] for binding in delegated]:
                raise ValueError
            for entry, binding in zip(entries, delegated, strict=True):
                if (
                    binding.payload["source_class"] != "typed_capability"
                    or binding.payload["effective_policy"]["effect_floor"] != "read_only"
                ):
                    raise ValueError
                commitments = [
                    binding.request_commitment(delegated_request_arguments(request))
                    for request in entry["requests"]
                ]
                if len(set(commitments)) != len(commitments):
                    raise ValueError
        return entries
    except Exception:
        raise AgentToolContractValidationError(_INVALID) from None


def delegated_request_arguments(request):
    return {key: value for key, value in request.items() if key != "schema_version"}


def delegated_request_rendering_digest(binding, destination, request):
    return tool_value_digest(
        "agent.run.tool_delegation_request_rendering.v1",
        {"binding_digest": binding.digest, "destination": destination, "request": request},
    )


def require_tool_delegation_deadline(plan):
    issued = tool_timestamp(plan["issued_at"])
    deadline = tool_timestamp(plan["function_tool_delegation_deadline"])
    try:
        latest = computer_delegation_deadline(issued, plan["delegation_lifetime_seconds"])
    except ValueError:
        raise AgentToolContractValidationError(_INVALID) from None
    if not issued < deadline <= latest:
        raise AgentToolContractValidationError(_INVALID)
