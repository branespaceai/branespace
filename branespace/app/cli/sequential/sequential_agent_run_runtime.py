"""Foreground runtime composition for the local sequential agent Run CLI."""

from __future__ import annotations

import asyncio
import signal
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from types import FrameType
from typing import Any

from branespace.app.cli.commands.agentic.computer_executions import (
    _resource_record_payloads,
    _select_current_generation_resource,
)
from branespace.app.cli.storage.lifetime import runtime_storage_arguments
from branespace.app.services.agents.runs.sequential import (
    LocalCliSequentialRunInitialOutcome,
    LocalCliSequentialRunPreparationResult,
    create_sequential_agent_run_live_cancellation,
    invoke_prepared_memory_bound_local_cli_sequential_run,
    invoke_prepared_memory_disabled_local_cli_sequential_run,
    prepare_memory_bound_local_cli_sequential_run,
    prepare_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.command_projection import (
    project_sequential_execution_start_result,
)
from branespace.app.services.agents.runs.sequential.inspection.events import (
    SelectedSequentialEventReader,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.computer_executions.custody.primitives import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.computer_executions.direct.queries import (
    list_mounted_computer_resources,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.adapters.secrets.registry import (
    default_secret_vault_registry,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareRequest,
    parse_sequential_run_prepare_request,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
)
from branespace.kernel.services.agent_runs.fact_contracts import AgentRunEventReader

_GATE_SHUTDOWN_TIMEOUT_SECONDS = 5.0
_CONTROL_THREAD_JOIN_TIMEOUT_SECONDS = 5.0
_RUNTIME_CLEANUP_FAILED = "Sequential agent Run runtime cleanup failed."
_LIVE_CONTROL_FAILED = "Sequential agent Run live control cleanup failed."


def invoke_local_cli_sequential_agent_run(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    prepare_request_for_resource: Callable[[str], SequentialRunPrepareRequest],
    selected_storage=None,
) -> AgentRunSequentialCommandResult:
    """Prepare, approve, and foreground-execute one exact sequential Run."""

    if not callable(prepare_request_for_resource):
        raise TypeError("Sequential agent Run request binder is invalid.")
    app_home = resolve_home(home)
    source_roots = _canonical_source_roots(plugin_source_roots)

    mounted_runtime = None
    runtime_scope = None
    process_gates = None
    body_completed = False
    result: AgentRunSequentialCommandResult | None = None
    try:
        mounted_runtime = load_and_mount_plugin_runtime(
            home=app_home,
            plugin_source_roots=source_roots,
            **runtime_storage_arguments(selected_storage),
        )
        asyncio.run(mounted_runtime.start())
        provider = runtime_storage_provider(app_home, mounted_runtime.loading_result)
        history = mounted_runtime.loading_result._publication_metadata.history
        records = list_mounted_computer_resources(
            home=app_home,
            catalog=mounted_runtime.computer_resources,
            storage_provider=provider,
        )
        selected_index = _select_current_generation_resource(
            records=records,
            record_payloads=_resource_record_payloads(records),
        )
        selected_resource_reference = records[selected_index].descriptor.resource_reference
        request = _revalidate_prepare_request(
            prepare_request_for_resource(selected_resource_reference),
            expected_resource_reference=selected_resource_reference,
        )
        runtime_scope = mounted_runtime.open_operation_scope()
        vault = default_secret_vault_registry()
        process_gates = ComputerExecutionProcessGates()
        event_reader = SelectedSequentialEventReader(
            storage_provider=provider, expected_history=history
        )
        inspection_reader = SelectedSequentialInspectionReader(
            storage_provider=provider, expected_history=history
        )

        preparation = _prepare_sequential_run(
            app_home=app_home,
            source_roots=source_roots,
            request=request,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            vault=vault,
        )
        result = _continue_prepared_sequential_run(
            inspection_reader=inspection_reader,
            request=request,
            preparation=preparation,
            process_gates=process_gates,
            event_reader=event_reader,
        )
        result = revalidate_agent_run_sequential_command_result(result)
        body_completed = True
    finally:
        cleanup_failed = _cleanup_runtime(
            runtime_scope=runtime_scope,
            process_gates=process_gates,
            mounted_runtime=mounted_runtime,
        )
        if body_completed and cleanup_failed:
            raise RuntimeError(_RUNTIME_CLEANUP_FAILED)

    if result is None:
        raise RuntimeError("Sequential agent Run result is unavailable.")
    return result


def _prepare_sequential_run(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    request: SequentialRunPrepareRequest,
    mounted_runtime: Any,
    runtime_scope: Any,
    vault: Any,
) -> LocalCliSequentialRunPreparationResult:
    payload = request.payload
    arguments = {
        "home": app_home,
        "plugin_source_roots": source_roots,
        "mounted_runtime": mounted_runtime,
        "runtime_scope": runtime_scope,
        "vault": vault,
        "agent_provider_id": payload["agent_provider_id"],
        "model_provider_id": payload["model_provider_id"],
        "model_id": payload["model_id"],
        "resource_reference": payload["resource_reference"],
        "computer_cwd": payload["computer_cwd"],
        "computer_predicates": payload["computer_predicates"],
        "computer_allowance": payload["computer_allowance"],
        "delegation_lifetime_seconds": payload["delegation_lifetime_seconds"],
        "request_payload": payload["request"],
    }
    if payload["memory_mode"] == "disabled":
        result = prepare_memory_disabled_local_cli_sequential_run(**arguments)
    elif payload["memory_mode"] == "bound":
        result = prepare_memory_bound_local_cli_sequential_run(
            **arguments,
            memory_recall_provider_id=payload["memory_recall_provider_id"],
            memory_observe_provider_id=payload["memory_observe_provider_id"],
            memory_scope_id=payload["memory_scope_id"],
        )
    else:
        raise RuntimeError("Sequential agent Run Memory mode is unavailable.")
    if type(result) is not LocalCliSequentialRunPreparationResult:
        raise RuntimeError("Sequential agent Run preparation is unavailable.")
    return result


def _continue_prepared_sequential_run(
    *,
    inspection_reader: SelectedSequentialInspectionReader,
    request: SequentialRunPrepareRequest,
    preparation: LocalCliSequentialRunPreparationResult,
    process_gates: ComputerExecutionProcessGates,
    event_reader: AgentRunEventReader,
) -> AgentRunSequentialCommandResult:
    if preparation.state is not SequentialRunInitialChallengePreparationState.PREPARED:
        state = (
            AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN
            if preparation.state is SequentialRunInitialChallengePreparationState.OUTCOME_UNKNOWN
            else AgentRunSequentialCommandResultState.UNAVAILABLE
        )
        return _lifecycle_absent_result(state=state)

    prepared = preparation.prepared
    if prepared is None:
        raise RuntimeError("Sequential agent Run preparation lost custody.")
    plan = prepared.prepare_result.plan.payload
    challenge_id = plan["challenge_id"]
    invocation_id = plan["invocation_id"]
    memory_mode = request.payload["memory_mode"]
    if (
        plan["memory_mode"] != memory_mode
        or prepared.prepare_result.challenge_packet.challenge_id != challenge_id
    ):
        raise RuntimeError("Sequential agent Run preparation identity changed.")

    foreground = _invoke_prepared_with_live_sigint(
        prepared=prepared,
        memory_mode=memory_mode,
        process_gates=process_gates,
        event_reader=event_reader,
    )
    if type(foreground) is LocalCliSequentialRunInitialOutcome:
        return _initial_result(
            state=foreground.state,
            challenge_id=challenge_id,
            invocation_id=invocation_id,
        )
    if type(foreground) is not SequentialAgentRunExecutionResult:
        raise RuntimeError("Sequential agent Run execution result is unavailable.")
    return project_sequential_execution_start_result(
        inspection_reader=inspection_reader,
        challenge_id=challenge_id,
        invocation_id=invocation_id,
        memory_mode=memory_mode,
        execution=foreground,
    )


def _invoke_prepared_with_live_sigint(
    *,
    prepared: Any,
    memory_mode: str,
    process_gates: ComputerExecutionProcessGates,
    event_reader: AgentRunEventReader,
) -> LocalCliSequentialRunInitialOutcome | SequentialAgentRunExecutionResult:
    control = _SequentialRunLiveSigintControl()
    body_completed = False
    result: LocalCliSequentialRunInitialOutcome | SequentialAgentRunExecutionResult | None = None
    try:
        control.start()
        live_cancellation = create_sequential_agent_run_live_cancellation()
        invoke = (
            invoke_prepared_memory_disabled_local_cli_sequential_run
            if memory_mode == "disabled"
            else invoke_prepared_memory_bound_local_cli_sequential_run
        )
        result = invoke(
            prepared=prepared,
            computer_process_gates=process_gates,
            event_reader=event_reader,
            live_cancellation=live_cancellation,
            on_live_custody=lambda: control.bind_live_cancellation(live_cancellation),
        )
        body_completed = True
    finally:
        cleanup_failed = control.settle()
        if body_completed and cleanup_failed:
            raise RuntimeError(_LIVE_CONTROL_FAILED)

    if result is None:
        raise RuntimeError("Sequential agent Run foreground result is unavailable.")
    return result


class _SequentialRunLiveSigintControl:
    """Pre-live dormant bridge for one exact retained invocation slot.

    A selected-v2 caller may arm the bridge once its exact cancellation slot is
    retained by the foreground owner.  The request can latch before lifecycle
    initialization, but its effect waits until the coordinator publishes exact
    live control; prelaunch closure instead settles it without a Run effect.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._control_thread = threading.Thread(
            target=self._request_cancellation,
            name="branespace-sequential-run-sigint",
            daemon=True,
        )
        self._live_cancellation: Any = None
        self._interrupt_event: threading.Event | None = None
        self._owner_settled = False
        self._previous_handler: Any = None
        self._handler_installed = False
        self._interrupt_dispatched = False

    def start(self) -> None:
        self._control_thread.start()

    def bind_live_cancellation(self, live_cancellation: Any) -> None:
        with self._condition:
            if self._owner_settled or self._live_cancellation is not None:
                raise RuntimeError("Sequential agent Run live control is unavailable.")
            interrupt_event = live_cancellation.interrupt_event_for_owner()

            def handle_sigint(_signal_number: int, _frame: FrameType | None) -> None:
                interrupt_event.set()

            previous_handler = signal.signal(signal.SIGINT, handle_sigint)
            self._previous_handler = previous_handler
            self._handler_installed = True
            self._live_cancellation = live_cancellation
            self._interrupt_event = interrupt_event
            self._condition.notify_all()

    def settle(self) -> bool:
        with self._condition:
            interrupt_event = self._interrupt_event
            interrupt_latched = interrupt_event is not None and interrupt_event.is_set()
        restore_failed = False
        # Successful restoration closes this bridge before the no-interrupt
        # owner-settled transition; a SIGINT up to that point remains live.
        if self._handler_installed and not interrupt_latched:
            try:
                signal.signal(signal.SIGINT, self._previous_handler)
            except Exception:
                restore_failed = True
            else:
                self._handler_installed = False
        with self._condition:
            interrupt_latched = interrupt_event is not None and interrupt_event.is_set()
            if not interrupt_latched:
                self._owner_settled = True
                self._condition.notify_all()
        if interrupt_event is not None and not interrupt_latched:
            interrupt_event.set()
        while self._control_thread.is_alive():
            try:
                self._control_thread.join(_CONTROL_THREAD_JOIN_TIMEOUT_SECONDS)
            except BaseException:
                if not self._handler_installed:
                    raise
                continue
        if self._handler_installed:
            try:
                signal.signal(signal.SIGINT, self._previous_handler)
            except Exception:
                restore_failed = True
            else:
                self._handler_installed = False
        with self._condition:
            self._owner_settled = True
            interrupt_lost = interrupt_latched and not self._interrupt_dispatched
            self._condition.notify_all()
        return restore_failed or interrupt_lost

    def _request_cancellation(self) -> None:
        with self._condition:
            while self._live_cancellation is None and not self._owner_settled:
                self._condition.wait()
            if self._owner_settled:
                return
            live_cancellation = self._live_cancellation
            interrupt_event = self._interrupt_event
        if interrupt_event is None:
            return
        interrupt_event.wait()
        with self._condition:
            if self._owner_settled:
                return
            self._interrupt_dispatched = True
            self._condition.notify_all()
        try:
            live_cancellation.cancel()
        except BaseException:
            return


def _initial_result(
    *,
    state: SequentialRunInitialChallengeState,
    challenge_id: str,
    invocation_id: str,
) -> AgentRunSequentialCommandResult:
    if state is SequentialRunInitialChallengeState.DENIED:
        return _lifecycle_absent_result(
            state=AgentRunSequentialCommandResultState.APPROVAL_DENIED,
            challenge_id=challenge_id,
            invocation_id=invocation_id,
        )
    if state is SequentialRunInitialChallengeState.EXPIRED:
        return _lifecycle_absent_result(
            state=AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
            challenge_id=challenge_id,
            invocation_id=invocation_id,
        )
    state = (
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN
        if state is SequentialRunInitialChallengeState.OUTCOME_UNKNOWN
        else AgentRunSequentialCommandResultState.UNAVAILABLE
    )
    return _lifecycle_absent_result(state=state)


def _lifecycle_absent_result(
    *,
    state: AgentRunSequentialCommandResultState,
    challenge_id: str | None = None,
    invocation_id: str | None = None,
) -> AgentRunSequentialCommandResult:
    reasons = {
        AgentRunSequentialCommandResultState.UNAVAILABLE: "unavailable",
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN: "outcome_unknown",
        AgentRunSequentialCommandResultState.APPROVAL_DENIED: "approval_denied",
        AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED: "challenge_expired",
    }
    try:
        reason_code = reasons[state]
    except KeyError, TypeError:
        raise RuntimeError("Sequential agent Run pre-lifecycle result is unavailable.") from None
    return _command_result(
        state=state,
        lifecycle_present=False,
        challenge_id=challenge_id,
        invocation_id=invocation_id,
        job_id=None,
        run_id=None,
        delegation_id=None,
        reason_code=reason_code,
        resource_quarantined=False,
        response=None,
        observation_lane_state=None,
    )


def _command_result(
    *,
    state: AgentRunSequentialCommandResultState,
    lifecycle_present: bool,
    challenge_id: str | None,
    invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    delegation_id: str | None,
    reason_code: str | None,
    resource_quarantined: bool,
    response: Any,
    observation_lane_state: str | None,
) -> AgentRunSequentialCommandResult:
    parsed = parse_agent_run_sequential_command_result(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "state": state.value,
            "lifecycle_present": lifecycle_present,
            "challenge_id": challenge_id,
            "invocation_id": invocation_id,
            "job_id": job_id,
            "run_id": run_id,
            "delegation_id": delegation_id,
            "reason_code": reason_code,
            "duplicate_state": None,
            "resource_quarantined": resource_quarantined,
            "response": response,
            "observation_lane_state": observation_lane_state,
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )
    return revalidate_agent_run_sequential_command_result(parsed)


def _revalidate_prepare_request(
    value: SequentialRunPrepareRequest,
    *,
    expected_resource_reference: str,
) -> SequentialRunPrepareRequest:
    if type(value) is not SequentialRunPrepareRequest:
        raise TypeError("Sequential agent Run request is invalid.")
    snapshot = parse_sequential_run_prepare_request(value.payload)
    if snapshot != value or snapshot.payload["resource_reference"] != expected_resource_reference:
        raise ValueError("Sequential agent Run request changed during revalidation.")
    return snapshot


def _canonical_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Sequential agent Run plugin roots are invalid.")
    try:
        return tuple(Path(root).expanduser().resolve() for root in source_roots)
    except Exception:
        raise ValueError("Sequential agent Run plugin roots are invalid.") from None


def _cleanup_runtime(
    *,
    runtime_scope: Any,
    process_gates: ComputerExecutionProcessGates | None,
    mounted_runtime: Any,
) -> bool:
    failed = False
    gates_settled = True
    if process_gates is not None:
        try:
            process_gates.begin_shutdown()
        except BaseException:
            failed = True
        try:
            shutdown = process_gates.finish_shutdown(timeout_seconds=_GATE_SHUTDOWN_TIMEOUT_SECONDS)
            if (
                type(shutdown) is not ComputerExecutionProcessGateShutdownResult
                or shutdown.state is not ComputerExecutionProcessGateShutdownState.COMPLETE
            ):
                failed = True
                gates_settled = False
        except BaseException:
            failed = True
            gates_settled = False
    if not gates_settled:
        return True
    if runtime_scope is not None:
        try:
            runtime_scope.revoke()
        except BaseException:
            failed = True
    if mounted_runtime is not None:
        try:
            asyncio.run(mounted_runtime.stop())
        except BaseException:
            failed = True
    return failed
