"""One consumed function-tool launch through canonical conversation publication."""

from __future__ import annotations

from threading import current_thread

from branespace.app.services.agents.runs.function_tools.construction.execution import (
    FunctionToolTurnConstruction,
)
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
    execute_function_tool_remote_launch,
    execute_function_tool_web_launch,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
)
from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
    FunctionToolInitialLaunchCustody,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerUnavailable,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    FunctionToolTurnContextUnavailable,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspaceError,
    merge_agent_session_output_drafts,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    COMPUTER_OPERATION_STOP_REASONS,
    INITIAL_TOOL_STOP_REASONS,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import _require_current_claim
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.personal.sequential_completion import (
    sequential_turn_session,
)
from branespace.app.services.agents.sessions.personal.storage import (
    PersonalExecutionStorage,
    personal_operation,
)
from branespace.app.services.agents.sessions.projections.activity import (
    _AgentSessionAnswerSnapshotPublisher,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.approvals.shell_selection import (
    REVIEW_REQUIRED_MESSAGE,
    REVIEW_REQUIRED_REASON,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolPreparationExpired,
    RemoteFunctionToolUnavailable,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogReadinessExpired,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState


def initial_catalog_failure(error):
    """Recognize only a definite deadline refusal through host preparation wrappers."""
    for _ in range(6):
        if type(error) in (RemoteCatalogReadinessExpired, RemoteFunctionToolPreparationExpired):
            return "function_tool_initial_catalog_expired"
        if type(error) not in (
            FunctionToolTurnContextUnavailable,
            FunctionToolInitialOwnerUnavailable,
            FunctionToolInitialConsentUnavailable,
            RemoteFunctionToolUnavailable,
        ):
            break
        error = error.__cause__ or error.__context__
    return None


def initial_consumption_failure(initialized):
    """A confirmed invalidation does not establish which binding check failed."""
    challenge = initialized.challenge
    if (
        initialized.state.value == "denied"
        and challenge is not None
        and challenge.payload["approved_at"] is not None
        and challenge.invalidation_code
        is SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
    ):
        return "function_tool_initial_authority_unconfirmed"
    return None


def fail_unpublished_function_tool_turn(
    service,
    claimed,
    *,
    unknown,
    initial_approval_expired=False,
    context_permission_required=False,
    shell_review_required=False,
    context_storage_busy=False,
    initial_storage_check_failed=False,
    initial_storage_busy=False,
    initial_tool_failure=None,
):
    """Close a failed launch once, preserving any Run that already exists."""
    home = service._app_home
    with (
        personal_operation("function-tool turn could not be read."),
        sequential_turn_session(
            service._execution.provider, claimed=claimed, readonly=True
        ) as context,
    ):
        history = context.session.history.current()
        rows = context.session.function_tool_turns.by_id(claimed.turn_id)
        if rows is None:
            raise AgentSessionOutcomeUnknown("The function-tool turn could not be read.")
        current = require_function_tool_turn(rows)
    if current.state not in (
        AgentSessionTurnState.RUNNING,
        AgentSessionTurnState.CANCELLATION_REQUESTED,
    ):
        return current
    inspected = (
        None
        if current.run_id is None
        else _inspect_bound_run(
            home, current, storage_provider=service._execution.provider, expected_history=history
        )
    )
    moves = () if inspected is None else inspected["record"]["moves"]["items"]
    return service.fail_turn(
        claimed=claimed,
        generation_id=claimed.claimed_generation_id,
        expected_history=history,
        outcome_unknown=unknown or current.run_id is not None,
        reason_code="function_tool_turn_outcome_unknown"
        if unknown or current.run_id
        else REVIEW_REQUIRED_REASON
        if shell_review_required
        else "function_tool_initial_approval_expired"
        if initial_approval_expired
        else "function_tool_context_permission_required"
        if context_permission_required
        else "function_tool_context_storage_busy"
        if context_storage_busy
        else "function_tool_initial_storage_busy"
        if initial_storage_busy
        else "function_tool_initial_storage_check_failed"
        if initial_storage_check_failed
        else initial_tool_failure
        if initial_tool_failure in INITIAL_TOOL_STOP_REASONS
        else "function_tool_initial_unavailable",
        reason=(
            "The Run outcome could not be proven. Inspect the turn before submitting another request."
            if unknown or current.run_id is not None
            else REVIEW_REQUIRED_MESSAGE
            if shell_review_required
            else "The approval expired before the Run started. Send your message again when you’re ready to approve."
            if initial_approval_expired
            else (
                "The Agent did not start because this attempt requires model or "
                "conversation-context permission. Review access for its profile."
            )
            if context_permission_required
            else (
                "The Agent could not start because local storage was busy. "
                "Your message was saved. Send it again when you’re ready."
            )
            if context_storage_busy or initial_storage_busy
            else (
                "Core stopped this attempt because an internal startup storage check failed. "
                "No Agent Run was created. Your message remains saved; it was not retried."
            )
            if initial_storage_check_failed
            else INITIAL_TOOL_STOP_REASONS.get(
                initial_tool_failure,
                "The Agent Run could not start. The cause has not been established.",
            )
        ),
        agent_run_invocation_id=current.agent_run_invocation_id,
        job_id=current.job_id,
        run_id=current.run_id,
        move_id=None if not moves else moves[-1]["move_id"],
    )


def _publish_answer_snapshot(publisher, *, storage_provider, expected_history, claimed, response):
    """One current Turn read excludes cancellation while Core publishes locally."""
    try:
        # The selected writer fence excludes cancellation. No durable writes or
        # arbitrary observer callbacks occur inside this presentation boundary.
        with (
            sequential_turn_session(
                storage_provider, claimed=claimed, expected_history=expected_history
            ) as context,
        ):
            rows = context.session.function_tool_turns.by_id(claimed.turn_id)
            current = None if rows is None else require_function_tool_turn(rows)
            _require_current_claim(
                current, claimed=claimed, generation_id=claimed.claimed_generation_id
            )
            if response["job_id"] != claimed.job_id or response["run_id"] != claimed.run_id:
                return
            publisher.publish(tuple(block["text"] for block in response["output"]))
    except BaseException:
        # Oversize/lost presentation and read uncertainty never change Run truth.
        pass
    finally:
        publisher.close()


def execute_function_tool_cli_turn(
    custody,
    *,
    activity_sink=None,
    computer_process_gates=None,
    live_control_ready=None,
    answer_snapshot_publisher=None,
    model_input_capture=None,
):
    """Return a freshly proven terminal turn, never a transient provider answer.

    Publication is attempted once. A lost acknowledgement is resolved only by
    durable readback; neither execution nor output publication is replayed.
    """
    options = (
        {} if computer_process_gates is None else {"computer_process_gates": computer_process_gates}
    )
    if live_control_ready is not None:
        options["live_control_ready"] = live_control_ready
    return _execute_turn(
        custody,
        execute_function_tool_cli_launch,
        activity_sink=activity_sink,
        answer_snapshot_publisher=answer_snapshot_publisher,
        model_input_capture=model_input_capture,
        **options,
    )


def execute_function_tool_remote_turn(
    custody, *, computer_process_gates=None, live_control_ready=None, model_input_capture=None
):
    return _execute_turn(
        custody,
        execute_function_tool_remote_launch,
        computer_process_gates=computer_process_gates,
        live_control_ready=live_control_ready,
        model_input_capture=model_input_capture,
    )


def execute_function_tool_web_turn(
    custody,
    *,
    presenter_ready,
    accepted_submission=None,
    artifact_presenter_ready=None,
    activity_sink=None,
    computer_process_gates=None,
    computer_presenter_factory=None,
    live_control_ready=None,
    answer_snapshot_publisher=None,
    model_input_capture=None,
    app_document=None,
):
    """Use the Web presenter while preserving the same canonical output boundary."""
    options = (
        {}
        if computer_process_gates is None
        else {
            "computer_process_gates": computer_process_gates,
            "computer_presenter_factory": computer_presenter_factory,
        }
    )
    if app_document is not None:
        options["app_document"] = app_document
    if live_control_ready is not None:
        options["live_control_ready"] = live_control_ready
    return _execute_turn(
        custody,
        execute_function_tool_web_launch,
        accepted_submission=accepted_submission,
        presenter_ready=presenter_ready,
        artifact_presenter_ready=artifact_presenter_ready,
        activity_sink=activity_sink,
        answer_snapshot_publisher=answer_snapshot_publisher,
        model_input_capture=model_input_capture,
        **options,
    )


def _execute_turn(
    custody, launch, *, answer_snapshot_publisher=None, accepted_submission=None, **launch_options
):
    if (
        type(custody) is not FunctionToolInitialLaunchCustody
        or current_thread() is not custody._thread
        or custody._closed
        or custody._claimed
        or custody._turn is None
    ):
        raise RuntimeError("function_tool_turn_execution_unavailable")
    claimed, profile = custody._turn, custody._prepared.profile
    workspace = custody._prepared.operation_workspace
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    history = custody._prepared.computer._storage_history
    service = AgentSessionService(
        app_home=profile.home,
        plugin_source_roots=profile.source_roots,
        storage_provider=provider,
        execution_storage=PersonalExecutionStorage(provider, expected_history=history),
    )
    service._accepted_submission = accepted_submission
    construction = (
        FunctionToolTurnConstruction(custody)
        if custody._prepared.construction is not None
        else None
    )
    publisher = answer_snapshot_publisher
    if publisher is not None:
        if type(publisher) is not _AgentSessionAnswerSnapshotPublisher:
            raise TypeError("answer snapshot publisher is invalid.")
        publisher.require_turn(session_id=claimed.conversation_id, turn_id=claimed.turn_id)
        if construction is None:
            launch_options["provisional_response_ready"] = lambda response: (
                _publish_answer_snapshot(
                    publisher,
                    storage_provider=provider,
                    expected_history=history,
                    claimed=claimed,
                    response=response,
                )
            )
    try:
        result = launch(custody, **launch_options)
    finally:
        if publisher is not None:
            publisher.close()
    publication_unknown = False
    if result.state == "succeeded" and result.response is not None:
        try:
            artifacts = merge_agent_session_output_drafts(
                workspace=() if workspace is None else workspace.collect_output_drafts(),
                generated=result.generated_artifacts,
            )
            terminal = (
                construction.publish(execution=result, service=service, artifacts=artifacts)
                if construction is not None
                else service.complete_sequential_turn(
                    claimed=claimed,
                    generation_id=claimed.claimed_generation_id,
                    response_payload=result.response,
                    agent_run_invocation_id=claimed.agent_run_invocation_id,
                    artifacts=artifacts,
                    expected_history=history,
                )
            )
        except AgentSessionError, AgentSessionOperationWorkspaceError:
            publication_unknown = True
        else:
            if terminal is not None:
                # Publication validates its exact receipt in the same writer;
                # return follows acknowledged commit and confirmed cleanup.
                return terminal
            publication_unknown = construction is not None and construction.sink_opened
            if construction is not None and not publication_unknown:
                terminal = service.fail_turn(
                    claimed=claimed,
                    generation_id=claimed.claimed_generation_id,
                    expected_history=history,
                    outcome_unknown=False,
                    reason_code="function_tool_response_withheld",
                    reason="The Run completed, but its selected response filters withheld the conversation output.",
                    agent_run_invocation_id=claimed.agent_run_invocation_id,
                    job_id=claimed.job_id,
                    run_id=claimed.run_id,
                    move_id=result.response["final_move_id"],
                )
                return _require_terminal_readback(
                    profile.home,
                    claimed,
                    terminal,
                    storage_provider=provider,
                    expected_history=history,
                )
    inspection = _inspect_bound_run(
        profile.home, claimed, storage_provider=provider, expected_history=history
    )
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
    if known:
        reason_code = f"function_tool_run_{result.state}"
        if result.state == "cancelled":
            reason = "The function-tool Run was cancelled."
        elif inspection["reason_code"] in COMPUTER_OPERATION_STOP_REASONS:
            reason_code = inspection["reason_code"]
            reason = COMPUTER_OPERATION_STOP_REASONS[reason_code]
        elif inspection["reason_code"] == "memory_recall_failed":
            reason = "The Run failed while reading its selected Memory."
        else:
            reason = "The function-tool Run failed."
    elif publication_unknown:
        reason_code = "function_tool_turn_publication_unknown"
        reason = (
            "Branespace couldn’t confirm that the final answer was saved. "
            "Check the conversation before sending the request again."
        )
    else:
        reason_code = "function_tool_run_outcome_unknown"
        reason = _unconfirmed_run_reason(
            inspection,
            profile.record.document.function_tool_bindings,
            reported_tool_error_invocation_id=result.reported_tool_error_invocation_id,
        )
    terminal = service.fail_turn(
        claimed=claimed,
        generation_id=claimed.claimed_generation_id,
        expected_history=history,
        outcome_unknown=not known,
        reason_code=reason_code,
        reason=reason,
        agent_run_invocation_id=claimed.agent_run_invocation_id,
        job_id=claimed.job_id,
        run_id=claimed.run_id,
        move_id=None if not items else items[-1]["move_id"],
    )
    return _require_terminal_readback(
        profile.home, claimed, terminal, storage_provider=provider, expected_history=history
    )


def _unconfirmed_run_reason(inspection, bindings, *, reported_tool_error_invocation_id=None):
    intent = None if inspection is None else inspection["record"]["unresolved_tool_intent"]
    if intent is None or intent["dispatch_event_id"] is None:
        return "Branespace couldn’t confirm how this request ended. Review tool activity before sending it again."
    tool = "a tool"
    for binding in bindings.bindings:
        if binding.digest == intent["binding_digest"]:
            name = binding.payload["public_name"]
            if name.isprintable() and name.strip():
                tool = f"“{name}”"
            break
    if intent["invocation_id"] == reported_tool_error_invocation_id:
        return (
            f"{tool} returned an error. Branespace stopped because the service may have "
            "completed part of the request. Review tool activity before trying again."
        )
    return f"Branespace tried to call {tool} but couldn’t confirm the result. Review tool activity before trying again."


def _inspect_bound_run(home, claimed, *, storage_provider=None, expected_history=None):
    inspection = inspect_function_tool_run(
        home=home,
        job_id=claimed.job_id,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )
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


def _require_terminal_readback(
    home, claimed, terminal, *, storage_provider=None, expected_history=None
):
    inspected = _inspect_bound_run(
        home, claimed, storage_provider=storage_provider, expected_history=expected_history
    )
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
