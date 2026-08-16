"""Exact caller-preopened local.http production publication destination."""

from __future__ import annotations

from threading import get_ident
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _SequentialAgentForegroundExecutionOwner,
)
from branespace.app.services.agent_runs.sequential.http_live_execution import (
    _TerminalSettlement,
)
from branespace.app.services.agent_runs.sequential.http_production_owner import (
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_http_publication_journal import (
    _LocalHttpSequentialResponseConstructionPublicationJournal,
    _mint_local_http_publication_journal,
)
from branespace.app.services.agent_runs.sequential.response_construction_operation import (
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_owner import (
    _SequentialResponseConstructionProductionLaunchOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)

_DESTINATION_GUARD = object()
_ADMISSION_GUARD = object()
_UNAVAILABLE = "selected v2 local.http production destination is unavailable."


class _LocalHttpSequentialResponseConstructionForegroundAdmission:
    """Non-exportable exact admission for one HTTP-configured foreground owner."""

    __slots__ = ("destination", "foreground", "seal")
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        destination: object,
        foreground: object,
        seal: object,
    ) -> None:
        if (
            _guard is not _ADMISSION_GUARD
            or destination is None
            or type(foreground) is not _SequentialAgentForegroundExecutionOwner
            or seal is None
        ):
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "destination", destination)
        object.__setattr__(self, "foreground", foreground)
        object.__setattr__(self, "seal", seal)

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise AttributeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<local.http foreground admission material=redacted>"


class _LocalHttpSequentialResponseConstructionDestination:
    """One exact live, foreground, operation, and HTTP-byte publication root."""

    __slots__ = (
        "_admission_seal",
        "_command_input",
        "_foreground",
        "_foreground_ack_seal",
        "_foreground_publication",
        "_identity",
        "_live",
        "_live_ack_seal",
        "_live_publication",
        "_lock",
        "_launch",
        "_operation_publication",
        "_operation_publication_seal",
        "_release_custody",
        "_response_producer",
        "_settlement",
        "_source",
        "_state",
        "_thread_guard",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        if (
            _guard is not _DESTINATION_GUARD
            or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
            or type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
            or type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
            or not release_custody._admits_response_construction_operation(command_input)
            or not response_producer._admits_command_input(command_input)
        ):
            del _guard, command_input, release_custody, response_producer
            raise TypeError(_UNAVAILABLE) from None
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._command_input = command_input
        self._release_custody = release_custody
        self._response_producer = response_producer
        self._source = None
        self._live = None
        self._live_publication = None
        self._live_ack_seal = object()
        self._identity = None
        self._launch = None
        self._foreground = None
        self._settlement = None
        self._foreground_publication = None
        self._foreground_ack_seal = object()
        self._operation_publication = None
        self._operation_publication_seal = object()
        self._admission_seal = object()
        self._state = "new"

    def _bind_source(self, *, source: object) -> None:
        from .response_construction_local_http_production import (
            ProductionSequentialHttpResponseConstructionExecutor,
        )

        if type(source) is not ProductionSequentialHttpResponseConstructionExecutor:
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "new":
                self._source = source
                self._state = "source_bound"
                return
            if self._state != "source_bound" or self._source is not source:
                raise RuntimeError(_UNAVAILABLE) from None

    def _bind(
        self,
        *,
        source: object,
        live: SequentialRunResponseConstructionConsumedLiveCustody,
        identity: SequentialHttpConsumedRunIdentity,
        foreground: _SequentialAgentForegroundExecutionOwner,
        launch: _SequentialResponseConstructionProductionLaunchOwner,
        settlement: _TerminalSettlement,
    ) -> None:
        from .response_construction_local_http_production import (
            ProductionSequentialHttpResponseConstructionExecutor,
        )

        if (
            type(source) is not ProductionSequentialHttpResponseConstructionExecutor
            or type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(identity) is not SequentialHttpConsumedRunIdentity
            or type(foreground) is not _SequentialAgentForegroundExecutionOwner
            or type(launch) is not _SequentialResponseConstructionProductionLaunchOwner
            or type(settlement) is not _TerminalSettlement
            or identity.challenge_id != self._command_input.challenge_id
            or identity.invocation_id != self._command_input.invocation_id
            or not self._release_custody._admits_response_construction_operation(
                self._command_input
            )
            or not self._response_producer._admits_command_input(self._command_input)
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            live_publication = self._live_publication
            if (
                self._state == "source_bound"
                and source is self._source
                and type(live_publication)
                is _LocalHttpSequentialResponseConstructionPublicationJournal
                and live_publication._matches(
                    kind="initialized_live",
                    source=source,
                    value=live,
                    extra=None,
                    phases={"claimed"},
                )
            ):
                self._live = live
                self._identity = identity
                self._foreground = foreground
                self._launch = launch
                self._settlement = settlement
                self._state = "bound"
                return
            if (
                self._state != "bound"
                or source is not self._source
                or live is not self._live
                or identity is not self._identity
                or foreground is not self._foreground
                or launch is not self._launch
                or settlement is not self._settlement
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_initialized_live(self, *, source: object, live: object) -> None:
        if type(live) is not SequentialRunResponseConstructionConsumedLiveCustody:
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._live_publication
            if publication is None and self._state == "source_bound" and source is self._source:
                self._live_publication = _mint_local_http_publication_journal(
                    kind="initialized_live",
                    phase="deposited",
                    source=source,
                    value=live,
                )
                return
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="initialized_live",
                    source=source,
                    value=live,
                    extra=None,
                    phases={"deposited", "published", "claimed"},
                )
                or source is not self._source
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _publish_initialized_live(self, *, source: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._live_publication
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or publication.kind != "initialized_live"
                or publication.phase not in {"deposited", "published", "claimed"}
                or publication.source is not source
                or source is not self._source
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "deposited":
                self._live_publication = publication._advance("published")

    def _claim_initialized_live(self, *, source: object):
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._live_publication
            if (
                source is not self._source
                or type(publication)
                is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or publication.kind != "initialized_live"
                or publication.phase not in {"published", "claimed"}
                or type(publication.value)
                is not SequentialRunResponseConstructionConsumedLiveCustody
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "published":
                self._live_publication = publication._advance("claimed")
            return publication.value

    def _acknowledge_initialized_live(self, *, source: object, live: object) -> None:
        if type(live) is not SequentialRunResponseConstructionConsumedLiveCustody:
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._live_publication
            if (
                type(publication) is _LocalHttpSequentialResponseConstructionPublicationJournal
                and publication.kind == "initialized_live"
                and publication.phase == "acknowledged"
                and publication.source is source
                and publication.value is self._live_ack_seal
            ):
                return
            if (
                source is not self._source
                or live is not self._live
                or type(publication)
                is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="initialized_live",
                    source=source,
                    value=live,
                    extra=None,
                    phases={"claimed"},
                )
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._live_publication = _mint_local_http_publication_journal(
                kind="initialized_live",
                phase="acknowledged",
                source=source,
                value=self._live_ack_seal,
            )

    def _foreground_admission(
        self,
        *,
        foreground: object,
    ) -> _LocalHttpSequentialResponseConstructionForegroundAdmission:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state != "bound" or foreground is not self._foreground:
                raise RuntimeError(_UNAVAILABLE) from None
            return _LocalHttpSequentialResponseConstructionForegroundAdmission(
                _guard=_ADMISSION_GUARD,
                destination=self,
                foreground=foreground,
                seal=self._admission_seal,
            )

    def _bound_inputs(self, *, source: object) -> tuple[object, ...]:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if source is not self._source or self._state != "bound":
                raise RuntimeError(_UNAVAILABLE) from None
            return (
                self._live,
                self._identity,
                self._foreground,
                self._launch,
                self._settlement,
                self._command_input,
                self._release_custody,
                self._response_producer,
            )

    def _require_launch_for_execution(
        self,
        *,
        source: object,
        live: object,
        launch: object,
    ) -> None:
        if (
            type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            or type(launch) is not _SequentialResponseConstructionProductionLaunchOwner
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state != "bound"
                or source is not self._source
                or live is not self._live
                or launch is not self._launch
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _require_foreground_destination(self, *, foreground: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state != "bound"
                or type(foreground) is not _SequentialAgentForegroundExecutionOwner
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_foreground_outcome(
        self,
        *,
        foreground: object,
        execution: object,
        failed: bool,
    ) -> None:
        if type(failed) is not bool or (execution is None) is not failed:
            raise TypeError(_UNAVAILABLE) from None
        if execution is not None:
            from .coordinator_results import SequentialAgentRunExecutionResult

            if type(execution) is not SequentialAgentRunExecutionResult:
                raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if publication is None and foreground is self._foreground:
                self._foreground_publication = _mint_local_http_publication_journal(
                    kind="foreground",
                    phase="deposited",
                    source=foreground,
                    value=execution,
                    extra=failed,
                )
                return
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="foreground",
                    source=foreground,
                    value=execution,
                    extra=failed,
                    phases={"deposited", "published", "claimed"},
                )
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _publish_foreground_outcome(self, *, foreground: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or publication.kind != "foreground"
                or publication.phase not in {"deposited", "published", "claimed"}
                or publication.source is not foreground
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "deposited":
                self._foreground_publication = publication._advance("published")

    def _claim_foreground_outcome(self, *, source: object):
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                source is not self._source
                or type(publication)
                is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or publication.kind != "foreground"
                or publication.phase not in {"published", "claimed"}
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "published":
                self._foreground_publication = publication._advance("claimed")
            return publication.value

    def _acknowledge_foreground_outcome(
        self,
        *,
        source: object,
        foreground: object,
        execution: object,
    ) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                type(publication) is _LocalHttpSequentialResponseConstructionPublicationJournal
                and publication.kind == "foreground"
                and publication.phase == "acknowledged"
                and publication.source is source
                and publication.value is self._foreground_ack_seal
                and publication.extra == id(foreground)
            ):
                return
            if (
                source is not self._source
                or foreground is not self._foreground
                or type(publication)
                is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="foreground",
                    source=foreground,
                    value=execution,
                    extra=execution is None,
                    phases={"claimed"},
                )
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._foreground_publication = _mint_local_http_publication_journal(
                kind="foreground",
                phase="acknowledged",
                source=source,
                value=self._foreground_ack_seal,
                extra=id(foreground),
            )

    def _require_foreground_outcome_claimed(
        self,
        *,
        foreground: object,
        execution: object,
    ) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._foreground_publication
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="foreground",
                    source=foreground,
                    value=execution,
                    extra=execution is None,
                    phases={"claimed"},
                )
                or foreground is not self._foreground
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _operation_factory_seal(self, *, live: object) -> object:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state != "bound"
                or live is not self._live
                or self._operation_publication is not None
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return self._operation_publication_seal

    def _require_operation_factory_inputs(
        self,
        *,
        live: object,
        release_custody: object,
    ) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state != "bound"
                or live is not self._live
                or release_custody is not self._release_custody
                or not self._release_custody._admits_response_construction_operation(
                    self._command_input
                )
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _deposit_operation(self, *, live: object, operation: object) -> None:
        if (
            type(operation) is not _PreparedSequentialResponseConstructionOperation
            or operation._publication_destination_seal is not self._operation_publication_seal
        ):
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if publication is None and self._state == "bound" and live is self._live:
                self._operation_publication = _mint_local_http_publication_journal(
                    kind="operation",
                    phase="deposited",
                    source=live,
                    value=operation,
                )
                return
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="operation",
                    source=live,
                    value=operation,
                    extra=None,
                    phases={"deposited", "published", "claimed"},
                )
                or live is not self._live
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _publish_operation(self, *, live: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if (
                type(publication) is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or publication.kind != "operation"
                or publication.phase not in {"deposited", "published", "claimed"}
                or publication.source is not live
                or live is not self._live
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "deposited":
                self._operation_publication = publication._advance("published")

    def _recover_operation_publication(self, *, live: object, operation: object) -> bool:
        try:
            self._deposit_operation(live=live, operation=operation)
            self._publish_operation(live=live)
            return True
        except BaseException:
            return False

    def _claim_operation(
        self,
        *,
        source: object,
    ) -> _PreparedSequentialResponseConstructionOperation:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if (
                source is not self._source
                or type(publication)
                is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or publication.kind != "operation"
                or publication.phase not in {"published", "claimed"}
                or type(publication.value) is not _PreparedSequentialResponseConstructionOperation
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication.phase == "published":
                self._operation_publication = publication._advance("claimed")
            return publication.value

    def _acknowledge_operation(self, *, source: object, operation: object) -> None:
        if type(operation) is not _PreparedSequentialResponseConstructionOperation:
            raise TypeError(_UNAVAILABLE) from None
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._operation_publication
            if (
                type(publication) is _LocalHttpSequentialResponseConstructionPublicationJournal
                and publication.kind == "operation"
                and publication.phase == "acknowledged"
                and publication.source is source
                and publication.value is operation._publication_destination_seal
            ):
                return
            if (
                source is not self._source
                or type(publication)
                is not _LocalHttpSequentialResponseConstructionPublicationJournal
                or not publication._matches(
                    kind="operation",
                    source=self._live,
                    value=operation,
                    extra=None,
                    phases={"claimed"},
                )
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            self._operation_publication = _mint_local_http_publication_journal(
                kind="operation",
                phase="acknowledged",
                source=source,
                value=operation._publication_destination_seal,
            )

    def _retire(self, *, source: object) -> None:
        """Scrub every retained live alias after the exact owner settles."""

        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "retired":
                if source is not self._source:
                    raise RuntimeError(_UNAVAILABLE) from None
                return
            if self._state not in {"source_bound", "bound"} or source is not self._source:
                raise RuntimeError(_UNAVAILABLE) from None
            self._live = None
            self._live_publication = None
            self._live_ack_seal = None
            self._identity = None
            self._launch = None
            self._foreground = None
            self._foreground_publication = None
            self._foreground_ack_seal = None
            self._operation_publication = None
            self._operation_publication_seal = None
            self._settlement = None
            self._command_input = None
            self._release_custody = None
            self._response_producer = None
            self._admission_seal = None
            self._state = "retired"

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.http destination material=redacted>"


def _open_local_http_response_construction_destination(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    response_producer: _SequentialHttpResponseConstructionLaneProducer,
) -> _LocalHttpSequentialResponseConstructionDestination:
    return _LocalHttpSequentialResponseConstructionDestination(
        _guard=_DESTINATION_GUARD,
        command_input=command_input,
        release_custody=release_custody,
        response_producer=response_producer,
    )


def _require_exact_local_http_foreground_admission(
    owner: object,
    *,
    admission: object,
) -> None:
    if (
        type(owner) is not _SequentialAgentForegroundExecutionOwner
        or type(admission) is not _LocalHttpSequentialResponseConstructionForegroundAdmission
        or admission.foreground is not owner
        or type(admission.destination) is not _LocalHttpSequentialResponseConstructionDestination
    ):
        raise TypeError(_UNAVAILABLE) from None
    destination = admission.destination
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        if (
            destination._state != "bound"
            or destination._foreground is not owner
            or destination._admission_seal is not admission.seal
            or get_ident() != owner._owner_thread_id
        ):
            raise RuntimeError(_UNAVAILABLE) from None
        coordinator = owner._coordinator
        hooks = None if coordinator is None else coordinator._http_hooks
        if (
            owner._claimed
            or coordinator is None
            or coordinator._live_control_slot is None
            or coordinator._live_control_slot
            is not owner._response_construction_live_cancellation_slot
            or hooks is None
            or not callable(hooks.approval_presenter_factory)
            or not callable(hooks.live_control_ready)
        ):
            raise RuntimeError(_UNAVAILABLE) from None


__all__: tuple[str, ...] = ()
