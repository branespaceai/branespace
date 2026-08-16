"""Interruption-resumable local.cli terminal-result publication."""

from __future__ import annotations

from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result_contracts import (
    LocalCliSequentialResponseConstructionProductionExecutionResult,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_publication_journal import (
    _LocalCliSequentialResponseConstructionPublicationJournal,
    _mint_local_cli_publication_journal,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_result_retention import (
    _LocalCliSequentialResponseConstructionResultRetentionPublisher,
    _RuntimeFenceResultRetainedReceipt,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)

_UNAVAILABLE = "selected v2 local.cli sequential production execution is unavailable."


def _publish_retained_local_cli_terminal_result(owner: object, result: object) -> None:
    from .response_construction_production_execution import (
        LocalCliSequentialResponseConstructionProductionExecutionOwner,
    )

    if (
        type(owner) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
        or type(result) is not LocalCliSequentialResponseConstructionProductionExecutionResult
    ):
        raise TypeError(_UNAVAILABLE) from None
    owner._retain_terminal_result_publication(result)
    owner._result_destination._deposit_result(source=owner, result=result)
    owner._result_destination._publish_result(source=owner)


def _deposit_local_cli_terminal_result(
    destination: object,
    *,
    source: object,
    result: object,
) -> None:
    _require_destination(destination)
    if type(result) is not LocalCliSequentialResponseConstructionProductionExecutionResult:
        raise TypeError(_UNAVAILABLE) from None
    destination._require_thread()
    source_journal = source._terminal_result_source_journal()
    source_retained = _matches_result_journal(
        source_journal, source=source, result=result, phases={"retained"}
    )
    source_acknowledged = (
        type(source_journal) is _LocalCliSequentialResponseConstructionPublicationJournal
        and source_journal.kind == "terminal_result_ack"
        and source_journal.phase == "acknowledged"
        and source_journal.source is source
        and source_journal.value is result._claim_seal
        and source_journal.extra is destination
    )
    if not source_retained and not source_acknowledged:
        raise RuntimeError(_UNAVAILABLE) from None
    with destination._lock:
        destination._require_thread()
        retained = destination._result_publication
        if retained is None:
            if not source_retained:
                raise RuntimeError(_UNAVAILABLE) from None
            _require_result_admitted(destination, result=result)
            destination._result_publication = _mint_local_cli_publication_journal(
                kind="terminal_result",
                phase="deposited",
                source=source,
                value=result,
            )
        elif not _matches_result_journal(
            retained,
            source=source,
            result=result,
            phases={"deposited", "published", "claimed"},
        ):
            raise RuntimeError(_UNAVAILABLE) from None
    source._acknowledge_terminal_result_deposit(destination=destination)


def _require_exact_local_cli_terminal_result_deposit(
    destination: object,
    *,
    source: object,
    source_journal: object,
) -> None:
    _require_destination(destination)
    destination._require_thread()
    if (
        type(source_journal) is not _LocalCliSequentialResponseConstructionPublicationJournal
        or source_journal.kind != "terminal_result"
        or source_journal.phase != "retained"
        or source_journal.source is not source
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    with destination._lock:
        destination._require_thread()
        retained = destination._result_publication
        if not _matches_result_journal(
            retained,
            source=source,
            result=source_journal.value,
            phases={"deposited", "published", "claimed"},
        ):
            raise RuntimeError(_UNAVAILABLE) from None


def _publish_local_cli_terminal_result(destination: object, *, source: object) -> None:
    _require_destination(destination)
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        retained = destination._result_publication
        if (
            type(retained) is not _LocalCliSequentialResponseConstructionPublicationJournal
            or retained.kind != "terminal_result"
            or retained.source is not source
            or retained.phase not in {"deposited", "published", "claimed"}
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        result = retained.value
    source._require_terminal_result_deposit_ack(destination=destination, result=result)
    with destination._lock:
        destination._require_thread()
        if destination._result_publication is not retained:
            current = destination._result_publication
            if not _matches_result_journal(
                current,
                source=source,
                result=result,
                phases={"published", "claimed"},
            ):
                raise RuntimeError(_UNAVAILABLE) from None
        elif retained.phase == "deposited":
            destination._result_publication = retained._advance("published")
    _complete_local_cli_terminal_result_retention(destination)


def _resume_local_cli_terminal_result_publication(destination: object, *, source: object) -> None:
    _require_destination(destination)
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        retained = destination._result_publication
    if retained is None:
        source_journal = source._terminal_result_source_journal()
        if (
            type(source_journal) is _LocalCliSequentialResponseConstructionPublicationJournal
            and source_journal.kind == "terminal_result"
            and source_journal.phase == "retained"
            and source_journal.source is source
        ):
            _deposit_local_cli_terminal_result(
                destination,
                source=source,
                result=source_journal.value,
            )
            retained = destination._result_publication
    if (
        type(retained) is _LocalCliSequentialResponseConstructionPublicationJournal
        and retained.kind == "terminal_result"
        and retained.source is source
        and retained.phase == "deposited"
    ):
        source._acknowledge_terminal_result_deposit(destination=destination)
        _publish_local_cli_terminal_result(destination, source=source)


def _complete_local_cli_terminal_result_retention(destination: object) -> None:
    _require_destination(destination)
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        retained = destination._result_publication
        if (
            type(retained) is not _LocalCliSequentialResponseConstructionPublicationJournal
            or retained.kind != "terminal_result"
            or retained.phase not in {"published", "claimed"}
        ):
            return
        if type(destination._result_retained_receipt) is _RuntimeFenceResultRetainedReceipt:
            return
        pair = destination._result_retention_pair
        _runtime_binding, destination_binding = destination._require_runtime_fence_material()
        publisher = pair[0] if type(pair) is tuple and len(pair) == 2 and pair[1] is None else None
    if type(publisher) is not _LocalCliSequentialResponseConstructionResultRetentionPublisher:
        raise RuntimeError(_UNAVAILABLE) from None
    publisher._publish_result_retained(destination_binding=destination_binding)
    receipt = publisher._claim_receipt(destination_binding=destination_binding)
    with destination._lock:
        destination._require_thread()
        if destination._result_retained_receipt is None:
            destination._result_retained_receipt = receipt
        elif destination._result_retained_receipt is not receipt:
            raise RuntimeError(_UNAVAILABLE) from None


def _claim_local_cli_terminal_result(destination: object, *, source: object):
    _resume_local_cli_terminal_result_publication(destination, source=source)
    _complete_local_cli_terminal_result_retention(destination)
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        retained = destination._result_publication
        if (
            type(retained) is not _LocalCliSequentialResponseConstructionPublicationJournal
            or retained.kind != "terminal_result"
            or retained.source is not source
            or retained.phase not in {"published", "claimed"}
            or type(retained.value)
            is not LocalCliSequentialResponseConstructionProductionExecutionResult
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        destination._result_publication = retained._advance("claimed")
        return retained.value


def _retained_local_cli_terminal_result(destination: object):
    retained = destination._result_publication
    if (
        type(retained) is _LocalCliSequentialResponseConstructionPublicationJournal
        and retained.kind == "terminal_result"
    ):
        return retained.value
    return None


def _terminal_result_phase(destination: object) -> str | None:
    retained = destination._result_publication
    if (
        type(retained) is _LocalCliSequentialResponseConstructionPublicationJournal
        and retained.kind == "terminal_result"
    ):
        return retained.phase
    return None


def _require_result_admitted(destination: object, *, result: object) -> None:
    if result.operation is not None and result.operation is not destination._operation_value():
        raise RuntimeError(_UNAVAILABLE) from None
    if destination._state == "cleanup_required" and (
        result.state != "projected"
        or result.command_result is None
        or result.command_result.state
        is not AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN
    ):
        raise RuntimeError(_UNAVAILABLE) from None
    if destination._state not in {"bound", "cleanup_pending", "cleanup_required"}:
        raise RuntimeError(_UNAVAILABLE) from None


def _matches_result_journal(
    journal: object,
    *,
    source: object,
    result: object,
    phases: set[str],
) -> bool:
    return type(
        journal
    ) is _LocalCliSequentialResponseConstructionPublicationJournal and journal._matches(
        kind="terminal_result",
        source=source,
        value=result,
        extra=None,
        phases=phases,
    )


def _require_destination(destination: object) -> None:
    from .response_construction_local_cli_production_result import (
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
    )

    if type(destination) is not _LocalCliSequentialResponseConstructionProductionResultHandoff:
        raise TypeError(_UNAVAILABLE) from None


__all__: tuple[str, ...] = ()
