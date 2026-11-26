"""Reconcile proposal order across model rejections, saved tools and open app documents."""

from branespace.app.services.extensions.views.live_document import (
    APP_DOCUMENT_OPERATION_EVENT,
    APP_DOCUMENT_OPERATION_SOURCE,
)
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    require_correlation_id,
)
from branespace.kernel.ports.substrate.events import EventReadWindow


def app_dispatches_for_rejections(events, run_id, profile, rejections):
    # An ordinal above one must include all preceding proposals in this worker protocol.
    if profile != UNIFIED_FUNCTION_TOOLS_PROFILE or not any(
        event.payload["proposal_ordinal"] > 1 for event in rejections
    ):
        return ()
    (operations,) = events.read_event_windows(
        (EventReadWindow((APP_DOCUMENT_OPERATION_EVENT,), 2 * MAX_PROPOSALS + 1, source_id=run_id),)
    )
    if len(operations) > 2 * MAX_PROPOSALS:
        raise ValueError("app_proposal_history_overflow")
    dispatches = []
    for event in operations:
        value = event.payload
        if (
            event.source != APP_DOCUMENT_OPERATION_SOURCE
            or event.actor_id != "local.node.operator"
            or value.get("run_id") != run_id
            or value.get("source_id") != run_id
        ):
            raise ValueError("app_proposal_source_changed")
        if value["state"] == "dispatched":
            require_correlation_id(value["source_model_move_id"])
            require_correlation_id(value["model_call_id"])
            if (
                type(value.get("proposal_ordinal")) is not int
                or not 1 <= value["proposal_ordinal"] <= MAX_PROPOSALS
            ):
                raise ValueError("app_proposal_ordinal_invalid")
            dispatches.append(event)
    return tuple(dispatches)


def require_proposal_order(source_sequences, invocations, rejections, app_dispatches):
    entries = [
        (source_sequences[item.reservation.approval.payload["source_model_move_id"]], None)
        for item in invocations
    ]
    entries.extend(
        (source_sequences[event.payload["source_model_move_id"]], event.payload["proposal_ordinal"])
        for event in (*rejections, *app_dispatches)
    )
    if len(entries) > MAX_PROPOSALS or len({sequence for sequence, _ in entries}) != len(entries):
        raise ValueError("function_tool_proposal_history_invalid")
    for ordinal, (_, claimed) in enumerate(sorted(entries), 1):
        if claimed is not None and claimed != ordinal:
            raise ValueError("function_tool_proposal_order_changed")
