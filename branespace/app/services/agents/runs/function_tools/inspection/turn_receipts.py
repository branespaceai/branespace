"""Bounded metadata-only turn receipts read from one coherent durable snapshot."""

from __future__ import annotations

from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
    receipt_window,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    _inspect_rows,
    read_function_tool_run_rows_in_storage,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.values.primitives import (
    SIGNED_64_MAX,
    require_correlation_id,
)


def read_function_tool_turn_receipts(
    *,
    home,
    session_id,
    turn_id,
    after_sequence=0,
    page_limit=256,
    storage_provider,
    expected_history=None,
):
    if storage_provider is None:
        raise TypeError("function-tool turn receipts require selected storage.")
    require_correlation_id(session_id)
    require_correlation_id(turn_id)
    if (
        type(after_sequence) is not int
        or not 0 <= after_sequence <= SIGNED_64_MAX
        or type(page_limit) is not int
        or not 1 <= page_limit <= 256
    ):
        raise ValueError("function_tool_turn_receipt_page_invalid")
    try:
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(
                storage.admitted_history if expected_history is None else expected_history
            )
            turn_rows = storage.function_tool_turns.by_id(turn_id)
            if turn_rows is None or turn_rows.turn.conversation_id != session_id:
                storage.history.require_current(history)
                return None
            turn = require_function_tool_turn(turn_rows)
            run_rows = None
            if turn.job_id is not None:
                run_rows = read_function_tool_run_rows_in_storage(
                    storage, home=home, job_id=turn.job_id, page_limit=1
                )
                if run_rows is None or run_rows.turn != turn_rows:
                    raise ValueError("function_tool_turn_run_missing")
            result = _turn_receipt_page(
                turn,
                run_rows,
                session_id=session_id,
                turn_id=turn_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
            )
            storage.history.require_current(history)
            return result
    except Exception:
        raise FunctionToolReceiptsUnavailable("function_tool_turn_receipts_unavailable") from None


def _turn_receipt_page(turn, run_rows, *, session_id, turn_id, after_sequence, page_limit):
    classification = next_after = None
    known = unsuccessful = 0
    items = ()
    if run_rows is not None:
        inspected = _inspect_rows(run_rows)
        classification = inspected["classification"]
        record = inspected["record"]
        known = record["known_attempt_count"]
        unsuccessful = record["known_unsuccessful_count"]
        # Run inspection already validated every receipt, including those outside this page.
        receipts = record["receipts"]["items"]
        if len(receipts) != known:
            raise ValueError("function_tool_turn_receipts_incomplete")
        items, next_after = receipt_window(receipts, after_sequence, page_limit)
    return freeze_json_like(
        {
            "schema_id": "conversation.turn.tool_receipt_page.v1",
            "schema_version": 1,
            "session_id": session_id,
            "turn_id": turn_id,
            "state": turn.state.value,
            "revision": turn.revision,
            "execution_profile": turn.execution_profile,
            "job_id": turn.job_id,
            "run_id": turn.run_id,
            "invocation_id": turn.agent_run_invocation_id,
            "run_classification": classification,
            "known_attempt_count": known,
            "known_unsuccessful_count": unsuccessful,
            "completed_with_tool_limitations": turn.state is AgentSessionTurnState.COMPLETED
            and classification == "completed"
            and unsuccessful > 0,
            "native_tool_activity": [] if run_rows is None else native_tool_activity(run_rows),
            "items": list(items),
            "next_after_sequence": next_after,
        }
    )


def native_tool_activity(rows):
    """Summarize validated Moves, independently of receipt and Move pagination.

    These are display counts, not new settlements or execution authority.
    Model/Memory work and receipt-backed tool Moves are deliberately excluded.
    """
    counts = {(kind, state): count for kind, state, count in rows.move_state_counts}
    result = []
    for role in (
        SequentialMoveRole.WEB_SEARCH,
        SequentialMoveRole.IMAGE_GENERATION,
        SequentialMoveRole.COMPUTER_EXECUTION,
        SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
    ):
        item = {
            "kind": role.value,
            "succeeded": counts.get((role.move_type, MoveState.COMPLETED), 0),
            "unsuccessful": counts.get((role.move_type, MoveState.FAILED), 0),
            "unresolved": counts.get((role.move_type, MoveState.RUNNING), 0),
        }
        if item["succeeded"] + item["unsuccessful"] + item["unresolved"]:
            result.append(item)
    return result
