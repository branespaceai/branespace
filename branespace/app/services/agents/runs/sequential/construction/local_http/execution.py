"""Drive one initialized exact local.http selected-v2 production owner."""

from __future__ import annotations

from contextlib import closing

from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    SequentialResponseConstructionOperationUnavailable,
    SequentialResponseConstructionOperationWithheld,
    _prepare_local_http_sequential_response_construction_operation,
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
    _SequentialResponseConstructionProductionCleanupCustody,
)
from branespace.app.services.agents.runs.sequential.construction.production.command_projection import (
    SequentialResponseConstructionRequired,
)
from branespace.app.services.agents.runs.sequential.construction.production.launch_owner import (
    _SequentialResponseConstructionProductionLaunchOwner,
)
from branespace.app.services.agents.runs.sequential.construction.production.launch_result import (
    _SequentialResponseConstructionProductionLaunchResult,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.production_preparation import (
    _launch_and_prepare_sequential_response_construction_execution,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.http.construction.sink import (
    _execute_local_http_sequential_response_construction_operation,
    _withhold_retained_local_http_sequential_response_construction_operation,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
)

from .foreground import (
    _claim_and_ack_local_http_foreground_outcome,
    _reconcile_local_http_response_construction_foreground,
    _run_local_http_response_construction_foreground,
)
from .terminal import (
    _project_local_http_disclosure_withheld,
)

_UNAVAILABLE = "selected v2 local.http production execution is unavailable."


def _resume_retained_initialized_local_http_response_construction(owner: object) -> None:
    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
        _adopt_initialized_live,
    )

    if type(owner) is not ProductionSequentialHttpResponseConstructionExecutor:
        raise TypeError(_UNAVAILABLE) from None
    with owner._lock:
        owner._thread_guard.require_current()
        if not owner._session_initialized_pending:
            return
        handoff = owner._session_handoff
        live_control = owner._session_live_control
    if handoff is not None or live_control is not None:
        from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
            SequentialResponseConstructionSessionInitializationHandoff,
        )
        from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
            SequentialHttpLiveControlPublication,
        )

        if (
            type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
            or type(live_control) is not SequentialHttpLiveControlPublication
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        _adopt_initialized_live(owner, handoff=handoff, live_control=live_control)
    _execute_initialized_local_http_response_construction(owner)


def _execute_initialized_local_http_response_construction(owner: object) -> None:
    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
    )

    if type(owner) is not ProductionSequentialHttpResponseConstructionExecutor:
        raise TypeError(_UNAVAILABLE) from None
    owner._thread_guard.require_current()
    live = owner._live
    foreground = owner._foreground
    admission = owner._foreground_admission
    launch = owner._launch
    if live is None or foreground is None or admission is None:
        raise RuntimeError(_UNAVAILABLE) from None
    owner._destination._require_launch_for_execution(
        source=owner,
        live=live,
        launch=launch,
    )
    with owner._lock:
        if owner._launch is not launch or not owner._session_initialized_pending:
            raise RuntimeError(_UNAVAILABLE) from None
        owner._session_initialized_pending = False
    live._claim_for_worker_launch(destination=launch)
    launch._claim_for_preparation()
    projection_custody = launch._claim_projection_custody()
    with owner._lock:
        owner._projection_custody = projection_custody
    with closing(connect_existing_database(database_path(owner._app_home))) as connection:
        _launch_and_prepare_sequential_response_construction_execution(
            destination=launch,
            computer_process_gates=owner._gates,
            event_reader=SQLiteEventStore(connection),
        )
    launched = launch._claim_preparation_result()
    if type(launched) is not _SequentialResponseConstructionProductionLaunchResult:
        raise RuntimeError(_UNAVAILABLE) from None
    execution = None
    if launched.state == "prepared":
        execution = _execute_prepared_foreground(
            owner,
            launch=launch,
            launched=launched,
        )
        if execution is None:
            owner._pending_unknown = True
            owner._state = "settling"
            return
    execution, projection = projection_custody._project(
        launched=launched,
        execution=execution,
    )
    with owner._lock:
        owner._projection_custody = None
        owner._execution = None
    if type(projection) is AgentRunSequentialResponseConstructionCommandResult:
        owner._pending_result = projection
        owner._state = "settling"
        return
    if type(projection) is not SequentialResponseConstructionRequired:
        owner._pending_unknown = True
        owner._state = "settling"
        return
    if owner._production_cleanup is not None:
        owner._pending_unknown = True
        owner._state = "settling"
        return
    launch._scrub_after_execution()
    with owner._lock:
        owner._launch = None
    _prepare_and_execute_strict_operation(
        owner,
        live=live,
        execution=execution,
        required=projection,
    )


def _execute_prepared_foreground(
    owner: object,
    *,
    launch: _SequentialResponseConstructionProductionLaunchOwner,
    launched: _SequentialResponseConstructionProductionLaunchResult,
) -> SequentialAgentRunExecutionResult | None:
    prepared = launched.prepared
    if prepared is None:
        return None
    foreground = owner._foreground
    destination = owner._destination
    try:
        _run_local_http_response_construction_foreground(
            foreground,
            prepared_owner=prepared,
            destination=destination,
            admission=owner._foreground_admission,
        )
        execution = _claim_and_ack_local_http_foreground_outcome(
            source=owner,
            foreground=foreground,
            destination=destination,
        )
        state = "published"
    except BaseException:
        state, execution = _reconcile_local_http_response_construction_foreground(
            foreground,
            prepared_owner=prepared,
            destination=destination,
            source=owner,
        )
    if state != "published" or type(execution) is not SequentialAgentRunExecutionResult:
        return None
    cleanup = prepared._settle_after_foreground_run(
        execution=execution,
        coordinator_failed=False,
    )
    if cleanup is None:
        launch._acknowledge_foreground_execution_settled(prepared)
    else:
        if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
            raise RuntimeError(_UNAVAILABLE) from None
        launch._retain_execution_cleanup(cleanup=cleanup, delegate=prepared)
        owner._production_cleanup = cleanup
    with owner._lock:
        owner._foreground = None
        owner._foreground_admission = None
    return execution


def _prepare_and_execute_strict_operation(
    owner: object,
    *,
    live: object,
    execution: SequentialAgentRunExecutionResult,
    required: SequentialResponseConstructionRequired,
) -> None:
    operation = None
    try:
        _prepare_local_http_sequential_response_construction_operation(
            live_custody=live,
            execution=execution,
            http_release_authority=owner._release_custody,
            destination=owner._destination,
        )
        operation = owner._destination._claim_operation(source=owner)
        with owner._lock:
            owner._operation = operation
        owner._destination._acknowledge_operation(source=owner, operation=operation)
    except SequentialResponseConstructionOperationWithheld:
        owner._pending_result = _project_local_http_disclosure_withheld(required)
        owner._state = "settling"
        return
    except SequentialResponseConstructionOperationUnavailable:
        owner._pending_unknown = True
        owner._state = "settling"
        return
    except BaseException:
        try:
            retained = owner._operation
            if type(retained) is _PreparedSequentialResponseConstructionOperation:
                operation = retained
            else:
                operation = owner._destination._claim_operation(source=owner)
            with owner._lock:
                owner._operation = operation
            owner._destination._acknowledge_operation(source=owner, operation=operation)
        except BaseException:
            owner._pending_unknown = True
            owner._state = "settling"
            return
    if type(operation) is not _PreparedSequentialResponseConstructionOperation:
        owner._pending_unknown = True
        owner._state = "settling"
        return
    status = _execute_local_http_sequential_response_construction_operation(
        operation=operation,
        command_input=owner._command_input,
        release_custody=owner._release_custody,
        identity=owner._identity,
        settlement=owner._settlement,
        producer=owner._response_producer,
        now=_utc_now(),
    )
    with owner._lock:
        owner._operation = None
        owner._terminal_attempted = True
        owner._terminal_status = status
        owner._state = "settling"


def _settle_retained_local_http_operation(owner: object) -> None:
    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
    )

    if type(owner) is not ProductionSequentialHttpResponseConstructionExecutor:
        raise TypeError(_UNAVAILABLE) from None
    operation = owner._operation
    if operation is None:
        return
    if type(operation) is not _PreparedSequentialResponseConstructionOperation:
        owner._operation = None
        owner._pending_unknown = owner._terminal_status is None
        return
    try:
        status = _withhold_retained_local_http_sequential_response_construction_operation(
            operation=operation,
            command_input=owner._command_input,
            release_custody=owner._release_custody,
            identity=owner._identity,
            settlement=owner._settlement,
            producer=owner._response_producer,
            now=_utc_now(),
        )
    except BaseException:
        status = AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    owner._operation = None
    owner._terminal_attempted = True
    owner._terminal_status = status


def _utc_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__: tuple[str, ...] = ()
