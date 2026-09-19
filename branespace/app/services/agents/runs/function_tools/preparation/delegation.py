"""Reproduce every initial read request with its actual selected projection."""

from collections.abc import Mapping, Sequence

from branespace.app.services.agents.runs.function_tools.execution.typed_tools import (
    typed_tool_review,
)
from branespace.kernel.domain.tools.agent.authority.delegation_requests import (
    delegated_request_arguments,
    validate_tool_delegation_requests,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value


def materialize_function_tool_read_requests(profile, entries):
    """Surface input contains arguments; the host supplies the registered fixed fields."""
    if type(entries) is tuple and not entries:
        return ()
    entries = bounded_json_value(entries, maximum_bytes=131_072)
    if (
        not isinstance(entries, Sequence)
        or isinstance(entries, str | bytes | Mapping)
        or len(entries) > 32
    ):
        raise ValueError("tool_read_request_set_invalid")
    if not entries:
        return ()
    selected = {
        binding.payload["binding_id"]: binding
        for binding in profile.record.document.function_tool_bindings.bindings
        if binding.payload["source_class"] == "typed_capability"
        and binding.payload["effective_policy"]["operation_approval_class"] == "run_delegated"
    }
    requests = []
    total_calls = total_requests = 0
    for entry in entries:
        if not isinstance(entry, Mapping) or set(entry) != {
            "binding_id",
            "maximum_call_count",
            "arguments",
        }:
            raise ValueError("tool_read_request_set_invalid")
        arguments = entry["arguments"]
        count = entry["maximum_call_count"]
        if (
            type(count) is not int
            or not 1 <= count <= 32
            or not isinstance(arguments, Sequence)
            or isinstance(arguments, str | bytes | Mapping)
            or not 1 <= len(arguments) <= 32
            or not all(isinstance(item, Mapping) for item in arguments)
            or entry["binding_id"] not in selected
        ):
            raise ValueError("tool_read_request_set_invalid")
        total_calls += count
        total_requests += len(arguments)
        if max(total_calls, total_requests) > 32:
            raise ValueError("tool_read_request_set_invalid")
        binding = selected[entry["binding_id"]]
        requests.append(
            {
                "binding_id": entry["binding_id"],
                "maximum_call_count": entry["maximum_call_count"],
                "requests": [
                    typed_tool_review(profile, binding, arguments)[1]
                    for arguments in entry["arguments"]
                ],
            }
        )
    validate_tool_delegation_requests(
        requests, bindings=profile.record.document.function_tool_bindings
    )
    return requests


def prepare_function_tool_delegations(profile, requests):
    bindings = profile.record.document.function_tool_bindings
    selected = {
        binding.payload["binding_id"]: binding
        for binding in bindings.bindings
        if binding.payload["effective_policy"]["operation_approval_class"] == "run_delegated"
    }
    if not selected and not requests:
        return ()
    entries = validate_tool_delegation_requests(requests, bindings=bindings)
    displayed = []
    for entry in entries:
        binding = selected[entry["binding_id"]]
        destination = None
        for request in entry["requests"]:
            current_destination, materialized = typed_tool_review(
                profile, binding, delegated_request_arguments(request)
            )
            if materialized != request or destination not in (None, current_destination):
                raise ValueError("tool_delegation_request_projection_changed")
            destination = current_destination
        displayed.append({**entry, "destination": destination})
    return bounded_json_value(displayed, maximum_bytes=131_072)
