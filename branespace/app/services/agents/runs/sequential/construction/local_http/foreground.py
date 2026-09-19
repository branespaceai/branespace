"""Separately admitted selected-v2 local.http foreground execution."""

from __future__ import annotations

from contextlib import suppress
from threading import get_ident

from branespace.app.services.agents.runs.sequential.construction.local_cli.publication.foreground_handoff import (
    _acknowledge_foreground_coordinator_result,
    _bind_foreground_run_journal,
    _complete_foreground_coordinator_publication,
    _SequentialResponseConstructionForegroundRunJournal,
)
from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
    _SequentialResponseConstructionPreparedExecutionOwner,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _FOREGROUND_EXECUTION_UNAVAILABLE,
    _SequentialAgentForegroundExecutionOwner,
)

from .destination import (
    _LocalHttpSequentialResponseConstructionDestination,
    _LocalHttpSequentialResponseConstructionForegroundAdmission,
    _require_exact_local_http_foreground_admission,
)


def _run_local_http_response_construction_foreground(
    owner: _SequentialAgentForegroundExecutionOwner,
    *,
    prepared_owner: _SequentialResponseConstructionPreparedExecutionOwner,
    destination: _LocalHttpSequentialResponseConstructionDestination,
    admission: _LocalHttpSequentialResponseConstructionForegroundAdmission,
) -> None:
    """Run one exact HTTP-configured ADR-123 coordinator into a retained journal."""

    _require_run_inputs(
        owner,
        prepared_owner=prepared_owner,
        destination=destination,
        admission=admission,
    )
    custody = prepared_owner._claim_for_foreground_run()
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        coordinator = owner._coordinator
        retained = owner._response_construction_run_journal
        journal_retained = type(retained) is _SequentialResponseConstructionForegroundRunJournal
        coordinator_destination = (
            retained.coordinator_destination
            if journal_retained
            else owner._response_construction_coordinator_result_destination
        )
    if not journal_retained:
        coordinator_destination._bind_local_http(
            source=owner,
            coordinator=coordinator,
            custody=custody,
            admission=admission,
        )
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = _bind_foreground_run_journal(
            owner,
            coordinator_destination=coordinator_destination,
            custody=custody,
            destination=destination,
        )
        if journal.phase == "bound":
            journal = journal._advance("started")
            owner._response_construction_run_journal = journal
            run_required = True
        elif journal.phase in {"started", "executed", "published"}:
            run_required = False
        else:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._claimed = True
        owner._response_construction_custody = custody
        owner._response_construction_destination = destination
        owner._response_construction_started = True
        owner._response_construction_execution = journal.execution
    if run_required:
        with suppress(BaseException):
            owner._run_exact_response_construction_coordinator(
                coordinator=coordinator,
                custody=custody,
                destination=coordinator_destination,
            )
    execution = _complete_foreground_coordinator_publication(
        owner,
        custody=custody,
        destination=destination,
    )
    _publish_foreground(destination, foreground=owner, execution=execution)
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"executed", "published"}
            or journal.destination is not destination
            or journal.execution is not execution
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        if journal.phase == "executed":
            owner._response_construction_run_journal = journal._advance(
                "published",
                execution=execution,
                coordinator_claim=journal.coordinator_claim,
            )
        owner._response_construction_published = True


def _claim_and_ack_local_http_foreground_outcome(
    *,
    source: object,
    foreground: _SequentialAgentForegroundExecutionOwner,
    destination: _LocalHttpSequentialResponseConstructionDestination,
):
    execution = destination._claim_foreground_outcome(source=source)
    destination._require_foreground_outcome_claimed(
        foreground=foreground,
        execution=execution,
    )
    _retain_local_http_foreground_execution(
        source,
        foreground=foreground,
        destination=destination,
        execution=execution,
    )
    foreground._response_construction_thread_guard.require_current()
    with foreground._lock:
        foreground._response_construction_thread_guard.require_current()
        journal = foreground._response_construction_run_journal
        if (
            type(journal) is _SequentialResponseConstructionForegroundRunJournal
            and journal.phase == "acknowledged"
            and foreground._response_construction_settlement_kind == "local_http_outcome"
            and foreground._response_construction_settlement_destination_id == id(destination)
            and foreground._response_construction_settlement_execution_id == id(execution)
        ):
            _scrub_local_http_foreground_aliases(foreground)
            destination._acknowledge_foreground_outcome(
                source=source,
                foreground=foreground,
                execution=execution,
            )
            return execution
        if (
            get_ident() != foreground._owner_thread_id
            or type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"executed", "published"}
            or journal.destination is not destination
            or journal.execution is not execution
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        foreground._response_construction_run_journal = journal._advance("acknowledged")
        foreground._response_construction_published = True
        foreground._response_construction_settlement_kind = "local_http_outcome"
        foreground._response_construction_settlement_destination_id = id(destination)
        foreground._response_construction_settlement_execution_id = id(execution)
        foreground._coordinator = None
        foreground._response_construction_coordinator_result_destination = None
        foreground._response_construction_live_cancellation_slot = None
        foreground._response_construction_custody = None
        foreground._response_construction_destination = None
        foreground._response_construction_execution = None
    destination._acknowledge_foreground_outcome(
        source=source,
        foreground=foreground,
        execution=execution,
    )
    return execution


def _reconcile_local_http_response_construction_foreground(
    owner: _SequentialAgentForegroundExecutionOwner,
    *,
    prepared_owner: _SequentialResponseConstructionPreparedExecutionOwner,
    destination: _LocalHttpSequentialResponseConstructionDestination,
    source: object,
) -> tuple[str, object | None]:
    """Recover a claim-return/publication interruption without rerunning work."""

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(prepared_owner) is not _SequentialResponseConstructionPreparedExecutionOwner
        or type(destination) is not _LocalHttpSequentialResponseConstructionDestination
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    destination._require_foreground_destination(foreground=owner)
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is _SequentialResponseConstructionForegroundRunJournal
            and journal.phase == "acknowledged"
            and owner._response_construction_settlement_kind == "local_http_outcome"
        ):
            _scrub_local_http_foreground_aliases(owner)
            execution = _retained_local_http_foreground_execution(
                source,
                foreground=owner,
                destination=destination,
            )
            return "published", execution
        if type(journal) is not _SequentialResponseConstructionForegroundRunJournal:
            return "not_started", None
        started = journal.phase in {"started", "executed", "published"}
        custody = journal.custody
    if started:
        execution = _complete_foreground_coordinator_publication(
            owner,
            custody=custody,
            destination=destination,
        )
        _publish_foreground(destination, foreground=owner, execution=execution)
        _mark_foreground_published(owner, destination=destination, execution=execution)
        execution = _claim_and_ack_local_http_foreground_outcome(
            source=source,
            foreground=owner,
            destination=destination,
        )
        return "published", execution
    return "not_started", None


def _acknowledge_local_http_foreground_cleanup(
    owner: _SequentialAgentForegroundExecutionOwner,
    *,
    destination: _LocalHttpSequentialResponseConstructionDestination,
) -> None:
    destination._require_foreground_destination(foreground=owner)
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is _SequentialResponseConstructionForegroundRunJournal
            and journal.phase == "acknowledged"
            and owner._response_construction_settlement_kind == "local_http_cleanup"
            and owner._response_construction_settlement_destination_id == id(destination)
        ):
            _scrub_local_http_foreground_aliases(owner)
            return
        if (
            get_ident() != owner._owner_thread_id
            or type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"bound", "started", "executed", "published"}
            or journal.destination is not destination
            or journal.execution is not None
            or journal.coordinator_claim is not None
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator_destination = journal.coordinator_destination
    _acknowledge_foreground_coordinator_result(
        owner,
        destination=coordinator_destination,
        claim=None,
    )
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"bound", "executed", "published"}
            or journal.destination is not destination
            or journal.coordinator_destination is not coordinator_destination
            or journal.execution is not None
            or journal.coordinator_claim is not None
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._response_construction_run_journal = journal._advance("acknowledged")
        owner._response_construction_settlement_kind = "local_http_cleanup"
        owner._response_construction_settlement_destination_id = id(destination)
        owner._response_construction_settlement_execution_id = None
        owner._coordinator = None
        owner._response_construction_coordinator_result_destination = None
        owner._response_construction_live_cancellation_slot = None
        owner._response_construction_custody = None
        owner._response_construction_destination = None
        owner._response_construction_execution = None


def _close_local_http_foreground_before_run(
    owner: _SequentialAgentForegroundExecutionOwner,
    *,
    destination: _LocalHttpSequentialResponseConstructionDestination,
    admission: _LocalHttpSequentialResponseConstructionForegroundAdmission,
) -> None:
    """Retryably close the exact HTTP slot/hooks before the coordinator starts."""

    _require_terminal_local_http_admission(
        owner,
        destination=destination,
        admission=admission,
    )
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        if (
            owner._response_construction_settlement_kind == "local_http_prelaunch_closed"
            and owner._response_construction_settlement_destination_id == id(destination)
        ):
            _scrub_local_http_foreground_aliases(owner)
            return
    _require_exact_local_http_foreground_admission(owner, admission=admission)
    destination._require_foreground_destination(foreground=owner)
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        kind = owner._response_construction_settlement_kind
        if kind == "local_http_prelaunch_closed":
            return
        if kind not in {None, "local_http_prelaunch_closing"} or (
            owner._response_construction_started
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator = owner._coordinator
        if coordinator is None:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        slot = coordinator._live_control_slot
        hooks = coordinator._http_hooks
        if slot is None or hooks is None:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._response_construction_settlement_kind = "local_http_prelaunch_closing"
    slot._close_from_owner()
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        if (
            owner._coordinator is not coordinator
            or owner._response_construction_settlement_kind != "local_http_prelaunch_closing"
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._claimed = True
        owner._coordinator = None
        owner._response_construction_coordinator_result_destination = None
        owner._response_construction_live_cancellation_slot = None
        owner._response_construction_custody = None
        owner._response_construction_destination = None
        owner._response_construction_execution = None
        owner._response_construction_settlement_kind = "local_http_prelaunch_closed"
        owner._response_construction_settlement_destination_id = id(destination)
        owner._response_construction_settlement_execution_id = None


def _require_terminal_local_http_admission(
    owner: object,
    *,
    destination: object,
    admission: object,
) -> None:
    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(destination) is not _LocalHttpSequentialResponseConstructionDestination
        or type(admission) is not _LocalHttpSequentialResponseConstructionForegroundAdmission
        or admission.foreground is not owner
        or admission.destination is not destination
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        if (
            destination._state != "bound"
            or destination._foreground is not owner
            or destination._admission_seal is not admission.seal
            or get_ident() != owner._owner_thread_id
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None


def _scrub_local_http_foreground_aliases(
    owner: _SequentialAgentForegroundExecutionOwner,
) -> None:
    """Finish terminal alias scrubbing after an interrupted owner ACK."""

    owner._coordinator = None
    owner._response_construction_coordinator_result_destination = None
    owner._response_construction_live_cancellation_slot = None
    owner._response_construction_custody = None
    owner._response_construction_destination = None
    owner._response_construction_execution = None


def _retain_local_http_foreground_execution(
    source: object,
    *,
    foreground: object,
    destination: object,
    execution: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
        SequentialAgentRunExecutionResult,
    )

    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
    )

    if (
        type(source) is not ProductionSequentialHttpResponseConstructionExecutor
        or type(foreground) is not _SequentialAgentForegroundExecutionOwner
        or type(destination) is not _LocalHttpSequentialResponseConstructionDestination
        or type(execution) is not SequentialAgentRunExecutionResult
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    with source._lock:
        source._thread_guard.require_current()
        if (
            source._destination is not destination
            or source._foreground is not foreground
            or (source._execution is not None and source._execution is not execution)
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        source._execution = execution


def _retained_local_http_foreground_execution(
    source: object,
    *,
    foreground: object,
    destination: object,
):
    from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
        SequentialAgentRunExecutionResult,
    )

    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
    )

    if type(source) is not ProductionSequentialHttpResponseConstructionExecutor:
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    with source._lock:
        source._thread_guard.require_current()
        execution = source._execution
        if (
            source._destination is not destination
            or source._foreground is not foreground
            or type(execution) is not SequentialAgentRunExecutionResult
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        return execution


def _require_run_inputs(
    owner: object,
    *,
    prepared_owner: object,
    destination: object,
    admission: object,
) -> None:
    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(prepared_owner) is not _SequentialResponseConstructionPreparedExecutionOwner
        or type(destination) is not _LocalHttpSequentialResponseConstructionDestination
        or type(admission) is not _LocalHttpSequentialResponseConstructionForegroundAdmission
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    _require_exact_local_http_foreground_admission(owner, admission=admission)
    destination._require_foreground_destination(foreground=owner)


def _publish_foreground(destination: object, *, foreground: object, execution: object) -> None:
    failed = False
    try:
        destination._deposit_foreground_outcome(
            foreground=foreground,
            execution=execution,
            failed=execution is None,
        )
        destination._publish_foreground_outcome(foreground=foreground)
    except BaseException:
        failed = True
    if failed:
        destination._deposit_foreground_outcome(
            foreground=foreground,
            execution=execution,
            failed=execution is None,
        )
        destination._publish_foreground_outcome(foreground=foreground)


def _mark_foreground_published(owner: object, *, destination: object, execution: object) -> None:
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"executed", "published"}
            or journal.destination is not destination
            or journal.execution is not execution
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        if journal.phase == "executed":
            owner._response_construction_run_journal = journal._advance(
                "published",
                execution=execution,
                coordinator_claim=journal.coordinator_claim,
            )
        owner._response_construction_published = True


__all__: tuple[str, ...] = ()
