"""Request-thread destination for one selected-v2 canonical HTTP response."""

from __future__ import annotations

import json
import os
from contextlib import suppress
from threading import Lock
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.production.thread_guard import (
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)

from .handoff import (
    _new_handoff,
    _prebuild_sequential_http_response_construction_result,
    _SequentialHttpResponseConstructionHandoff,
    _SequentialHttpResponseConstructionPrebuiltResult,
    _SequentialHttpResponseConstructionTransport,
)

_DESTINATION_GUARD = object()
_PRODUCER_GUARD = object()
_UNAVAILABLE = "selected v2 HTTP response destination is unavailable."
_METADATA_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
        AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
    }
)


class _SequentialHttpResponseConstructionLaneProducer:
    """Exact process-local authority movable once into the selected lane thread."""

    __slots__ = ("_destination", "_process_id", "_seal")
    __hash__ = None

    def __init__(self, *, _guard: object, destination: object, seal: object) -> None:
        if (
            _guard is not _PRODUCER_GUARD
            or type(destination) is not _SequentialHttpResponseConstructionResponseDestination
            or seal is None
        ):
            del _guard, destination, seal
            raise TypeError(_UNAVAILABLE) from None
        self._process_id = os.getpid()
        self._destination = destination
        self._seal = seal

    def _require_process(self) -> None:
        if os.getpid() != self._process_id:
            raise RuntimeError(_UNAVAILABLE) from None

    def _admits_command_input(
        self,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
    ) -> bool:
        """Match one exact request without projecting retained destination fields."""

        try:
            self._require_process()
            destination = self._destination
            if (
                type(destination) is not _SequentialHttpResponseConstructionResponseDestination
                or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
                or self._seal is not destination._producer_seal
            ):
                return False
            exact = SequentialHttpConstructionStartIdempotencyInput(command_input.to_payload())
            with destination._lock:
                return (
                    destination._state == "producer_bound"
                    and exact == command_input == destination._command_input
                    and destination._producer is self
                )
        except BaseException:
            return False

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 HTTP lane response producer material=redacted>"


class _SequentialHttpResponseConstructionResponseDestination:
    """Caller-preopened publication root consumed only on its creator thread."""

    __slots__ = (
        "_command_input",
        "_consumer_guard",
        "_handoff_seal",
        "_lock",
        "_process_id",
        "_producer",
        "_producer_seal",
        "_publication",
        "_state",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
    ) -> None:
        if (
            _guard is not _DESTINATION_GUARD
            or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
        ):
            del _guard, command_input
            raise TypeError(_UNAVAILABLE) from None
        exact = SequentialHttpConstructionStartIdempotencyInput(command_input.to_payload())
        if exact != command_input:
            del _guard, command_input, exact
            raise TypeError(_UNAVAILABLE) from None
        self._process_id = os.getpid()
        self._consumer_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = Lock()
        self._command_input = exact
        self._producer_seal = object()
        self._handoff_seal = object()
        self._producer = None
        self._publication = None
        self._state = "new"

    def claim_lane_producer(self) -> _SequentialHttpResponseConstructionLaneProducer:
        self._consumer_guard.require_current()
        with self._lock:
            self._consumer_guard.require_current()
            if self._state == "new":
                self._producer = _SequentialHttpResponseConstructionLaneProducer(
                    _guard=_PRODUCER_GUARD,
                    destination=self,
                    seal=self._producer_seal,
                )
                self._state = "producer_bound"
            if (
                self._state != "producer_bound"
                or type(self._producer) is not _SequentialHttpResponseConstructionLaneProducer
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return self._producer

    def claim_handoff(self) -> _SequentialHttpResponseConstructionHandoff:
        self._consumer_guard.require_current()
        with self._lock:
            self._consumer_guard.require_current()
            publication = self._publication
            if (
                self._state not in {"published", "claimed"}
                or type(publication) is not tuple
                or len(publication) != 2
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            retained, phase = publication
            if phase == "published":
                if type(retained) is not _SequentialHttpResponseConstructionTransport:
                    raise RuntimeError(_UNAVAILABLE) from None
                handoff = _new_handoff(
                    retained,
                    destination_publication_seal=self._handoff_seal,
                )
                self._publication = (handoff, "claimed")
                self._state = "claimed"
                return handoff
            if (
                phase != "claimed"
                or type(retained) is not _SequentialHttpResponseConstructionHandoff
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            return retained

    def acknowledge_handoff(
        self,
        handoff: _SequentialHttpResponseConstructionHandoff,
    ) -> None:
        if type(handoff) is not _SequentialHttpResponseConstructionHandoff:
            del handoff
            raise TypeError(_UNAVAILABLE) from None
        self._consumer_guard.require_current()
        with self._lock:
            self._consumer_guard.require_current()
            publication = self._publication
            if self._state == "acknowledged":
                if publication != (handoff._publication_seal, "acknowledged"):
                    raise RuntimeError(_UNAVAILABLE) from None
                return
            if (
                self._state != "claimed"
                or type(publication) is not tuple
                or publication != (handoff, "claimed")
                or handoff._publication_seal is not self._handoff_seal
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            handoff._authorize_destination_take(publication_seal=self._handoff_seal)
            self._publication = (handoff._publication_seal, "acknowledged")
            self._producer = None
            self._producer_seal = None
            self._command_input = None
            self._handoff_seal = None
            self._state = "acknowledged"

    def _deposit_from_producer(
        self,
        *,
        producer: _SequentialHttpResponseConstructionLaneProducer,
        transport: _SequentialHttpResponseConstructionTransport,
    ) -> None:
        producer._require_process()
        if (
            os.getpid() != self._process_id
            or producer._destination is not self
            or producer._seal is not self._producer_seal
            or type(transport) is not _SequentialHttpResponseConstructionTransport
            or not _transport_correlates(transport, command_input=self._command_input)
        ):
            del producer, transport
            raise TypeError(_UNAVAILABLE) from None
        with self._lock:
            producer._require_process()
            publication = self._publication
            if self._state == "producer_bound" and publication is None:
                self._publication = (transport, "deposited")
                self._state = "deposited"
                return
            if (
                self._state not in {"deposited", "published"}
                or type(publication) is not tuple
                or publication[0] is not transport
                or publication[1] not in {"deposited", "published"}
            ):
                raise RuntimeError(_UNAVAILABLE) from None

    def _publish_from_producer(
        self,
        *,
        producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        producer._require_process()
        if (
            os.getpid() != self._process_id
            or producer._destination is not self
            or producer._seal is not self._producer_seal
        ):
            del producer
            raise TypeError(_UNAVAILABLE) from None
        with self._lock:
            producer._require_process()
            publication = self._publication
            if (
                self._state not in {"deposited", "published"}
                or type(publication) is not tuple
                or len(publication) != 2
                or type(publication[0]) is not _SequentialHttpResponseConstructionTransport
                or publication[1] not in {"deposited", "published"}
            ):
                raise RuntimeError(_UNAVAILABLE) from None
            if publication[1] == "deposited":
                self._publication = (publication[0], "published")
                self._state = "published"

    def _recover_producer_publication(
        self,
        *,
        producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> bool:
        try:
            producer._require_process()
            with self._lock:
                publication = self._publication
                recoverable = (
                    producer._destination is self
                    and producer._seal is self._producer_seal
                    and self._state in {"deposited", "published"}
                    and type(publication) is tuple
                    and len(publication) == 2
                    and type(publication[0]) is _SequentialHttpResponseConstructionTransport
                )
            if not recoverable:
                return False
            self._publish_from_producer(producer=producer)
            return True
        except BaseException:
            return False

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 HTTP response destination bytes=redacted>"


def _open_sequential_http_response_construction_response_destination(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
) -> _SequentialHttpResponseConstructionResponseDestination:
    return _SequentialHttpResponseConstructionResponseDestination(
        _guard=_DESTINATION_GUARD,
        command_input=command_input,
    )


def _claim_sequential_http_response_construction_lane_producer(
    destination: _SequentialHttpResponseConstructionResponseDestination,
) -> _SequentialHttpResponseConstructionLaneProducer:
    producer = None
    failed = False
    try:
        if type(destination) is not _SequentialHttpResponseConstructionResponseDestination:
            raise ValueError
        producer = destination.claim_lane_producer()
    except BaseException:
        failed = True
    destination = None  # type: ignore[assignment]
    if failed or type(producer) is not _SequentialHttpResponseConstructionLaneProducer:
        producer = None
        raise RuntimeError(_UNAVAILABLE) from None
    return producer


def _claim_sequential_http_response_construction_handoff(
    destination: _SequentialHttpResponseConstructionResponseDestination,
) -> _SequentialHttpResponseConstructionHandoff:
    handoff = None
    failed = False
    try:
        if type(destination) is not _SequentialHttpResponseConstructionResponseDestination:
            raise ValueError
        handoff = destination.claim_handoff()
    except BaseException:
        failed = True
    destination = None  # type: ignore[assignment]
    if failed or type(handoff) is not _SequentialHttpResponseConstructionHandoff:
        handoff = None
        raise RuntimeError(_UNAVAILABLE) from None
    return handoff


def _acknowledge_sequential_http_response_construction_handoff(
    destination: _SequentialHttpResponseConstructionResponseDestination,
    *,
    handoff: _SequentialHttpResponseConstructionHandoff,
) -> None:
    failed = False
    try:
        if (
            type(destination) is not _SequentialHttpResponseConstructionResponseDestination
            or type(handoff) is not _SequentialHttpResponseConstructionHandoff
        ):
            raise ValueError
        destination.acknowledge_handoff(handoff)
    except BaseException:
        failed = True
    destination = handoff = None  # type: ignore[assignment]
    if failed:
        raise RuntimeError(_UNAVAILABLE) from None


def _publish_sequential_http_response_construction_metadata_result(
    *,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    failed = False
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult | None = None
    try:
        if (
            type(result) is not AgentRunSequentialResponseConstructionCommandResult
            or result.state not in _METADATA_STATES
            or result.disclosure is not None
        ):
            raise ValueError
        prebuilt = _prebuild_sequential_http_response_construction_result(
            command_input=command_input,
            result=result,
        )
        _publish_sequential_http_response_construction_prebuilt(
            producer=producer,
            prebuilt=prebuilt,
        )
    except BaseException:
        failed = True
    producer = command_input = result = prebuilt = None  # type: ignore[assignment]
    if failed:
        raise RuntimeError(_UNAVAILABLE) from None


def _publish_sequential_http_response_construction_prebuilt(
    *,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult,
) -> None:
    transport = None
    failed = False
    try:
        if (
            type(producer) is not _SequentialHttpResponseConstructionLaneProducer
            or type(prebuilt) is not _SequentialHttpResponseConstructionPrebuiltResult
        ):
            raise ValueError
        transport = prebuilt._claim_transport()
        if type(transport) is not _SequentialHttpResponseConstructionTransport:
            raise ValueError
        destination = producer._destination
        destination._deposit_from_producer(producer=producer, transport=transport)
        destination._publish_from_producer(producer=producer)
    except BaseException:
        failed = True
    if failed:
        recovered = False
        try:
            recovered = producer._destination._recover_producer_publication(
                producer=producer,
            )
        except BaseException:
            recovered = False
        if not recovered:
            if type(prebuilt) is _SequentialHttpResponseConstructionPrebuiltResult:
                with suppress(BaseException):
                    prebuilt._revoke()
            transport = producer = prebuilt = None
            raise RuntimeError(_UNAVAILABLE) from None


def _publish_claimed_sequential_http_response_construction_transport(
    *,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    transport: _SequentialHttpResponseConstructionTransport,
) -> None:
    failed = False
    try:
        if (
            type(producer) is not _SequentialHttpResponseConstructionLaneProducer
            or type(transport) is not _SequentialHttpResponseConstructionTransport
        ):
            raise ValueError
        destination = producer._destination
        destination._deposit_from_producer(producer=producer, transport=transport)
        destination._publish_from_producer(producer=producer)
    except BaseException:
        failed = True
    if failed:
        recovered = False
        try:
            recovered = producer._destination._recover_producer_publication(
                producer=producer,
            )
        except BaseException:
            recovered = False
        if not recovered:
            producer = transport = None
            raise RuntimeError(_UNAVAILABLE) from None


def _transport_correlates(
    transport: _SequentialHttpResponseConstructionTransport,
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
) -> bool:
    try:
        result = parse_agent_run_sequential_response_construction_command_result(
            json.loads(transport.body)
        )
        return result.challenge_id in {
            None,
            command_input.challenge_id,
        } and result.invocation_id in {None, command_input.invocation_id}
    except BaseException:
        return False


__all__: tuple[str, ...] = ()
