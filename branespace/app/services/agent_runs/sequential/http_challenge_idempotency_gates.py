"""One-use owner preflights gated by exact fresh HTTP idempotency evidence."""

from __future__ import annotations

import hmac
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.http_challenge_contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpResponseConstructionStartCommand,
    SequentialHttpStartCommand,
)
from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpIdempotencyReservationEvidence,
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    _validate_reservation_evidence as _validate_construction_reservation_evidence,
)
from branespace.kernel.domain.agents.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpConstructionStartIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)

_START_PREFLIGHT_SEAL = object()
_RESPONSE_CONSTRUCTION_START_PREFLIGHT_SEAL = object()
_CANCELLATION_PREFLIGHT_SEAL = object()


class SequentialHttpStartPreflight:
    """Identity-affine packet preflight whose public member is content-free."""

    __slots__ = (
        "__command",
        "__idempotency_input",
        "__idempotency_key",
    )

    def __init__(
        self,
        *,
        command: SequentialHttpStartCommand,
        idempotency_input: SequentialHttpStartIdempotencyInput,
        idempotency_key: str,
        _seal: object,
    ) -> None:
        if _seal is not _START_PREFLIGHT_SEAL:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.__command = command
        self.__idempotency_input = _exact_start_input(idempotency_input)
        self.__idempotency_key = _validated_start_key(command, idempotency_key)
        _require_start_correlation(command, self.__idempotency_input)

    @property
    def idempotency_input(self) -> SequentialHttpStartIdempotencyInput:
        return self.__idempotency_input

    def _command_for_owner(self) -> SequentialHttpStartCommand:
        return self.__command

    def _require_fresh_reservation(
        self,
        reservation: SequentialHttpIdempotencyReservationEvidence,
    ) -> None:
        _require_fresh_reservation(
            reservation,
            namespace=AgentRunSequentialCommandNamespace.START,
            command_input=self.__idempotency_input,
            idempotency_key=self.__idempotency_key,
        )

    def __repr__(self) -> str:
        return "<SequentialHttpStartPreflight material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)


class SequentialHttpResponseConstructionStartPreflight:
    """Identity-affine selected-v2 preflight for one fresh start row."""

    __slots__ = (
        "__command",
        "__idempotency_input",
        "__idempotency_key",
    )

    def __init__(
        self,
        *,
        command: SequentialHttpResponseConstructionStartCommand,
        idempotency_input: SequentialHttpConstructionStartIdempotencyInput,
        idempotency_key: str,
        _seal: object,
    ) -> None:
        if _seal is not _RESPONSE_CONSTRUCTION_START_PREFLIGHT_SEAL:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.__command = command
        self.__idempotency_input = _exact_response_construction_start_input(idempotency_input)
        self.__idempotency_key = _validated_response_construction_start_key(
            command,
            idempotency_key,
        )
        _require_response_construction_start_correlation(
            command,
            self.__idempotency_input,
        )

    @property
    def idempotency_input(self) -> SequentialHttpConstructionStartIdempotencyInput:
        return self.__idempotency_input

    def _command_for_selected_owner(
        self,
    ) -> SequentialHttpResponseConstructionStartCommand:
        return self.__command

    def _require_fresh_reservation(
        self,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
    ) -> None:
        _require_fresh_response_construction_reservation(
            reservation,
            command_input=self.__idempotency_input,
            idempotency_key=self.__idempotency_key,
        )

    def __repr__(self) -> str:
        return "<SequentialHttpResponseConstructionStartPreflight material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)


class SequentialHttpCancellationPreflight:
    """Identity-affine cancellation preflight with content-free output."""

    __slots__ = (
        "__command",
        "__durable_state",
        "__idempotency_input",
        "__idempotency_key",
    )

    def __init__(
        self,
        *,
        command: SequentialHttpCancellationCommand,
        durable_state: SequentialHttpCancellationDurablePreflightState,
        idempotency_input: SequentialHttpCancelIdempotencyInput,
        idempotency_key: str,
        _seal: object,
    ) -> None:
        if _seal is not _CANCELLATION_PREFLIGHT_SEAL:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.__command = command
        if (
            type(durable_state) is not SequentialHttpCancellationDurablePreflightState
            or durable_state is SequentialHttpCancellationDurablePreflightState.UNAVAILABLE
        ):
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self.__durable_state = durable_state
        self.__idempotency_input = _exact_cancellation_input(idempotency_input)
        self.__idempotency_key = validate_sequential_http_idempotency_key(idempotency_key)
        _require_cancellation_correlation(command, self.__idempotency_input)

    @property
    def idempotency_input(self) -> SequentialHttpCancelIdempotencyInput:
        return self.__idempotency_input

    @property
    def durable_state(self) -> SequentialHttpCancellationDurablePreflightState:
        return self.__durable_state

    def _command_for_control(self) -> SequentialHttpCancellationCommand:
        return self.__command

    def _require_fresh_reservation(
        self,
        reservation: SequentialHttpIdempotencyReservationEvidence,
    ) -> None:
        _require_fresh_reservation(
            reservation,
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            command_input=self.__idempotency_input,
            idempotency_key=self.__idempotency_key,
        )

    def __repr__(self) -> str:
        return "<SequentialHttpCancellationPreflight material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)


def _new_start_preflight(
    *,
    command: SequentialHttpStartCommand,
    idempotency_input: SequentialHttpStartIdempotencyInput,
    expected_idempotency_input: SequentialHttpStartIdempotencyInput,
    idempotency_key: str,
    verified_authority_scope: str,
) -> SequentialHttpStartPreflight:
    exact_input = _exact_start_input(idempotency_input)
    if (
        exact_input != _exact_start_input(expected_idempotency_input)
        or exact_input.authority_scope != verified_authority_scope
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return SequentialHttpStartPreflight(
        command=command,
        idempotency_input=exact_input,
        idempotency_key=idempotency_key,
        _seal=_START_PREFLIGHT_SEAL,
    )


def _new_response_construction_start_preflight(
    *,
    command: SequentialHttpResponseConstructionStartCommand,
    idempotency_input: SequentialHttpConstructionStartIdempotencyInput,
    expected_idempotency_input: SequentialHttpConstructionStartIdempotencyInput,
    idempotency_key: str,
    verified_authority_scope: str,
) -> SequentialHttpResponseConstructionStartPreflight:
    exact_input = _exact_response_construction_start_input(idempotency_input)
    if (
        exact_input != _exact_response_construction_start_input(expected_idempotency_input)
        or exact_input.authority_scope != verified_authority_scope
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return SequentialHttpResponseConstructionStartPreflight(
        command=command,
        idempotency_input=exact_input,
        idempotency_key=idempotency_key,
        _seal=_RESPONSE_CONSTRUCTION_START_PREFLIGHT_SEAL,
    )


def _new_cancellation_preflight(
    *,
    command: SequentialHttpCancellationCommand,
    idempotency_input: SequentialHttpCancelIdempotencyInput,
    expected_idempotency_input: SequentialHttpCancelIdempotencyInput,
    idempotency_key: str,
    verified_authority_scope: str,
    durable_state: SequentialHttpCancellationDurablePreflightState,
) -> SequentialHttpCancellationPreflight:
    exact_input = _exact_cancellation_input(idempotency_input)
    if (
        exact_input != _exact_cancellation_input(expected_idempotency_input)
        or exact_input.authority_scope != verified_authority_scope
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return SequentialHttpCancellationPreflight(
        command=command,
        durable_state=durable_state,
        idempotency_input=exact_input,
        idempotency_key=idempotency_key,
        _seal=_CANCELLATION_PREFLIGHT_SEAL,
    )


def _validated_start_key(
    command: SequentialHttpStartCommand,
    idempotency_key: str,
) -> str:
    if type(command) is not SequentialHttpStartCommand or type(idempotency_key) is not str:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    token = command.challenge_packet.challenge_token.to_transport_value().encode("ascii")
    supplied = idempotency_key.encode("utf-8")
    if hmac.compare_digest(token, supplied):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return validate_sequential_http_idempotency_key(idempotency_key)


def _validated_response_construction_start_key(
    command: SequentialHttpResponseConstructionStartCommand,
    idempotency_key: str,
) -> str:
    if (
        type(command) is not SequentialHttpResponseConstructionStartCommand
        or type(idempotency_key) is not str
    ):
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    token = command.challenge_packet.challenge_token.to_transport_value().encode("ascii")
    supplied = idempotency_key.encode("utf-8")
    if hmac.compare_digest(token, supplied):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return validate_sequential_http_idempotency_key(idempotency_key)


def _exact_start_input(value: object) -> SequentialHttpStartIdempotencyInput:
    if type(value) is not SequentialHttpStartIdempotencyInput:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    exact = SequentialHttpStartIdempotencyInput(value.payload)
    if exact != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def _exact_response_construction_start_input(
    value: object,
) -> SequentialHttpConstructionStartIdempotencyInput:
    if type(value) is not SequentialHttpConstructionStartIdempotencyInput:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    exact = SequentialHttpConstructionStartIdempotencyInput(value.payload)
    if exact != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def _exact_cancellation_input(value: object) -> SequentialHttpCancelIdempotencyInput:
    if type(value) is not SequentialHttpCancelIdempotencyInput:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    exact = SequentialHttpCancelIdempotencyInput(value.payload)
    if exact != value:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return value


def _require_start_correlation(
    command: SequentialHttpStartCommand,
    value: SequentialHttpStartIdempotencyInput,
) -> None:
    if command.challenge_packet.challenge_id != value.challenge_id:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)


def _require_response_construction_start_correlation(
    command: SequentialHttpResponseConstructionStartCommand,
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> None:
    if command.challenge_packet.challenge_id != value.challenge_id:
        raise ValueError(HTTP_OWNER_UNAVAILABLE)


def _require_cancellation_correlation(
    command: SequentialHttpCancellationCommand,
    value: SequentialHttpCancelIdempotencyInput,
) -> None:
    if (
        value.job_id != command.job_id
        or value.run_id != command.run_id
        or value.expected_delegation_revision != command.expected_delegation_revision
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)


def _require_fresh_reservation(
    value: object,
    *,
    namespace: AgentRunSequentialCommandNamespace,
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput,
    idempotency_key: str,
) -> None:
    if type(value) is not SequentialHttpIdempotencyReservationEvidence:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    value.__post_init__()
    if (
        value.namespace is not namespace
        or not value.is_fresh
        or value.command_input != command_input
        or not hmac.compare_digest(
            value.requested_idempotency_key.encode("utf-8"),
            idempotency_key.encode("utf-8"),
        )
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)


def _require_fresh_response_construction_reservation(
    value: object,
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    idempotency_key: str,
) -> None:
    if not _response_construction_reservation_is_exact(value):
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    assert type(value) is SequentialHttpConstructionIdempotencyReservationEvidence
    if (
        value.namespace is not AgentRunSequentialCommandNamespace.START
        or not value.is_fresh
        or value.command_input != command_input
        or not hmac.compare_digest(
            value.requested_idempotency_key.encode("utf-8"),
            idempotency_key.encode("utf-8"),
        )
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)


def _response_construction_reservation_is_exact(value: object) -> bool:
    if type(value) is not SequentialHttpConstructionIdempotencyReservationEvidence:
        return False
    try:
        with value._terminal_lock:
            if value._terminal_attempted:
                return False
            _validate_construction_reservation_evidence(value)
    except Exception:
        return False
    return True


__all__ = (
    "SequentialHttpCancellationPreflight",
    "SequentialHttpResponseConstructionStartPreflight",
    "SequentialHttpStartPreflight",
)
