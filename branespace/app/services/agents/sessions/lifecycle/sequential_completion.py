"""Fresh, non-authorizing terminal proofs before conversation publication."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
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
    if execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
        return _require_function_tool_completion(
            app_home,
            response.payload,
            invocation_id,
            execution_profile,
            bound_turn_id,
            storage_provider=storage_provider,
            expected_history=expected_history,
        )
    payload = response.payload
    sequential = SequentialAgentRunInspector(
        SelectedSequentialInspectionReader(
            storage_provider=storage_provider, expected_history=expected_history
        )
    ).inspect(job_id=payload["job_id"])
    require_standard_completion_record(
        sequential,
        payload=payload,
        invocation_id=invocation_id,
        execution_profile=execution_profile,
    )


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
    home, payload, invocation_id, profile, turn_id, *, storage_provider, expected_history=None
):
    # The sequential package also composes session workspaces while importing.
    # Resolve the inspection function only once module initialization is over.
    from branespace.app.services.agents.runs.function_tools.inspection.runs import (
        inspect_function_tool_run,
    )

    inspected = inspect_function_tool_run(
        home=home,
        job_id=payload["job_id"],
        page_limit=256,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )
    require_function_tool_completion_record(
        inspected, payload=payload, invocation_id=invocation_id, profile=profile, turn_id=turn_id
    )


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
