"""Exact selected-v2 worker launch and post-terminal construction handoff."""

from __future__ import annotations

from contextlib import suppress
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _SequentialAgentForegroundExecutionOwner,
)
from branespace.app.services.agent_runs.sequential.production_execution_preparation import (
    _launch_and_prepare_sequential_response_construction_execution,
)
from branespace.app.services.agent_runs.sequential.response_construction_command_projection import (
    SequentialResponseConstructionRequired,
    project_sequential_response_construction_execution_result,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_foreground_handoff import (
    _claim_and_ack_local_cli_foreground_outcome,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_initialized_publication import (  # noqa: F401
    _claim_initialized_local_cli_sequential_response_construction_production_execution,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_cleanup import (
    _open_local_cli_response_construction_cleanup,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result import (
    LocalCliSequentialResponseConstructionProductionExecutionResult,
    _open_local_cli_response_construction_result_handoff,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result_contracts import (
    _construction_ready_local_cli_response_construction_result,
    _projected_local_cli_response_construction_result,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_projection import (
    _cleanup_outcome_unknown,
    _execution_result_from_launch,
    _mark_resource_quarantined,
    _preconstruction_outcome_unknown,
    _withheld_after_strict_success,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_publication_journal import (
    _LocalCliSequentialResponseConstructionPublicationJournal,
    _mint_local_cli_publication_journal,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_terminal_publication import (
    _publish_retained_local_cli_terminal_result,
)
from branespace.app.services.agent_runs.sequential.response_construction_operation import (
    SequentialResponseConstructionOperationUnavailable,
    SequentialResponseConstructionOperationWithheld,
    _prepare_sequential_response_construction_operation,
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
    _SequentialResponseConstructionProductionCleanupCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_owner import (
    _open_sequential_response_construction_production_launch_owner,
    _SequentialResponseConstructionProductionLaunchOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
)

_OWNER_GUARD = object()
_PRODUCTION_EXECUTION_UNAVAILABLE = (
    "selected v2 local.cli sequential production execution is unavailable."
)


class LocalCliSequentialResponseConstructionProductionExecutionOwner:
    """One-use creator-thread owner for an exact local.cli consumed-v2 Run."""

    __slots__ = (
        "_claimed",
        "_initialized_live_publication",
        "_launch_destination",
        "_lock",
        "_thread_guard",
        "_result_ack_seal",
        "_result_destination",
        "_state",
        "_terminal_result_publication",
    )

    def __init__(
        self,
        *,
        _guard: object,
    ) -> None:
        if _guard is not _OWNER_GUARD:
            del _guard
            raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
        self._initialized_live_publication = None
        self._launch_destination = _open_sequential_response_construction_production_launch_owner()
        self._result_destination = _open_local_cli_response_construction_result_handoff()
        self._result_ack_seal = object()
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._claimed = False
        self._state = "new"
        self._terminal_result_publication = None

    def _deposit_initialized_live(
        self,
        custody: SequentialRunResponseConstructionConsumedLiveCustody,
    ) -> None:
        if type(custody) is not SequentialRunResponseConstructionConsumedLiveCustody:
            raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            publication = self._initialized_live_publication
            if publication is None and self._state == "new":
                self._initialized_live_publication = _mint_local_cli_publication_journal(
                    kind="initialized_live",
                    phase="deposited",
                    source=self,
                    value=custody,
                )
                return
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="initialized_live",
                    source=self,
                    value=custody,
                    extra=None,
                    phases={"deposited", "published", "claimed"},
                )
            ):
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def _publish_initialized_live(self) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            publication = self._initialized_live_publication
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "initialized_live"
                or publication.source is not self
                or publication.phase not in {"deposited", "published"}
            ):
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
            if publication.phase == "deposited":
                self._initialized_live_publication = publication._advance("published")

    def _published_initialized_live(
        self,
    ) -> SequentialRunResponseConstructionConsumedLiveCustody | None:
        self._require_owner_thread()
        try:
            self._publish_initialized_live()
        except RuntimeError:
            return None
        with self._lock:
            self._require_owner_thread()
            publication = self._initialized_live_publication
            live = publication.value
            return (
                live if type(live) is SequentialRunResponseConstructionConsumedLiveCustody else None
            )

    def _acknowledge_launch_destination(
        self,
        destination: _SequentialResponseConstructionProductionLaunchOwner,
    ) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            if destination is not self._launch_destination:
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
            if self._state == "launch_transferred":
                self._initialized_live_publication = None
                return
            if self._state != "executing":
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
            self._state = "launch_transferred"
            self._initialized_live_publication = None

    def _claim_for_execution(self):
        claimed = _owner_claim_attempt(self)
        del self
        if claimed is None:
            raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
        return claimed

    def _bind_terminal_destination(
        self,
        *,
        foreground: _SequentialAgentForegroundExecutionOwner,
        gates: ComputerExecutionProcessGates,
    ) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            publication = self._initialized_live_publication
            if (
                self._state not in {"new", "executing"}
                or type(publication)
                is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "initialized_live"
                or publication.phase not in {"published", "claimed"}
                or type(publication.value)
                is not SequentialRunResponseConstructionConsumedLiveCustody
            ):
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
            live = publication.value
        self._result_destination._bind(
            source=self,
            live=live,
            foreground=foreground,
            gates=gates,
        )

    def _bind_local_cli_runtime_fence(self, *, binding: object) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            if self._state != "new":
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
        self._result_destination._bind_runtime_fence(runtime_binding=binding)

    def _preproduction_result_destination(self):
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            if self._state != "new":
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
            return self._result_destination

    def _runtime_fence_destination_binding(self):
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
        return self._result_destination._runtime_fence_destination_binding()

    def _claim_runtime_fence_result_retained_receipt(self):
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
        return self._result_destination._claim_runtime_fence_result_retained_receipt()

    def _settle_cleanup_after_local_cli_runtime_fence(self, *, evidence: object) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
        self._result_destination._settle_cleanup_after_runtime_fence(
            source=self,
            evidence=evidence,
        )

    def _require_owner_thread(self) -> None:
        self._thread_guard.require_current()

    def _claim_terminal_result(
        self,
    ) -> LocalCliSequentialResponseConstructionProductionExecutionResult:
        self._require_owner_thread()
        return self._result_destination._claim_result(source=self)

    def _retain_terminal_result_publication(
        self,
        result: LocalCliSequentialResponseConstructionProductionExecutionResult,
    ) -> None:
        if type(result) is not LocalCliSequentialResponseConstructionProductionExecutionResult:
            raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            publication = self._terminal_result_publication
            if publication is None:
                self._terminal_result_publication = _mint_local_cli_publication_journal(
                    kind="terminal_result",
                    phase="retained",
                    source=self,
                    value=result,
                )
                return
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.source is not self
                or publication.kind not in {"terminal_result", "terminal_result_ack"}
                or (publication.kind == "terminal_result" and publication.value is not result)
                or (
                    publication.kind == "terminal_result_ack"
                    and publication.value is not result._claim_seal
                )
            ):
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def _terminal_result_source_journal(self):
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            return self._terminal_result_publication

    def _acknowledge_terminal_result_deposit(self, *, destination: object) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            publication = self._terminal_result_publication
            if (
                type(publication) is _LocalCliSequentialResponseConstructionPublicationJournal
                and publication.kind == "terminal_result_ack"
                and publication.source is self
                and publication.extra is destination
            ):
                return
        destination._require_exact_terminal_result_deposit(
            source=self,
            source_journal=publication,
        )
        with self._lock:
            self._require_owner_thread()
            if self._terminal_result_publication is not publication:
                retained = self._terminal_result_publication
                if (
                    type(retained) is _LocalCliSequentialResponseConstructionPublicationJournal
                    and retained.kind == "terminal_result_ack"
                    and retained.source is self
                    and retained.extra is destination
                ):
                    return
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
            self._terminal_result_publication = _mint_local_cli_publication_journal(
                kind="terminal_result_ack",
                phase="acknowledged",
                source=self,
                value=publication.value._claim_seal,
                extra=destination,
            )

    def _require_terminal_result_deposit_ack(
        self,
        *,
        destination: object,
        result: object,
    ) -> None:
        self._require_owner_thread()
        with self._lock:
            self._require_owner_thread()
            publication = self._terminal_result_publication
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "terminal_result_ack"
                or publication.source is not self
                or publication.value is not getattr(result, "_claim_seal", None)
                or publication.extra is not destination
            ):
                raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def _terminal_publication_state(self) -> str:
        self._require_owner_thread()
        return self._result_destination._terminal_publication_state(source=self)

    def _acknowledge_terminal_result(
        self,
        result: LocalCliSequentialResponseConstructionProductionExecutionResult,
    ) -> None:
        self._require_owner_thread()
        self._result_destination._acknowledge_result(source=self, result=result)

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.cli sequential production execution owner>"


def _open_local_cli_sequential_response_construction_production_execution_owner() -> (
    LocalCliSequentialResponseConstructionProductionExecutionOwner
):
    return LocalCliSequentialResponseConstructionProductionExecutionOwner(
        _guard=_OWNER_GUARD,
    )


def _owner_claim_attempt(
    owner: object,
) -> (
    tuple[
        SequentialRunResponseConstructionConsumedLiveCustody,
        _SequentialResponseConstructionProductionLaunchOwner,
    ]
    | None
):
    try:
        if type(owner) is not LocalCliSequentialResponseConstructionProductionExecutionOwner:
            return None
        owner._require_owner_thread()
        with owner._lock:
            owner._require_owner_thread()
            publication = owner._initialized_live_publication
            launch_destination = owner._launch_destination
            if (
                type(publication) is not _LocalCliSequentialResponseConstructionPublicationJournal
                or publication.kind != "initialized_live"
                or publication.source is not owner
                or publication.phase not in {"published", "claimed"}
                or type(publication.value)
                is not SequentialRunResponseConstructionConsumedLiveCustody
            ):
                return None
            if publication.phase == "published":
                publication = publication._advance("claimed")
                owner._initialized_live_publication = publication
            if owner._state == "new":
                owner._claimed = True
                owner._state = "executing"
            elif owner._state != "executing" or not owner._claimed:
                return None
            return publication.value, launch_destination
    except Exception:
        return None


def _execute_local_cli_sequential_response_construction_production_owner(
    *,
    owner: LocalCliSequentialResponseConstructionProductionExecutionOwner,
    foreground: _SequentialAgentForegroundExecutionOwner,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: object,
) -> None:
    """Consume one local.cli owner into an exact projection or operation."""

    if (
        type(owner) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
        or type(foreground) is not _SequentialAgentForegroundExecutionOwner
        or type(computer_process_gates) is not ComputerExecutionProcessGates
        or not callable(getattr(event_reader, "get_event", None))
        or not callable(getattr(event_reader, "list_events_by_type", None))
    ):
        raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
    owner._bind_terminal_destination(
        foreground=foreground,
        gates=computer_process_gates,
    )
    foreground, computer_process_gates = owner._result_destination._bound_inputs(
        source=owner,
    )
    claimed = None
    with suppress(Exception):
        claimed = owner._claim_for_execution()
    if claimed is None:
        raise RuntimeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
    custody, launch_owner = claimed
    _execute_claimed_local_cli_sequential_response_construction_production_owner(
        execution_owner=owner,
        custody=custody,
        launch_owner=launch_owner,
        foreground=foreground,
        computer_process_gates=computer_process_gates,
        event_reader=event_reader,
    )


def _execute_claimed_local_cli_sequential_response_construction_production_owner(
    *,
    execution_owner: LocalCliSequentialResponseConstructionProductionExecutionOwner,
    custody: SequentialRunResponseConstructionConsumedLiveCustody,
    launch_owner: _SequentialResponseConstructionProductionLaunchOwner,
    foreground: _SequentialAgentForegroundExecutionOwner,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: object,
) -> None:
    if (
        type(execution_owner) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
        or type(custody) is not SequentialRunResponseConstructionConsumedLiveCustody
        or type(launch_owner) is not _SequentialResponseConstructionProductionLaunchOwner
        or type(foreground) is not _SequentialAgentForegroundExecutionOwner
        or type(computer_process_gates) is not ComputerExecutionProcessGates
        or not callable(getattr(event_reader, "get_event", None))
        or not callable(getattr(event_reader, "list_events_by_type", None))
    ):
        raise TypeError(_PRODUCTION_EXECUTION_UNAVAILABLE) from None
    live = custody
    launch = session = memory = None
    challenge = app_home = execution = launched = None
    production_cleanup = None
    try:
        custody._claim_for_worker_launch(destination=launch_owner)
        launch_owner._claim_for_preparation()
        execution_owner._acknowledge_launch_destination(launch_owner)
        launch, session, memory = launch_owner._preparation_inputs()
        live = launch_owner._live_custody()
        custody = None
        challenge = launch.consumed_challenge
        app_home = launch.app_home
        job_id = session.job.id
        run_id = session.run.id
        _launch_and_prepare_sequential_response_construction_execution(
            destination=launch_owner,
            computer_process_gates=computer_process_gates,
            event_reader=event_reader,
        )
        del launch, session, memory
        launched = launch_owner._claim_preparation_result()
        if launched.state == "prepared" and launched.prepared is not None:
            prepared = launched.prepared
            try:
                foreground._run_for_response_construction(
                    prepared,
                    destination=execution_owner._result_destination,
                )
                execution = _claim_and_ack_local_cli_foreground_outcome(
                    execution_owner=execution_owner,
                    foreground=foreground,
                )
            except BaseException:
                foreground_state, execution = foreground._reconcile_response_construction_cleanup(
                    prepared_owner=prepared,
                    destination=execution_owner._result_destination,
                    source=execution_owner,
                )
                if foreground_state != "published":
                    raise
            if execution is None:
                foreground = None
                production_cleanup = prepared._settle_after_foreground_run(
                    execution=None,
                    coordinator_failed=True,
                )
                if production_cleanup is not None:
                    launch_owner._retain_execution_cleanup(
                        cleanup=production_cleanup,
                        delegate=prepared,
                    )
                _cleanup_required(
                    execution_owner=execution_owner,
                    live=live,
                    production=production_cleanup,
                    foreground=None,
                    launch=launch_owner,
                )
                return
            foreground = None
            production_cleanup = prepared._settle_after_foreground_run(
                execution=execution,
                coordinator_failed=False,
            )
            if production_cleanup is not None:
                launch_owner._retain_execution_cleanup(
                    cleanup=production_cleanup,
                    delegate=prepared,
                )
                _cleanup_required(
                    execution_owner=execution_owner,
                    live=live,
                    production=production_cleanup,
                    foreground=None,
                    launch=launch_owner,
                )
                return
            launch_owner._acknowledge_foreground_execution_settled(prepared)
        else:
            production_cleanup = launched.cleanup
            execution = _execution_result_from_launch(
                launched,
                job_id=job_id,
                run_id=run_id,
            )
        projection = project_sequential_response_construction_execution_result(
            app_home=app_home,
            consumed_challenge=challenge,
            execution=execution,
        )
    except BaseException:
        _cleanup_required(
            execution_owner=execution_owner,
            live=live,
            production=production_cleanup,
            foreground=foreground,
            launch=launch_owner,
        )
        return

    if type(projection) is AgentRunSequentialResponseConstructionCommandResult:
        _settle_before_projection(
            execution_owner=execution_owner,
            projection=projection,
            live=live,
            production=production_cleanup,
            foreground=foreground,
            launch=launch_owner,
        )
        return
    if type(projection) is not SequentialResponseConstructionRequired:
        _settle_before_projection(
            execution_owner=execution_owner,
            projection=_preconstruction_outcome_unknown(),
            live=live,
            production=production_cleanup,
            foreground=foreground,
            launch=launch_owner,
        )
        return

    operation = None
    try:
        launch_owner._scrub_after_execution()
        _prepare_sequential_response_construction_operation(
            live_custody=live,
            execution=execution,
            destination=execution_owner._result_destination,
        )
        operation = execution_owner._result_destination._claim_operation(
            source=execution_owner,
        )
    except (
        SequentialResponseConstructionOperationUnavailable,
        SequentialResponseConstructionOperationWithheld,
    ):
        operation = None
    except BaseException:
        with suppress(BaseException):
            operation = execution_owner._result_destination._claim_operation(
                source=execution_owner,
            )
    if type(operation) is not _PreparedSequentialResponseConstructionOperation:
        if getattr(live, "_state", None) != "revoked":
            _cleanup_required(
                execution_owner=execution_owner,
                live=live,
                production=None,
                foreground=None,
                launch=launch_owner,
            )
            return
        _publish_terminal_result(
            execution_owner,
            _projected_local_cli_response_construction_result(
                _withheld_after_strict_success(projection)
            ),
        )
        return
    _publish_terminal_result(
        execution_owner,
        _construction_ready_local_cli_response_construction_result(operation),
    )


def _settle_before_projection(
    *,
    execution_owner: LocalCliSequentialResponseConstructionProductionExecutionOwner,
    projection: AgentRunSequentialResponseConstructionCommandResult,
    live: SequentialRunResponseConstructionConsumedLiveCustody,
    production: _SequentialResponseConstructionProductionCleanupCustody | None,
    foreground: _SequentialAgentForegroundExecutionOwner | None,
    launch: _SequentialResponseConstructionProductionLaunchOwner,
) -> None:
    cleanup_projection = _cleanup_outcome_unknown(projection)
    execution_owner._result_destination._begin_cleanup(
        source=execution_owner,
        projection=cleanup_projection,
    )
    cleanup = _open_local_cli_response_construction_cleanup(
        live=live,
        production=production,
        foreground=foreground,
        launch=launch,
        source=execution_owner,
        terminal=execution_owner._result_destination,
    )
    execution_owner._result_destination._deposit_cleanup(
        source=execution_owner,
        cleanup=cleanup,
    )
    try:
        cleanup._attempt_before_runtime_fence()
    except RuntimeError:
        execution_owner._result_destination._publish_cleanup_required(
            source=execution_owner,
        )
        return
    quarantined = cleanup._resource_quarantined_evidence()
    if quarantined and not projection.resource_quarantined and projection.lifecycle_present:
        projection = _mark_resource_quarantined(projection)
    _publish_terminal_result(
        execution_owner,
        _projected_local_cli_response_construction_result(projection),
    )


def _cleanup_required(
    *,
    execution_owner: LocalCliSequentialResponseConstructionProductionExecutionOwner,
    live: SequentialRunResponseConstructionConsumedLiveCustody | None,
    production: _SequentialResponseConstructionProductionCleanupCustody | None,
    foreground: _SequentialAgentForegroundExecutionOwner | None,
    launch: _SequentialResponseConstructionProductionLaunchOwner | None,
) -> None:
    execution_owner._result_destination._begin_cleanup(
        source=execution_owner,
        projection=_preconstruction_outcome_unknown(),
    )
    cleanup = _open_local_cli_response_construction_cleanup(
        live=live,
        production=production,
        foreground=foreground,
        launch=launch,
        source=execution_owner,
        terminal=execution_owner._result_destination,
    )
    execution_owner._result_destination._deposit_cleanup(
        source=execution_owner,
        cleanup=cleanup,
    )
    try:
        cleanup._attempt_before_runtime_fence()
    except RuntimeError:
        execution_owner._result_destination._publish_cleanup_required(
            source=execution_owner,
        )
        return
    projection = _preconstruction_outcome_unknown()
    _publish_terminal_result(
        execution_owner,
        _projected_local_cli_response_construction_result(projection),
    )


def _publish_terminal_result(
    owner: LocalCliSequentialResponseConstructionProductionExecutionOwner,
    result: LocalCliSequentialResponseConstructionProductionExecutionResult,
) -> None:
    _publish_retained_local_cli_terminal_result(owner, result)


__all__: tuple[str, ...] = ()
