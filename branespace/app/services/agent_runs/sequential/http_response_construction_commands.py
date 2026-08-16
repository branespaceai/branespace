"""Selected-v2 local HTTP start coordination and metadata-only duplicates."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Lock
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_challenge_custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agent_runs.sequential.http_challenge_idempotency_gates import (
    SequentialHttpResponseConstructionStartPreflight,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpIdempotencyCoordinator,
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.agent_runs.sequential.http_command_metadata import (
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_command_projections import (
    project_sequential_http_response_construction_fresh_classification,
    project_sequential_http_response_construction_outcome_unknown,
    project_sequential_http_response_construction_reservation,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_metadata import (
    SequentialHttpResponseConstructionMetadataEvidence,
    revalidate_sequential_http_response_construction_metadata,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_transport_destination import (
    _publish_sequential_http_response_construction_metadata_result,
    _SequentialHttpResponseConstructionLaneProducer,
)
from branespace.app.services.agent_runs.sequential.sqlite_http_response_construction_metadata import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResult,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)

_COMMANDS_UNAVAILABLE = "selected-v2 HTTP start coordination is unavailable."
_PREPARED_START_GUARD = object()


class SequentialHttpResponseConstructionCommandUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_COMMANDS_UNAVAILABLE)


class _SequentialHttpResponseConstructionPreparedStart:
    """Exact request-thread preflight retained until one worker dispatch."""

    __slots__ = (
        "_command",
        "_command_input",
        "_coordinator_identity",
        "_idempotency_key",
        "_lock",
        "_process_id",
        "_reservation",
        "_reservation_unknown",
        "_response_producer",
        "_state",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        coordinator_identity: object,
        command: SequentialHttpResponseConstructionStartCommand,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        idempotency_key: str,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence | None,
        reservation_unknown: bool,
    ) -> None:
        if (
            _guard is not _PREPARED_START_GUARD
            or type(command) is not SequentialHttpResponseConstructionStartCommand
            or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
            or command.challenge_packet.challenge_id != command_input.challenge_id
            or type(idempotency_key) is not str
            or not idempotency_key
            or type(reservation_unknown) is not bool
            or (reservation is None) is not reservation_unknown
            or (
                reservation is not None
                and (
                    type(reservation)
                    is not SequentialHttpConstructionIdempotencyReservationEvidence
                    or reservation.command_input != command_input
                )
            )
        ):
            del _guard, command, command_input, reservation
            raise TypeError(_COMMANDS_UNAVAILABLE) from None
        self._lock = Lock()
        self._process_id = os.getpid()
        self._coordinator_identity = coordinator_identity
        self._command = command
        self._command_input = command_input
        self._idempotency_key = idempotency_key
        self._reservation = reservation
        self._reservation_unknown = reservation_unknown
        self._response_producer = None
        self._state = "ready"

    def __copy__(self) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected-v2 HTTP prepared start material=redacted>"


class SequentialHttpResponseConstructionCommandCoordinator:
    """Order request preflight, one reservation, and one producer dispatch."""

    __slots__ = (
        "_custody",
        "_idempotency",
        "_metadata",
        "_timestamp_now",
    )

    def __init__(
        self,
        *,
        custody_manager: SequentialHttpChallengeCustodyManager,
        idempotency_coordinator: SequentialHttpIdempotencyCoordinator,
        metadata_reader: SQLiteSequentialHttpResponseConstructionMetadataAdapter,
        timestamp_now: Callable[[], str] | None = None,
    ) -> None:
        if (
            type(custody_manager) is not SequentialHttpChallengeCustodyManager
            or type(idempotency_coordinator) is not SequentialHttpIdempotencyCoordinator
            or type(metadata_reader) is not SQLiteSequentialHttpResponseConstructionMetadataAdapter
        ):
            raise TypeError(_COMMANDS_UNAVAILABLE) from None
        clock = _current_utc_timestamp if timestamp_now is None else timestamp_now
        if not callable(clock):
            raise TypeError(_COMMANDS_UNAVAILABLE) from None
        self._custody = custody_manager
        self._idempotency = idempotency_coordinator
        self._metadata = metadata_reader
        self._timestamp_now = clock

    def prepare_start(
        self,
        *,
        command: SequentialHttpResponseConstructionStartCommand,
        verified_authority_scope: str,
        idempotency_key: str,
    ) -> _SequentialHttpResponseConstructionPreparedStart:
        """Run metadata preflight and reserve exactly once on the request thread."""

        try:
            if type(command) is not SequentialHttpResponseConstructionStartCommand:
                raise TypeError
            exact_key = validate_sequential_http_idempotency_key(idempotency_key)
            value = self._metadata.preflight_construction_start(
                command,
                verified_authority_scope=verified_authority_scope,
                idempotency_key=exact_key,
            )
            value = _exact_input(value)
            now = self._now()
        except BaseException:
            command = verified_authority_scope = idempotency_key = None  # type: ignore[assignment]
            raise SequentialHttpResponseConstructionCommandUnavailable from None

        reservation: SequentialHttpConstructionIdempotencyReservationEvidence | None = None
        try:
            reservation = self._idempotency.reserve_construction_start(
                value=value,
                idempotency_key=exact_key,
                now=now,
            )
        except BaseException:
            reservation = None
        if not _reservation_matches(reservation, command_input=value):
            reservation = None
        return _SequentialHttpResponseConstructionPreparedStart(
            _guard=_PREPARED_START_GUARD,
            coordinator_identity=self,
            command=command,
            command_input=value,
            idempotency_key=exact_key,
            reservation=reservation,
            reservation_unknown=reservation is None,
        )

    def command_input_for_response_destination(
        self,
        prepared: _SequentialHttpResponseConstructionPreparedStart,
    ) -> SequentialHttpConstructionStartIdempotencyInput:
        """Expose only the exact DTO needed to preopen the response destination."""

        try:
            if type(prepared) is not _SequentialHttpResponseConstructionPreparedStart:
                raise TypeError
            if os.getpid() != prepared._process_id:
                raise RuntimeError
            with prepared._lock:
                if prepared._coordinator_identity is not self or prepared._state != "ready":
                    raise ValueError
                return _exact_input(prepared._command_input)
        except BaseException:
            raise SequentialHttpResponseConstructionCommandUnavailable from None

    def bind_response_destination(
        self,
        prepared: _SequentialHttpResponseConstructionPreparedStart,
        *,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        """Seal one exact request-thread destination producer before dispatch."""

        try:
            if (
                type(prepared) is not _SequentialHttpResponseConstructionPreparedStart
                or type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
                or os.getpid() != prepared._process_id
                or not response_producer._admits_command_input(prepared._command_input)
            ):
                raise TypeError
            with prepared._lock:
                if prepared._coordinator_identity is not self:
                    raise ValueError
                if prepared._state == "ready" and prepared._response_producer is None:
                    prepared._response_producer = response_producer
                    prepared._state = "producer_bound"
                    return
                if (
                    prepared._state == "producer_bound"
                    and prepared._response_producer is response_producer
                ):
                    return
                raise ValueError
        except BaseException:
            raise SequentialHttpResponseConstructionCommandUnavailable from None

    def start(
        self,
        *,
        prepared: _SequentialHttpResponseConstructionPreparedStart,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        """Publish one metadata branch or dispatch one fresh exact live owner."""

        command: SequentialHttpResponseConstructionStartCommand | None = None
        command_input: SequentialHttpConstructionStartIdempotencyInput | None = None
        exact_key: str | None = None
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence | None = None
        claimed = False
        try:
            if (
                type(prepared) is not _SequentialHttpResponseConstructionPreparedStart
                or type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
                or os.getpid() != prepared._process_id
                or not response_producer._admits_command_input(prepared._command_input)
            ):
                raise TypeError
            with prepared._lock:
                if (
                    prepared._coordinator_identity is not self
                    or prepared._state != "producer_bound"
                    or prepared._response_producer is not response_producer
                ):
                    raise ValueError
                prepared._state = "dispatching"
                claimed = True
                command = prepared._command
                command_input = prepared._command_input
                exact_key = prepared._idempotency_key
                reservation = prepared._reservation
            if prepared._reservation_unknown:
                self._outcome_unknown(command_input, producer=response_producer)
                return
            if reservation is None:
                raise RuntimeError
            if not reservation.is_fresh:
                self._nonfresh(
                    reservation,
                    command_input=command_input,
                    producer=response_producer,
                )
                return

            try:
                preflight = self._custody.preflight_response_construction_start(
                    command=command,
                    verified_authority_scope=command_input.authority_scope,
                    idempotency_key=exact_key,
                    expected_idempotency_input=command_input,
                )
                if (
                    type(preflight) is not SequentialHttpResponseConstructionStartPreflight
                    or preflight.idempotency_input != command_input
                ):
                    raise ValueError
            except BaseException:
                self._fresh_classification(command_input, producer=response_producer)
                return

            self._custody.start_response_construction(
                preflight=preflight,
                reservation=reservation,
                idempotency_coordinator=self._idempotency,
                response_producer=response_producer,
            )
        except SequentialHttpResponseConstructionCommandUnavailable:
            raise
        except BaseException:
            raise SequentialHttpResponseConstructionCommandUnavailable from None
        finally:
            command = command_input = exact_key = reservation = None
            try:
                if (
                    not claimed
                    or type(prepared) is not _SequentialHttpResponseConstructionPreparedStart
                    or os.getpid() != prepared._process_id
                ):
                    raise RuntimeError
                with prepared._lock:
                    if prepared._coordinator_identity is self:
                        prepared._command = None
                        prepared._command_input = None
                        prepared._idempotency_key = None
                        prepared._reservation = None
                        prepared._reservation_unknown = False
                        prepared._response_producer = None
                        prepared._coordinator_identity = None
                        prepared._state = "dispatched"
            except BaseException:
                pass

    def _nonfresh(
        self,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        *,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        purpose = {
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS: (
                SequentialHttpMetadataReadPurpose.DUPLICATE_IN_PROGRESS
            ),
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED: (
                SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED
            ),
        }.get(reservation.state)
        evidence = (
            None
            if purpose is None
            else self._classify(command_input=command_input, purpose=purpose)
        )
        try:
            result = project_sequential_http_response_construction_reservation(
                reservation_state=reservation.state,
                command_input=command_input,
                evidence=evidence,
            )
            _publish_result(
                producer=producer,
                command_input=command_input,
                result=result,
            )
        except BaseException:
            self._outcome_unknown(
                command_input,
                producer=producer,
                classify=True,
            )

    def _fresh_classification(
        self,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        *,
        producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        evidence = self._classify(
            command_input=command_input,
            purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
        )
        try:
            if evidence is None:
                raise ValueError
            result = project_sequential_http_response_construction_fresh_classification(
                command_input=command_input,
                evidence=evidence,
            )
            _publish_result(
                producer=producer,
                command_input=command_input,
                result=result,
            )
        except BaseException:
            self._outcome_unknown(
                command_input,
                producer=producer,
                evidence=evidence,
            )

    def _outcome_unknown(
        self,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        *,
        producer: _SequentialHttpResponseConstructionLaneProducer,
        classify: bool = False,
        evidence: SequentialHttpResponseConstructionMetadataEvidence | None = None,
    ) -> None:
        if classify and evidence is None:
            evidence = self._classify(
                command_input=command_input,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_OUTCOME_UNKNOWN,
            )
        try:
            result = project_sequential_http_response_construction_outcome_unknown(
                command_input=command_input,
                evidence=evidence,
            )
            _publish_result(
                producer=producer,
                command_input=command_input,
                result=result,
            )
        except BaseException:
            raise SequentialHttpResponseConstructionCommandUnavailable from None

    def _classify(
        self,
        *,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        purpose: SequentialHttpMetadataReadPurpose,
    ) -> SequentialHttpResponseConstructionMetadataEvidence | None:
        try:
            raw = self._metadata.classify_construction_start(
                value=command_input,
                purpose=purpose,
            )
            return revalidate_sequential_http_response_construction_metadata(
                raw,
                command_input=command_input,
                purpose=purpose,
            )
        except BaseException:
            return None

    def _now(self) -> str:
        value = self._timestamp_now()
        if type(value) is not str or not value:
            raise RuntimeError(_COMMANDS_UNAVAILABLE)
        return value

    def __copy__(self) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_COMMANDS_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected-v2 HTTP command coordinator material=redacted>"


def _reservation_matches(
    value: object,
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
) -> bool:
    try:
        return (
            type(value) is SequentialHttpConstructionIdempotencyReservationEvidence
            and value.command_input == command_input
        )
    except BaseException:
        return False


def _exact_input(
    value: object,
) -> SequentialHttpConstructionStartIdempotencyInput:
    if type(value) is not SequentialHttpConstructionStartIdempotencyInput:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    exact = SequentialHttpConstructionStartIdempotencyInput(value.payload)
    if exact != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return exact


def _publish_result(
    *,
    producer: _SequentialHttpResponseConstructionLaneProducer,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    _publish_sequential_http_response_construction_metadata_result(
        producer=producer,
        command_input=command_input,
        result=result,
    )


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


__all__ = (
    "SequentialHttpResponseConstructionCommandCoordinator",
    "SequentialHttpResponseConstructionCommandUnavailable",
)
