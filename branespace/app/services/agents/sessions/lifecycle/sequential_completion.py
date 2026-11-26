"""Fresh, non-authorizing terminal proofs before conversation publication."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    classify_sequential_inspection_snapshot,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    read_run_rows,
)
from branespace.app.services.agents.runs.sequential.inspection.snapshot import (
    sequential_inspection_snapshot_from_rows,
    validate_sequential_inspection_move_chunk,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)


class SequentialCompletionProofUnavailable(ValueError):
    """Only the fixed proof failures below are translated by the command service."""


def require_proven_sequential_completion(
    *,
    app_home: Path,
    response: AgentRunSequentialResponse,
    invocation_id: str,
    execution_profile: str,
    bound_turn_id: str | None = None,
    storage_provider,
    expected_history=None,
) -> None:
    """Require a fresh complete lifecycle whose tail is the returned final Move."""

    if storage_provider is None:
        raise TypeError("sequential completion requires selected storage.")
    with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
        require_proven_sequential_completion_in_storage(
            storage=storage,
            app_home=app_home,
            response=response,
            invocation_id=invocation_id,
            execution_profile=execution_profile,
            bound_turn_id=bound_turn_id,
            expected_history=expected_history,
        )


def require_proven_sequential_completion_in_storage(
    *,
    storage,
    app_home,
    response,
    invocation_id,
    execution_profile,
    bound_turn_id=None,
    expected_history=None,
    scope=None,
):
    """Validate all canonical completion facts in the caller's one operation.

    Publication invokes this inside its serialized writer. A construction owner
    can use the read facade above before its own separately admitted effects.
    Neither path retains a permission decision or opens nested proof sessions.
    """
    if storage is None:
        raise TypeError("sequential completion requires selected storage.")
    if execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
        return _require_function_tool_completion(
            app_home,
            response.payload,
            invocation_id,
            execution_profile,
            bound_turn_id,
            storage=storage,
            expected_history=expected_history,
            scope=scope,
        )
    payload = response.payload
    history = storage.history.require_current(
        storage.admitted_history if expected_history is None else expected_history,
        scope=scope,
    )
    try:
        rows = read_run_rows(
            storage,
            job_id=payload["job_id"],
            after_sequence=0,
            page_limit=256,
            validate_moves=validate_sequential_inspection_move_chunk,
        )
        snapshot = None if rows is None else sequential_inspection_snapshot_from_rows(rows)
    except Exception:
        raise SequentialCompletionProofUnavailable(
            "sequential Agent Run completion is not durably proven."
        ) from None
    sequential = classify_sequential_inspection_snapshot(
        snapshot,
        job_id=payload["job_id"],
        after_sequence=0,
        page_limit=256,
    )
    require_standard_completion_record(
        sequential,
        payload=payload,
        invocation_id=invocation_id,
        execution_profile=execution_profile,
    )
    storage.history.require_current(history, scope=scope)


def require_standard_completion_record(sequential, *, payload, invocation_id, execution_profile):
    if (
        sequential is None
        or sequential.classification != "completed"
        or sequential.reason_code is not None
        or sequential.record is None
    ):
        raise SequentialCompletionProofUnavailable(
            "sequential Agent Run completion is not durably proven."
        )
    record = sequential.record
    page = record["move_page"]
    items = page["items"]
    if (
        record["invocation_id"] != invocation_id
        or record["job_id"] != payload["job_id"]
        or record["run_id"] != payload["run_id"]
        or record["execution_profile"] != execution_profile
        or record["move_count"] != payload["move_count"]
        or page["observed_total"] != payload["move_count"]
        or page["next_after_sequence"] is not None
        or len(items) != payload["move_count"]
        or not items
        or items[-1]["move_id"] != payload["final_move_id"]
        or items[-1]["sequence"] != payload["move_count"]
        or items[-1]["state"] != "completed"
        or record["job_state"] != "completed"
        or record["run_state"] != "completed"
        or record["delegation_state"] != "closed"
    ):
        raise SequentialCompletionProofUnavailable(
            "sequential Agent Run completion identity is inconsistent."
        )


def require_sequential_completion_execution_profile(execution_profile: str) -> None:
    if execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
        return
    if execution_profile not in {
        AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    }:
        raise SequentialCompletionProofUnavailable("durable turn is not a sequential Agent run.")


def _require_function_tool_completion(
    home, payload, invocation_id, profile, turn_id, *, storage, expected_history=None, scope=None
):
    # The sequential package also composes session workspaces while importing.
    # Resolve the inspection function only once module initialization is over.
    from branespace.app.services.agents.runs.function_tools.inspection.runs import (
        _inspect_rows,
        read_function_tool_run_rows_in_storage,
    )

    history = storage.history.require_current(
        storage.admitted_history if expected_history is None else expected_history,
        scope=scope,
    )
    rows = read_function_tool_run_rows_in_storage(storage, home=home, job_id=payload["job_id"])
    inspected = None if rows is None else _inspect_rows(rows)
    require_function_tool_completion_record(
        inspected, payload=payload, invocation_id=invocation_id, profile=profile, turn_id=turn_id
    )
    storage.history.require_current(history, scope=scope)
    return rows


def require_function_tool_publication_receipt(context, *, run_rows, claimed, terminal):
    """Validate new turn facts against the immutable Run proven in this writer.

    Only the fixed conversation publisher runs between proof and receipt. It
    writes the conversation/turn graph, never the already terminal Run or Moves.
    These facts are not retained beyond this transaction or used as permission.
    """
    from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
        function_tool_run_turn_summary,
    )

    try:
        turn_rows = context.session.function_tool_turns.by_id(claimed.turn_id)
        if turn_rows is None or turn_rows.turn != terminal:
            raise ValueError("Turn publication receipt differs from its result.")
        classification, record = function_tool_run_turn_summary(
            turn_rows,
            root=run_rows.receipts,
            tail=run_rows.tail,
            classification="completed",
        )
        if (
            classification != "completed"
            or run_rows.success_events[0].sequence >= turn_rows.lifecycle[-1].sequence
            or record["turn_state"] != terminal.state.value
            or record["turn_terminal_event_id"] != terminal.latest_event_id
            or terminal.state.value not in {"completed", "cancelled"}
            or (
                terminal.turn_id,
                terminal.job_id,
                terminal.run_id,
                terminal.agent_run_invocation_id,
            )
            != (claimed.turn_id, claimed.job_id, claimed.run_id, claimed.agent_run_invocation_id)
        ):
            raise ValueError("Turn publication identity is inconsistent.")
    except (ValueError, TypeError, AttributeError) as exc:
        raise SequentialCompletionProofUnavailable(
            "sequential Agent Run publication is not durably proven."
        ) from exc


def require_function_tool_completion_record(inspected, *, payload, invocation_id, profile, turn_id):
    """Compare a coherent durable proof with this exact publication claim."""
    if (
        inspected is None
        or inspected["classification"] != "completed"
        or inspected["record"] is None
    ):
        raise SequentialCompletionProofUnavailable(
            "sequential Agent Run completion is not durably proven."
        )
    record = inspected["record"]
    page, count = record["moves"], payload["move_count"]
    if (
        turn_id is None
        or record["turn_id"] != turn_id
        or record["invocation_id"] != invocation_id
        or record["job_id"] != payload["job_id"]
        or record["run_id"] != payload["run_id"]
        or record["execution_profile"] != profile
        or record["move_count"] != count
        or page["next_after_sequence"] is not None
        or len(page["items"]) != count
        or not page["items"]
        or page["items"][-1]["move_id"] != payload["final_move_id"]
        or page["items"][-1]["sequence"] != count
        or page["items"][-1]["state"] != "completed"
        or record["job_state"] != "completed"
        or record["run_state"] != "completed"
        or record["delegation_state"] != "closed"
    ):
        raise SequentialCompletionProofUnavailable(
            "sequential Agent Run completion identity is inconsistent."
        )
