"""Pure current credential custody from one bounded canonical resource prefix.

These facts describe custody only. They do not admit a tool, refresh a token,
consume an approval, or replace the resource owner's historical graph audit.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import SimpleNamespace

from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    replay_direct_resource_invocation,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    TOOL_CUSTODY_CLOSED_EVENT,
    OAuthResourceUseUnavailable,
    require_rejection_receipt,
    require_tool_custody_closure,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    ToolInvocationReservation,
    validate_tool_invocation_dispatch_fact,
    validate_tool_invocation_settlement_fact,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS, replay_catalog_event
from branespace.kernel.domain.tools.remote.recipient_acceptance import RECIPIENT_ACCEPTANCE_EVENTS
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
)

DIRECT_EVENT = "kernel.capability.invocation.traced"
TOOL_EVENTS = (
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    TOOL_CUSTODY_CLOSED_EVENT,
    RECIPIENT_ACCEPTANCE_EVENTS[1],
)
RESOURCE_EVENT_TYPES = (*CATALOG_EVENTS, *TOOL_EVENTS, DIRECT_EVENT)
MAX_RESOURCE_EVENTS = 5
CURRENT_COLUMNS = (
    "resource_kind",
    "resource_id",
    "binding_digest",
    "reservation_event_id",
    "dispatch_event_id",
    "terminal_event_id",
    "closure_event_id",
    "rejection_event_id",
    "last_event_id",
    "last_sequence",
    "held_refresh",
    "held_replacement",
)


def resource_event_candidate(event_type, payload):
    if event_type == RECIPIENT_ACCEPTANCE_EVENTS[1]:
        # Static MCP recipient acceptance uses this event family too, with an
        # acceptance_id rather than OAuth invocation custody. A partial OAuth
        # envelope still belongs to this validator and must fail closed.
        return any(
            key in payload
            for key in (
                "invocation_id",
                "authorization_binding_digest",
                "receipt_record",
                "receipt_digest",
            )
        )
    return event_type in RESOURCE_EVENT_TYPES and (
        event_type != DIRECT_EVENT or "protected_resource_invocation" in payload
    )


def resource_coordinate(event):
    if not resource_event_candidate(event.event_type, event.payload):
        return None
    try:
        if event.event_type in CATALOG_EVENTS:
            return "catalog", require_correlation_id(event.payload.get("operation_id"))
        return (
            "capability" if event.event_type == DIRECT_EVENT else "tool",
            require_correlation_id(event.payload.get("invocation_id")),
        )
    except ValueError, TypeError:
        raise OAuthResourceUseUnavailable from None


@dataclass(frozen=True, slots=True)
class ResourceCurrentFact:
    resource_kind: str
    resource_id: str
    binding_digest: str
    reservation_event_id: str
    dispatch_event_id: str | None
    terminal_event_id: str | None
    closure_event_id: str | None
    rejection_event_id: str | None
    last_event_id: str
    last_sequence: int
    held_refresh: int
    held_replacement: int

    def row(self):
        return {name: getattr(self, name) for name in CURRENT_COLUMNS}


def _catalog(events):
    current, dispatch, terminal = None, None, None
    if len(events) > 3:
        raise OAuthResourceUseUnavailable
    for event in events:
        if event.source != "kernel.agent_tools" or event.actor_id != "local.node.operator":
            raise OAuthResourceUseUnavailable
        current = replay_catalog_event(current, event.event_type, event.payload)
        if event.event_type == CATALOG_EVENTS[1]:
            dispatch = event.id
        elif event.event_type in CATALOG_EVENTS[2:]:
            terminal = event.id
    binding = current.record.payload["authority_scope"]["authorization_binding_digest"]
    held = current.dispatched and (
        current.terminal_fact is None
        or current.terminal_fact.get("diagnostic_code") == "credential_reflection_blocked"
    )
    replacement = held and (current.state != "rejected" or current.terminal_fact is None)
    return binding, dispatch, terminal, None, None, int(held), int(replacement)


def _tool(events):
    first = events[0]
    if first.event_type != TOOL_INVOCATION_RESERVED_EVENT:
        raise OAuthResourceUseUnavailable
    reservation = ToolInvocationReservation.from_reserved_fact(first.payload)
    operation = SimpleNamespace(reservation=reservation, dispatch=None, settlement=None)
    dispatch = terminal = closure = rejection = None
    dispatch_sequence = None
    for position, event in enumerate(events):
        kind = event.event_type
        if event.source != "kernel.agent_tools":
            raise OAuthResourceUseUnavailable
        if kind in TOOL_EVENTS[:3]:
            if event.actor_id != reservation.approval.actor_id:
                raise OAuthResourceUseUnavailable
            if position == 0:
                continue
            if kind == TOOL_INVOCATION_DISPATCH_EVENT and dispatch is None and terminal is None:
                validate_tool_invocation_dispatch_fact(reservation, event.payload)
                operation.dispatch, dispatch = event.payload, event.id
                dispatch_sequence = event.sequence
            elif kind == TOOL_INVOCATION_SETTLED_EVENT and terminal is None:
                validate_tool_invocation_settlement_fact(
                    reservation, event.payload, dispatched=dispatch is not None
                )
                if dispatch and event.payload["settled_at"] < operation.dispatch["dispatched_at"]:
                    raise OAuthResourceUseUnavailable
                operation.settlement, terminal = event.payload, event.id
            else:
                raise OAuthResourceUseUnavailable
        elif kind == TOOL_CUSTODY_CLOSED_EVENT and closure is None:
            require_tool_custody_closure(operation, event, dispatch_sequence)
            closure = event.id
        elif kind == RECIPIENT_ACCEPTANCE_EVENTS[1] and rejection is None:
            require_rejection_receipt(operation, event)
            rejection = event.id
        else:
            raise OAuthResourceUseUnavailable
    binding = reservation.payload["approved_record"]["authorization_binding_digest"]
    if closure is not None and terminal is not None:
        # The existing independent closure proof applies only while the tool
        # outcome remains unsettled. Do not reinterpret an invalid joined
        # current history as a new release fact.
        raise OAuthResourceUseUnavailable
    held = dispatch is not None and terminal is None
    if closure is not None:
        held = rejection is not None
    replacement = held and rejection is None
    return binding, dispatch, terminal, closure, rejection, int(held), int(replacement)


def _direct(events):
    current = replay_direct_resource_invocation(events)
    binding = current.reservation.payload["authority_scope"]["authorization_binding_digest"]
    dispatch = terminal = None
    for event in events:
        value = event.payload["protected_resource_invocation"]
        if value["dispatch"] is not None and dispatch is None:
            dispatch = event.id
        if value["settlement"] is not None:
            terminal = event.id
    held = current.dispatch is not None and (
        current.settlement is None or current.settlement["state"] == "outcome_unknown"
    )
    replacement = held and (
        current.settlement is None
        or current.settlement["diagnostic_code"] != "credential_reflection_blocked"
    )
    return binding, dispatch, terminal, None, None, int(held), int(replacement)


def resource_current_fact(events):
    """Decode at most five canonical facts; malformed prefixes never mean idle."""
    try:
        if not events or len(events) > MAX_RESOURCE_EVENTS:
            raise OAuthResourceUseUnavailable
        coordinate = resource_coordinate(events[0])
        if coordinate is None:
            raise OAuthResourceUseUnavailable
        previous = 0
        for event in events:
            if (
                not isinstance(event.payload, Mapping)
                or resource_coordinate(event) != coordinate
                or type(event.sequence) is not int
                or event.sequence <= previous
            ):
                raise OAuthResourceUseUnavailable
            previous = event.sequence
        kind, identity = coordinate
        binding, *state = {"catalog": _catalog, "tool": _tool, "capability": _direct}[kind](events)
        if binding is None:
            return None
        return ResourceCurrentFact(
            kind,
            identity,
            digest(binding),
            events[0].id,
            *state[:4],
            events[-1].id,
            events[-1].sequence,
            *state[4:],
        )
    except OAuthResourceUseUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise OAuthResourceUseUnavailable from None
