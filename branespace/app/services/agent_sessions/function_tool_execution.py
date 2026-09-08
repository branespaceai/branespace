"""One consumed function-tool launch through canonical conversation publication."""

from __future__ import annotations

from threading import current_thread

from branespace.app.services.agent_runs.function_tools.coordinator import (
    execute_function_tool_cli_launch,
    execute_function_tool_web_launch,
)
from branespace.app.services.agent_runs.function_tools.initial_launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.app.services.agent_runs.function_tools.inspection import inspect_function_tool_run
from branespace.app.services.agent_sessions.commands import (
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
)


def execute_function_tool_cli_turn(custody, *, activity_sink=None):
    """Return a freshly proven terminal turn, never a transient provider answer.

    Publication is attempted once. A lost acknowledgement is resolved only by
    durable readback; neither execution nor output publication is replayed.
    """
    return _execute_turn(custody, execute_function_tool_cli_launch, activity_sink=activity_sink)


def execute_function_tool_web_turn(custody, *, presenter_ready, activity_sink=None):
    """Use the Web presenter while preserving the same canonical output boundary."""
    return _execute_turn(
        custody,
        execute_function_tool_web_launch,
        presenter_ready=presenter_ready,
        activity_sink=activity_sink,
    )


def _execute_turn(custody, launch, **launch_options):
    if (
        type(custody) is not FunctionToolInitialLaunchCustody
        or current_thread() is not custody._thread
        or custody._closed
        or custody._claimed
        or custody._turn is None
    ):
        raise RuntimeError("function_tool_turn_execution_unavailable")
    claimed, profile = custody._turn, custody._prepared.profile
    service = AgentSessionService(app_home=profile.home, plugin_source_roots=profile.source_roots)
    result = launch(custody, **launch_options)
    publication_unknown = False
    if result.state == "succeeded" and result.response is not None:
        try:
            terminal = service.complete_sequential_turn(
                claimed=claimed,
                generation_id=claimed.claimed_generation_id,
                response_payload=result.response,
                agent_run_invocation_id=claimed.agent_run_invocation_id,
            )
        except AgentSessionError:
            publication_unknown = True
        else:
            return _require_terminal_readback(profile.home, claimed, terminal)
    inspection = _inspect_bound_run(profile.home, claimed)
    known = (
        not publication_unknown
        and result.state in {"failed", "cancelled"}
        and inspection is not None
        and inspection["classification"] == result.state
        and (
            result.state != "cancelled"
            or inspection["record"]["turn_state"] in {"cancellation_requested", "cancelled"}
        )
    )
    items = () if inspection is None else inspection["record"]["moves"]["items"]
    terminal = service.fail_turn(
        claimed=claimed,
        generation_id=claimed.claimed_generation_id,
        outcome_unknown=not known,
        reason_code=f"function_tool_run_{result.state}"
        if known
        else "function_tool_turn_publication_unknown"
        if publication_unknown
        else "function_tool_run_outcome_unknown",
        reason=(
            "The function-tool Run was cancelled."
            if result.state == "cancelled"
            else "The function-tool Run failed."
        )
        if known
        else "The function-tool turn outcome could not be proven.",
        agent_run_invocation_id=claimed.agent_run_invocation_id,
        job_id=claimed.job_id,
        run_id=claimed.run_id,
        move_id=None if not items else items[-1]["move_id"],
    )
    return _require_terminal_readback(profile.home, claimed, terminal)


def _inspect_bound_run(home, claimed):
    inspection = inspect_function_tool_run(home=home, job_id=claimed.job_id)
    record = None if inspection is None else inspection["record"]
    if (
        record is None
        or record["turn_id"] != claimed.turn_id
        or record["job_id"] != claimed.job_id
        or record["run_id"] != claimed.run_id
        or record["invocation_id"] != claimed.agent_run_invocation_id
        or record["execution_profile"] != claimed.execution_profile
        or record["moves"]["next_after_sequence"] is not None
        or len(record["moves"]["items"]) != record["move_count"]
    ):
        return None
    return inspection


def _require_terminal_readback(home, claimed, terminal):
    inspected = _inspect_bound_run(home, claimed)
    if (
        inspected is None
        or inspected["record"]["turn_state"] != terminal.state.value
        or inspected["record"]["turn_terminal_event_id"] != terminal.latest_event_id
        or terminal.state.value not in {"completed", "failed", "cancelled", "outcome_unknown"}
        or (terminal.turn_id, terminal.job_id, terminal.run_id, terminal.agent_run_invocation_id)
        != (claimed.turn_id, claimed.job_id, claimed.run_id, claimed.agent_run_invocation_id)
    ):
        raise AgentSessionOutcomeUnknown("function-tool turn terminal readback is unavailable.")
    return terminal
