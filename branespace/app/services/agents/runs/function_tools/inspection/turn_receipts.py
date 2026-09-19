"""Bounded metadata-only turn receipts read from one coherent durable snapshot."""

from __future__ import annotations

from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
    _receipt_page_from_rows,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    _inspect_rows,
    _validate_move,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.function_tool_inspection import (
    SQLiteFunctionToolRunReader,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.values.primitives import (
    SIGNED_64_MAX,
    require_correlation_id,
)


def read_function_tool_turn_receipts(
    *, home, session_id, turn_id, after_sequence=0, page_limit=256
):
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
        result = SQLiteFunctionToolRunReader(
            database_path=database_path(resolve_home(home)),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        ).read_turn(session_id=session_id, turn_id=turn_id, validate_move=_validate_move)
        if result is None:
            return None
        turn_rows, run_rows = result
        turn = require_function_tool_turn(turn_rows)
        page, classification = None, None
        if run_rows is not None:
            inspected = _inspect_rows(run_rows)
            classification = inspected["classification"]
            page = _receipt_page_from_rows(
                run_rows.receipts,
                after_sequence=after_sequence,
                page_limit=page_limit,
            )
        known = 0 if page is None else page.known_attempt_count
        unsuccessful = 0 if page is None else page.known_unsuccessful_count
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
                "items": [] if page is None else list(page.items),
                "next_after_sequence": None if page is None else page.next_after_sequence,
            }
        )
    except Exception:
        raise FunctionToolReceiptsUnavailable("function_tool_turn_receipts_unavailable") from None
