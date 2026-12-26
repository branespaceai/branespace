"""Canonical resource custody rules; engine queries stay with their adapters."""

import time
from collections.abc import Mapping

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import tool_timestamp
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
)
from branespace.kernel.services.connections.oauth._journals.resource_use import (
    recipient_rejection_receipt,
    resource_commitments,
    resource_use_fences,
)
from branespace.kernel.services.connections.oauth._protocol.values import (
    bounded_value,
    value_digest,
)

TOOL_CUSTODY_CLOSURE_SCHEMA_ID = "connection.authorization.oauth.tool_custody_closure.v1"
TOOL_CUSTODY_CLOSED_EVENT = "kernel.agent_tool.invocation.custody_closed"
RECIPIENT_REJECTION_EVENT_TYPES = (
    "kernel.agent_tool.catalog.rejected",
    "kernel.agent_tool.invocation.settled",
    "kernel.agent_tool.recipient_acceptance.invalidated",
    "kernel.capability.invocation.traced",
)


class OAuthResourceUseUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_resource_use_unavailable")


def recipient_rejection_candidate(event_type, payload):
    """Identify closed denial-fact families, never an authorization decision.

    Ordinary successful events do not acquire another persistence dependency.
    The append owner validates the selected fact and its exact reservation before
    atomically adding the denial projection beside the canonical event.
    """
    if event_type in (
        "kernel.agent_tool.catalog.rejected",
        "kernel.agent_tool.invocation.settled",
    ):
        return payload.get("diagnostic_code") == "credential_reflection_blocked"
    if event_type == "kernel.agent_tool.recipient_acceptance.invalidated":
        return payload.get("authorization_binding_digest") is not None
    if event_type == "kernel.capability.invocation.traced":
        value = payload.get("protected_resource_invocation")
        settlement = value.get("settlement") if isinstance(value, Mapping) else None
        return (
            isinstance(settlement, Mapping)
            and settlement.get("diagnostic_code") == "credential_reflection_blocked"
        )
    return False


def recipient_rejection_parent(event_type, payload):
    """Return an exact reservation lookup coordinate, when the fact needs one."""
    from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

    if not recipient_rejection_candidate(event_type, payload):
        return None
    parent = {
        "kernel.agent_tool.catalog.rejected": (
            "kernel.agent_tool.catalog.reserved",
            "operation_id",
        ),
        "kernel.agent_tool.invocation.settled": (
            "kernel.agent_tool.invocation.reserved",
            "invocation_id",
        ),
    }.get(event_type)
    if parent is None:
        return None
    return *parent, require_correlation_id(payload.get(parent[1]))


def recipient_rejection_binding(event_type, source, payload, *, reservation_payloads=()):
    """Pure projection of a denial's exact binding; full operation rules stay owned.

    The projection does not certify successful history or release uncertain
    custody. Those remain explicit operation/audit responsibilities. A malformed
    denial or parent cannot be interpreted as an absent rejection.
    """
    from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
    from branespace.kernel.domain.tools.agent.values.primitives import (
        require_correlation_id,
        require_digest,
    )
    from branespace.kernel.domain.tools.remote.operations import (
        CATALOG_EVENTS,
        replay_catalog_event,
    )
    from branespace.kernel.services.connections.oauth._journals.direct_invocations import (
        parse_direct_resource_trace,
    )
    from branespace.kernel.services.connections.oauth._journals.resource_use import (
        RECIPIENT_REJECTION_SCHEMA_ID,
    )

    if not recipient_rejection_candidate(event_type, payload):
        return None
    direct = event_type == "kernel.capability.invocation.traced"
    if source != ("kernel.capabilities.invocation" if direct else "kernel.agent_tools"):
        raise OAuthResourceUseUnavailable
    parent = recipient_rejection_parent(event_type, payload)
    if parent is not None:
        if len(reservation_payloads) != 1:
            raise OAuthResourceUseUnavailable
        event = reservation_payloads[0]
        if (
            event.event_type != parent[0]
            or event.source != "kernel.agent_tools"
            or event.payload.get(parent[1]) != parent[2]
        ):
            raise OAuthResourceUseUnavailable
        if parent[0] == CATALOG_EVENTS[0]:
            record = replay_catalog_event(None, CATALOG_EVENTS[0], event.payload).record.payload
            binding = record["authority_scope"]["authorization_binding_digest"]
        else:
            record = ToolInvocationReservation.from_reserved_fact(event.payload).payload
            binding = record["approved_record"]["authorization_binding_digest"]
        # The same terminal vocabulary covers static and unauthenticated tools.
        return None if binding is None else require_digest(binding)
    if direct:
        value = parse_direct_resource_trace(payload)["protected_resource_invocation"]
        return require_digest(
            value["reservation"]["authority_scope"]["authorization_binding_digest"]
        )
    receipt = payload.get("receipt_record")
    if (
        not isinstance(receipt, Mapping)
        or set(receipt)
        != {
            "schema_id",
            "schema_version",
            "invocation_id",
            "authorization_binding_digest",
            "recipient_confidentiality_acceptance_digest",
            "dispatch_fence_digest",
            "diagnostic_code",
        }
        or set(payload)
        != {
            "schema_version",
            "invocation_id",
            "authorization_binding_digest",
            "receipt_record",
            "receipt_digest",
        }
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or receipt.get("schema_id") != RECIPIENT_REJECTION_SCHEMA_ID
        or type(receipt.get("schema_version")) is not int
        or receipt["schema_version"] != 1
        or receipt.get("diagnostic_code") != "credential_reflection_blocked"
        or receipt.get("invocation_id") != payload["invocation_id"]
        or receipt.get("authorization_binding_digest") != payload["authorization_binding_digest"]
        or payload["receipt_digest"] != value_digest(RECIPIENT_REJECTION_SCHEMA_ID, receipt)
    ):
        raise OAuthResourceUseUnavailable
    require_correlation_id(payload["invocation_id"])
    require_digest(receipt["recipient_confidentiality_acceptance_digest"])
    require_digest(receipt["dispatch_fence_digest"])
    return require_digest(payload["authorization_binding_digest"])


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


def checked_recipient_rejection(current, expected, require_evidence):
    if current != expected or current.dispatch is None or current.settlement is not None:
        raise OAuthResourceUseUnavailable
    payload = recipient_rejection_receipt(current)
    if not callable(require_evidence) or require_evidence(current) is not None:
        raise OAuthResourceUseUnavailable
    return payload


def checked_tool_closure(current, expected, closure_method, require_evidence):
    if current != expected or not callable(require_evidence):
        raise OAuthResourceUseUnavailable
    try:
        payload = tool_custody_closure_receipt(current, closure_method=closure_method)
    except ValueError, KeyError, TypeError:
        raise OAuthResourceUseUnavailable from None
    return payload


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


def require_valid_recipient_history(uses):
    """Consume validated resource journals before declaring this binding ready."""
    for kind, operation in uses:
        fact = operation.terminal_fact if kind == "catalog" else operation.settlement
        if fact is not None and fact.get("diagnostic_code") == "credential_reflection_blocked":
            raise OAuthResourceUseUnavailable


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
    read_approved_selection=None,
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
    selection = (
        read_selection(approval.payload["parents"]["registration_selection_id"])
        if read_approved_selection is None
        else read_approved_selection(approval)
    )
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
