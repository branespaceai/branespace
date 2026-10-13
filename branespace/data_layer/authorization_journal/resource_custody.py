"""Canonical resource custody rules; engine queries stay with their adapters."""

import time
from collections.abc import Mapping

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import tool_timestamp
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.resource_use import (
    recipient_rejection_receipt,
    resource_commitments,
    resource_use_fences,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    value_digest,
)

TOOL_CUSTODY_CLOSURE_SCHEMA_ID = "connection.authorization.oauth.tool_custody_closure.v1"
TOOL_CUSTODY_CLOSED_EVENT = "kernel.agent_tool.invocation.custody_closed"


class OAuthResourceUseUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_resource_use_unavailable")


def tool_custody_closure_receipt(operation, *, closure_method):
    """Exact ended local MCP custody; never a tool result or external-effect claim."""
    reservation = operation.reservation.payload
    approval = operation.reservation.approval.payload
    fences = reservation["oauth_fences"]
    if (
        type(closure_method) is not str
        or closure_method not in {"provider_call_ended", "owner_reconciled"}
        or approval["source_class"] != "remote_mcp"
        or approval["authentication_class"] != "oauth_bearer"
        or operation.dispatch is None
        or operation.settlement is not None
        or operation.dispatch["credential_use_fence_digest"]
        != fences["credential_use_fence_digest"]
    ):
        raise ValueError("oauth_tool_custody_closure_invalid")
    receipt = bounded_value(
        {
            "schema_id": TOOL_CUSTODY_CLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": reservation["invocation_id"],
            "authorization_binding_digest": approval["authorization_binding_digest"],
            "credential_revision": fences["credential_revision"],
            "credential_use_fence_digest": fences["credential_use_fence_digest"],
            "dispatch_fence_digest": operation.dispatch["dispatch_fence_digest"],
            "closure_method": closure_method,
        },
        maximum_bytes=4096,
    )
    return bounded_value(
        {
            "schema_version": 1,
            "invocation_id": receipt["invocation_id"],
            "authorization_binding_digest": receipt["authorization_binding_digest"],
            "receipt_record": receipt,
            "receipt_digest": value_digest(TOOL_CUSTODY_CLOSURE_SCHEMA_ID, receipt),
        },
        maximum_bytes=8192,
    )


def require_rejection_receipt(operation, event):
    if (
        operation is None
        or operation.settlement is not None
        or event.source != RECIPIENT_ACCEPTANCE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or event.payload != recipient_rejection_receipt(operation)
    ):
        raise OAuthResourceUseUnavailable
    return event.payload


def require_tool_custody_closure(operation, event, dispatch_sequence):
    receipt = event.payload.get("receipt_record")
    if (
        operation is None
        or event.source != RECIPIENT_ACCEPTANCE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or not isinstance(receipt, Mapping)
    ):
        raise OAuthResourceUseUnavailable
    try:
        expected = tool_custody_closure_receipt(
            operation, closure_method=receipt.get("closure_method")
        )
        matches = canonical_json_bytes(event.payload) == canonical_json_bytes(expected)
    except ValueError, KeyError, TypeError:
        raise OAuthResourceUseUnavailable from None
    if not matches or dispatch_sequence is None or event.sequence <= dispatch_sequence:
        raise OAuthResourceUseUnavailable
    return event.payload


def require_idle_resource_uses(
    operations, *, inspect_closure, inspect_rejection, rejection_exists, replacement=False
):
    """Finished local custody may release a fence; time alone never does."""
    for kind, operation in operations:
        if kind == "catalog":
            held = operation.dispatched and (
                operation.terminal_fact is None
                or operation.terminal_fact.get("diagnostic_code") == "credential_reflection_blocked"
            )
        elif kind == "capability":
            held = operation.dispatch is not None and (
                operation.settlement is None or operation.settlement["state"] == "outcome_unknown"
            )
        elif kind == "tool":
            held = operation.dispatch is not None and operation.settlement is None
            identity = operation.reservation.payload["invocation_id"]
            if inspect_closure(identity) is not None:
                held = False
                if rejection_exists(identity):
                    inspect_rejection(identity)
                    held = not replacement
        else:
            raise OAuthResourceUseUnavailable
        if held and replacement:
            # Explicit replacement may supersede proved recipient rejection,
            # without declaring the prior external outcome known.
            if kind == "catalog":
                held = operation.state != "rejected" or operation.terminal_fact is None
            elif kind == "capability":
                held = (
                    operation.settlement is None
                    or operation.settlement["diagnostic_code"] != "credential_reflection_blocked"
                )
            else:
                inspect_rejection(operation.reservation.payload["invocation_id"])
                held = False
        if held:
            raise OAuthResourceUseUnavailable


def require_resource_state(
    *,
    snapshot,
    value,
    kind,
    metadata_only=False,
    allow_dispatched=False,
    read_selection,
    require_dispatch,
    require_recipient,
):
    """Shared credential-generation policy over canonical adapter-owned reads."""
    key, authority_key = {
        "catalog": ("credential_fences", "authority_scope"),
        "tool": ("oauth_fences", "approved_record"),
        "capability": ("oauth_fences", "authority_scope"),
    }[kind]
    if key in value:
        raise OAuthResourceUseUnavailable
    authority = value[authority_key]
    binding_digest = authority["authorization_binding_digest"]
    if (
        snapshot is None
        or snapshot.lifecycle.state
        not in (("ready", "refreshing") if metadata_only else ("ready",))
        or (
            snapshot.lease.operation_id is not None
            and not (
                metadata_only
                and snapshot.lifecycle.state == "refreshing"
                and any(
                    o.record.payload["operation_id"] == snapshot.lease.operation_id
                    and o.state.kind == "refresh"
                    and o.state.stage == "refreshing"
                    for o in snapshot.operations
                )
            )
        )
        or snapshot.lease.unresolved
        or snapshot.pointer is None
        or snapshot.pointer["binding_digest"] != binding_digest
    ):
        raise OAuthResourceUseUnavailable
    if snapshot.disconnect_requested and not metadata_only:
        if not allow_dispatched:
            raise OAuthResourceUseUnavailable
        require_dispatch(snapshot, value, kind)
    validation = next(
        v for v in snapshot.validations if v.digest == snapshot.pointer["validation_fact_digest"]
    )
    metadata = validation.payload["candidate_metadata"]
    deadline = (
        value["deadline_epoch_ms"]
        if kind in ("catalog", "capability")
        else int(tool_timestamp(value["deadline"]).timestamp() * 1000)
    )
    if not metadata_only and (
        not metadata["issued_at_epoch_ms"]
        <= time.time_ns() // 1_000_000
        < metadata["expires_at_epoch_ms"]
        or type(deadline) is not int
        or metadata["expires_at_epoch_ms"] <= deadline + 60_000
    ):
        raise OAuthResourceUseUnavailable
    approval = next(
        a for a in snapshot.approvals if a.digest == snapshot.binding["ceremony_approval_digest"]
    )
    selection = read_selection(approval.payload["parents"]["registration_selection_id"])
    if selection is None:
        raise OAuthResourceUseUnavailable
    commitments = resource_commitments(
        binding=snapshot.binding, approval=approval, selection=selection
    )
    if any(authority[name] != expected for name, expected in commitments.items()):
        raise OAuthResourceUseUnavailable
    fences = resource_use_fences(
        binding=snapshot.binding,
        pointer=snapshot.pointer,
        mutation_revision=snapshot.lease.generation,
        operation=value,
        kind=kind,
    )
    require_recipient(binding_digest)
    return fences, snapshot, metadata
