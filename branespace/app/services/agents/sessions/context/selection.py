"""Normalized complete selection evidence in the caller's existing transaction."""

import json
from hashlib import sha256

from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.record_deltas import make_record, reconstruct_record
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_ROW_EVENT = "kernel.conversation.turn.context_source_selected"


def _digest(rows):
    value = sha256()
    for row in rows:
        value.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        value.update(b"\n")
    return "sha256:" + value.hexdigest()


def record_context_selection(events, *, actor_id, payload, transaction_scope=None):
    value = dict(context_selection_event_payload(payload))
    rows = value.pop("selected_turns")
    namespace = value["conversation_id"]
    window = events.read_context_record_window(
        namespace=namespace,
        event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    )
    parent = window[0] if window else None
    previous = (
        ()
        if parent is None
        else read_context_selection(events, parent, _window=window)["selected_turns"]
    )
    append = events.append if transaction_scope is None else events.append_in_current_transaction
    return append(
        **({} if transaction_scope is None else {"scope": transaction_scope}),
        event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor_id=actor_id,
        payload={
            **value,
            "parent_operation_id": namespace,
            "record": make_record(
                rows, key="turn_id", parent=parent, previous=previous, position_base=1
            ),
        },
    )


def read_context_selection(events, event, *, _window=None):
    """Require a complete ordered set; never infer absent rows or truncate."""
    value = to_json_compatible(event.payload)
    if (
        event.event_type != AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
    ):
        raise AgentSessionTurnValidationError("conversation context event is invalid.")
    if "selected_turns" in value:
        # Original complete selection events precede both row and delta forms.
        # The closed schema rejects mixed representations and malformed rows.
        return context_selection_event_payload(value)
    if "record" in value:
        namespace = value.get("parent_operation_id")
        if namespace != value.get("conversation_id"):
            raise AgentSessionTurnValidationError("conversation context ancestry is foreign.")
        window = (
            _window
            if _window is not None
            else events.read_context_record_window(
                namespace=namespace,
                event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                before_sequence=event.sequence,
            )
        )
        try:
            rows = reconstruct_record(
                event,
                window,
                key="turn_id",
                namespace=namespace,
                event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                position_base=1,
            )
        except ContextBudgetError as error:
            raise AgentSessionTurnValidationError(str(error)) from error
        del value["record"], value["parent_operation_id"]
        return context_selection_event_payload({**value, "selected_turns": rows})
    count = value.pop("selected_turn_count", None)
    digest = value.pop("selected_turn_digest", None)
    if (
        event.event_type != AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or type(count) is not int
        or count < 0
        or type(digest) is not str
        or "selected_turns" in value
    ):
        raise AgentSessionTurnValidationError("conversation context commitment is invalid.")
    rows, after = [], 0
    while True:
        page = events.list_events_by_type(
            event_types=(_ROW_EVENT,),
            operation_id=value["turn_id"],
            after_sequence=after,
            limit=100,
        )
        if not page:
            break
        for row_event in page:
            row = to_json_compatible(row_event.payload)
            if (
                row_event.source != event.source
                or row_event.actor_id != event.actor_id
                or not after < row_event.sequence < event.sequence
                or set(row) != {"operation_id", "conversation_id", "selection"}
                or row["operation_id"] != value["turn_id"]
                or row["conversation_id"] != value["conversation_id"]
            ):
                raise AgentSessionTurnValidationError("conversation context row is invalid.")
            rows.append(row["selection"])
            after = row_event.sequence
    if len(rows) != count or _digest(rows) != digest:
        raise AgentSessionTurnValidationError("conversation context coverage is incomplete.")
    return context_selection_event_payload({**value, "selected_turns": rows})
