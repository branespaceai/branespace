"""Selected-v2 caller-retained foreground publication."""

from __future__ import annotations

from contextlib import suppress
from threading import get_ident
from typing import NoReturn

_JOURNAL_GUARD = object()
_JOURNAL_UNAVAILABLE = "foreground response-construction journal is unavailable."


class _SequentialResponseConstructionForegroundRunJournal:
    __slots__ = (
        "coordinator_claim",
        "coordinator_destination",
        "custody",
        "destination",
        "execution",
        "phase",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        coordinator_claim: object,
        coordinator_destination: object,
        custody: object,
        destination: object,
        execution: object,
        phase: str,
    ) -> None:
        if (
            _guard is not _JOURNAL_GUARD
            or phase not in {"bound", "started", "executed", "published", "acknowledged"}
            or (
                phase != "acknowledged"
                and (custody is None or destination is None or coordinator_destination is None)
            )
            or (
                phase in {"bound", "started"}
                and (execution is not None or coordinator_claim is not None)
            )
            or (
                phase in {"executed", "published"}
                and ((execution is None) != (coordinator_claim is None))
            )
            or (
                phase == "acknowledged"
                and any(
                    (
                        coordinator_claim,
                        coordinator_destination,
                        custody,
                        destination,
                        execution,
                    )
                )
            )
        ):
            raise TypeError(_JOURNAL_UNAVAILABLE) from None
        object.__setattr__(self, "coordinator_claim", coordinator_claim)
        object.__setattr__(self, "coordinator_destination", coordinator_destination)
        object.__setattr__(self, "custody", custody)
        object.__setattr__(self, "destination", destination)
        object.__setattr__(self, "execution", execution)
        object.__setattr__(self, "phase", phase)

    def _advance(
        self,
        phase: str,
        *,
        execution: object = None,
        coordinator_claim: object = None,
    ):
        allowed = {
            "bound": {"started", "acknowledged"},
            "started": {"executed", "acknowledged"},
            "executed": {"published", "acknowledged"},
            "published": {"acknowledged"},
        }
        if (
            phase == self.phase
            and execution is self.execution
            and coordinator_claim is self.coordinator_claim
        ):
            return self
        if phase not in allowed.get(self.phase, set()):
            raise RuntimeError(_JOURNAL_UNAVAILABLE) from None
        if phase == "acknowledged":
            return _mint_foreground_run_journal(
                coordinator_claim=None,
                coordinator_destination=None,
                custody=None,
                destination=None,
                execution=None,
                phase=phase,
            )
        return _mint_foreground_run_journal(
            coordinator_claim=coordinator_claim,
            coordinator_destination=self.coordinator_destination,
            custody=self.custody,
            destination=self.destination,
            execution=execution,
            phase=phase,
        )

    def __copy__(self) -> NoReturn:
        raise TypeError(_JOURNAL_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_JOURNAL_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_JOURNAL_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_JOURNAL_UNAVAILABLE) from None

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise AttributeError(_JOURNAL_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<foreground response-construction journal material=redacted>"


def _mint_foreground_run_journal(
    *,
    coordinator_claim: object,
    coordinator_destination: object,
    custody: object,
    destination: object,
    execution: object,
    phase: str,
) -> _SequentialResponseConstructionForegroundRunJournal:
    return _SequentialResponseConstructionForegroundRunJournal(
        _guard=_JOURNAL_GUARD,
        coordinator_claim=coordinator_claim,
        coordinator_destination=coordinator_destination,
        custody=custody,
        destination=destination,
        execution=execution,
        phase=phase,
    )


def _claim_and_ack_local_cli_foreground_outcome(*, execution_owner: object, foreground: object):
    from branespace.app.services.agents.runs.sequential.construction.production.execution import (
        LocalCliSequentialResponseConstructionProductionExecutionOwner,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(execution_owner) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
        or type(foreground) is not _SequentialAgentForegroundExecutionOwner
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    try:
        execution = execution_owner._result_destination._claim_foreground_outcome(
            source=execution_owner,
        )
    except BaseException:
        execution = execution_owner._result_destination._claim_foreground_outcome(
            source=execution_owner,
        )
    try:
        foreground._acknowledge_response_construction_outcome(
            destination=execution_owner._result_destination,
            execution=execution,
        )
    except BaseException:
        foreground._acknowledge_response_construction_outcome(
            destination=execution_owner._result_destination,
            execution=execution,
        )
    return execution


def _claim_foreground_coordinator_result(destination: object) -> tuple[object, object] | None:
    from branespace.app.services.agents.runs.sequential.construction.production.coordinator_result_handoff import (
        _claim_sequential_response_construction_coordinator_result,
        _SequentialResponseConstructionCoordinatorResultHandoff,
    )

    if type(destination) is not _SequentialResponseConstructionCoordinatorResultHandoff:
        raise TypeError(_JOURNAL_UNAVAILABLE) from None
    destination._recover_publication()
    try:
        claim = destination._claim()
    except BaseException:
        try:
            claim = destination._claim()
        except RuntimeError:
            if destination._publication_state() == "absent":
                return None
            raise RuntimeError(_JOURNAL_UNAVAILABLE) from None
    result = _claim_sequential_response_construction_coordinator_result(claim)
    return result, claim


def _acknowledge_foreground_coordinator_result(
    owner: object,
    *,
    destination: object,
    claim: object | None,
) -> None:
    if claim is None:
        acknowledge = destination._acknowledge_no_result
        values = {"destination": owner}
    else:
        acknowledge = destination._acknowledge
        values = {"claim": claim, "destination": owner}
    try:
        acknowledge(**values)
    except BaseException:
        acknowledge(**values)


def _require_foreground_coordinator_result_retained(
    owner: object,
    *,
    source: object,
    claim: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.production.coordinator_result_handoff import (
        _SequentialResponseConstructionCoordinatorResultClaim,
        _SequentialResponseConstructionCoordinatorResultHandoff,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(source) is not _SequentialResponseConstructionCoordinatorResultHandoff
        or type(claim) is not _SequentialResponseConstructionCoordinatorResultClaim
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"executed", "published"}
            or journal.coordinator_destination is not source
            or journal.coordinator_claim is not claim
            or journal.execution is not claim.result
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None


def _require_foreground_coordinator_result_absent(owner: object, *, source: object) -> None:
    from branespace.app.services.agents.runs.sequential.construction.production.coordinator_result_handoff import (
        _SequentialResponseConstructionCoordinatorResultHandoff,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(source) is not _SequentialResponseConstructionCoordinatorResultHandoff
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"bound", "executed", "published"}
            or journal.coordinator_destination is not source
            or journal.coordinator_claim is not None
            or journal.execution is not None
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None


def _bind_foreground_run_journal(
    owner: object,
    *,
    coordinator_destination: object,
    custody: object,
    destination: object,
):
    journal = owner._response_construction_run_journal
    if journal is None:
        journal = _mint_foreground_run_journal(
            coordinator_claim=None,
            coordinator_destination=coordinator_destination,
            custody=custody,
            destination=destination,
            execution=None,
            phase="bound",
        )
        owner._response_construction_run_journal = journal
        return journal
    if (
        type(journal) is not _SequentialResponseConstructionForegroundRunJournal
        or journal.phase == "acknowledged"
        or journal.coordinator_destination is not coordinator_destination
        or journal.custody is not custody
        or journal.destination is not destination
    ):
        raise RuntimeError(_JOURNAL_UNAVAILABLE) from None
    return journal


def _complete_foreground_coordinator_publication(
    owner: object,
    *,
    custody: object,
    destination: object,
) -> object | None:
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"started", "executed", "published"}
            or journal.custody is not custody
            or journal.destination is not destination
        ):
            raise RuntimeError(_JOURNAL_UNAVAILABLE) from None
        coordinator_destination = journal.coordinator_destination
        phase = journal.phase
    if phase == "started":
        retained = _claim_foreground_coordinator_result(coordinator_destination)
        execution, claim = (None, None) if retained is None else retained
        owner._response_construction_thread_guard.require_current()
        with owner._lock:
            owner._response_construction_thread_guard.require_current()
            journal = owner._response_construction_run_journal
            if (
                type(journal) is not _SequentialResponseConstructionForegroundRunJournal
                or journal.phase != "started"
                or journal.coordinator_destination is not coordinator_destination
                or journal.custody is not custody
                or journal.destination is not destination
            ):
                raise RuntimeError(_JOURNAL_UNAVAILABLE) from None
            journal = journal._advance(
                "executed",
                execution=execution,
                coordinator_claim=claim,
            )
            owner._response_construction_run_journal = journal
            owner._response_construction_execution = execution
    else:
        execution = journal.execution
        claim = journal.coordinator_claim
    _acknowledge_foreground_coordinator_result(
        owner,
        destination=coordinator_destination,
        claim=claim,
    )
    return execution


def _acknowledge_foreground_response_construction_outcome(
    owner: object,
    *,
    destination: object,
    execution: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    destination._require_foreground_outcome_claimed(
        foreground=owner,
        execution=execution,
    )
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = owner._response_construction_run_journal
        if (
            type(journal) is _SequentialResponseConstructionForegroundRunJournal
            and journal.phase == "acknowledged"
            and owner._response_construction_settlement_kind == "outcome"
            and owner._response_construction_settlement_destination_id == id(destination)
            and owner._response_construction_settlement_execution_id == id(execution)
        ):
            owner._coordinator = None
            owner._response_construction_coordinator_result_destination = None
            owner._response_construction_live_cancellation_slot = None
            owner._response_construction_custody = None
            owner._response_construction_destination = None
            owner._response_construction_execution = None
            return
        if (
            get_ident() != owner._owner_thread_id
            or type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"executed", "published"}
            or destination is not journal.destination
            or execution is not journal.execution
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._response_construction_run_journal = journal._advance("acknowledged")
        owner._response_construction_published = True
        owner._response_construction_settlement_kind = "outcome"
        owner._response_construction_settlement_destination_id = id(destination)
        owner._response_construction_settlement_execution_id = id(execution)
        owner._coordinator = None
        owner._response_construction_coordinator_result_destination = None
        owner._response_construction_live_cancellation_slot = None
        owner._response_construction_custody = None
        owner._response_construction_destination = None
        owner._response_construction_execution = None


def _acknowledge_foreground_response_construction_cleanup(
    owner: object,
    *,
    destination: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff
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
            and owner._response_construction_settlement_kind == "cleanup"
            and owner._response_construction_settlement_destination_id == id(destination)
        ):
            owner._coordinator = None
            owner._response_construction_coordinator_result_destination = None
            owner._response_construction_live_cancellation_slot = None
            owner._response_construction_custody = None
            owner._response_construction_destination = None
            owner._response_construction_execution = None
            return
        if (
            get_ident() != owner._owner_thread_id
            or type(journal) is not _SequentialResponseConstructionForegroundRunJournal
            or journal.phase not in {"bound", "started", "executed", "published"}
            or destination is not journal.destination
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator_destination = journal.coordinator_destination
        if journal.execution is not None or journal.coordinator_claim is not None:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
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
            or destination is not journal.destination
            or journal.coordinator_destination is not coordinator_destination
            or journal.execution is not None
            or journal.coordinator_claim is not None
        ):
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        owner._response_construction_run_journal = journal._advance("acknowledged")
        owner._response_construction_settlement_kind = "cleanup"
        owner._response_construction_settlement_destination_id = id(destination)
        owner._response_construction_settlement_execution_id = None
        owner._coordinator = None
        owner._response_construction_coordinator_result_destination = None
        owner._response_construction_live_cancellation_slot = None
        owner._response_construction_custody = None
        owner._response_construction_destination = None
        owner._response_construction_execution = None


def _run_foreground_response_construction_attempt(
    owner: object,
    *,
    prepared_owner: object,
    destination: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _SequentialResponseConstructionPreparedExecutionOwner,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(prepared_owner) is not _SequentialResponseConstructionPreparedExecutionOwner
        or type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff
    ):
        raise TypeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        if get_ident() != owner._owner_thread_id:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        journal = owner._response_construction_run_journal
        if type(journal) is _SequentialResponseConstructionForegroundRunJournal and (
            journal.phase == "acknowledged"
        ):
            kind = owner._response_construction_settlement_kind
            execution = owner._response_construction_execution
            if kind == "outcome":
                return "published", execution
            if kind == "cleanup":
                return ("started" if owner._response_construction_started else "not_started"), None
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    destination._require_foreground_destination(foreground=owner)
    custody = prepared_owner._claim_for_foreground_run()
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        if get_ident() != owner._owner_thread_id:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator = owner._coordinator
        retained_journal = owner._response_construction_run_journal
        journal_retained = (
            type(retained_journal) is _SequentialResponseConstructionForegroundRunJournal
        )
        if journal_retained:
            coordinator_destination = retained_journal.coordinator_destination
        else:
            coordinator_destination = owner._response_construction_coordinator_result_destination
    if not journal_retained:
        coordinator_destination._bind(source=owner, coordinator=coordinator, custody=custody)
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
        execution = journal.execution
        owner._claimed = True
        owner._response_construction_custody = custody
        owner._response_construction_destination = destination
        owner._response_construction_started = journal.phase != "bound"
        owner._response_construction_execution = execution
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
    try:
        destination._deposit_foreground_outcome(
            foreground=owner,
            execution=execution,
            failed=execution is None,
        )
        destination._publish_foreground_outcome(foreground=owner)
    except BaseException:
        try:
            destination._deposit_foreground_outcome(
                foreground=owner,
                execution=execution,
                failed=execution is None,
            )
            destination._publish_foreground_outcome(foreground=owner)
        except BaseException:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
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


def _reconcile_foreground_response_construction_cleanup(
    owner: object,
    *,
    prepared_owner: object,
    destination: object,
    source: object,
) -> tuple[str, object | None]:
    from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _SequentialResponseConstructionPreparedExecutionOwner,
    )
    from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
        _FOREGROUND_EXECUTION_UNAVAILABLE,
        _SequentialAgentForegroundExecutionOwner,
    )

    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(prepared_owner) is not _SequentialResponseConstructionPreparedExecutionOwner
        or type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff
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
        ):
            kind = owner._response_construction_settlement_kind
            started = owner._response_construction_started
        else:
            kind = None
            started = False
    if kind == "outcome":
        execution = _claim_and_ack_local_cli_foreground_outcome(
            execution_owner=source,
            foreground=owner,
        )
        return "published", execution
    if kind == "cleanup":
        return ("started" if started else "not_started"), None
    if kind is not None:
        raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    custody = prepared_owner._claim_for_foreground_run()
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        if get_ident() != owner._owner_thread_id:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
        coordinator = owner._coordinator
        retained_journal = owner._response_construction_run_journal
        journal_retained = (
            type(retained_journal) is _SequentialResponseConstructionForegroundRunJournal
        )
        if journal_retained:
            coordinator_destination = retained_journal.coordinator_destination
        else:
            coordinator_destination = owner._response_construction_coordinator_result_destination
    if not journal_retained:
        coordinator_destination._bind(source=owner, coordinator=coordinator, custody=custody)
    owner._response_construction_thread_guard.require_current()
    with owner._lock:
        owner._response_construction_thread_guard.require_current()
        journal = _bind_foreground_run_journal(
            owner,
            coordinator_destination=coordinator_destination,
            custody=custody,
            destination=destination,
        )
        started = journal.phase in {"started", "executed", "published"}
        published = journal.phase == "published"
        execution = journal.execution
        owner._claimed = True
        owner._response_construction_custody = custody
        owner._response_construction_destination = destination
        owner._response_construction_started = owner._response_construction_started or started
        owner._response_construction_published = published
        owner._response_construction_execution = execution
    if journal.phase in {"started", "executed", "published"}:
        execution = _complete_foreground_coordinator_publication(
            owner,
            custody=custody,
            destination=destination,
        )
        started = True
    if started:
        try:
            destination._deposit_foreground_outcome(
                foreground=owner,
                execution=execution,
                failed=execution is None,
            )
            destination._publish_foreground_outcome(foreground=owner)
        except BaseException:
            if published:
                raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    try:
        execution = _claim_and_ack_local_cli_foreground_outcome(
            execution_owner=source,
            foreground=owner,
        )
    except RuntimeError:
        if published:
            raise RuntimeError(_FOREGROUND_EXECUTION_UNAVAILABLE) from None
    else:
        return "published", execution
    return ("started" if started else "not_started"), None


__all__: tuple[str, ...] = ()
