"""Exact ADR-125 HTTP reservation and terminal-row custody."""

from __future__ import annotations

from dataclasses import InitVar, dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SEQUENTIAL_HTTP_START_COMMAND_NAME,
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyUnavailableError,
    SequentialHttpIdempotencyValidationError,
    sequential_http_idempotency_window,
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    read_command_idempotency,
    reserve_command_idempotency,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
    sequential_http_construction_start_request_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_START_FAILURE_CATEGORY = "agent_run_sequential_start"
_RESERVATION_EVIDENCE_SEAL = object()
_TERMINAL_EVIDENCE_SEAL = object()

_KNOWN_FAILURE_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
        AgentRunSequentialResponseConstructionCommandResultState.CANCELLED,
        AgentRunSequentialResponseConstructionCommandResultState.FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD,
    }
)


class SequentialHttpConstructionIdempotencyReservationEvidence:
    """Exact v2 reservation with one process-local terminal-attempt gate."""

    __slots__ = (
        "_command_input",
        "_coordinator_identity",
        "_request_digest",
        "_requested_at",
        "_requested_expires_at",
        "_requested_idempotency_key",
        "_reservation",
        "_scope",
        "_terminal_attempted",
        "_terminal_lock",
    )

    def __init__(
        self,
        *,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        coordinator_identity: object,
        scope: CommandIdempotencyScope,
        request_digest: str,
        requested_at: str,
        requested_expires_at: str,
        requested_idempotency_key: str,
        reservation: CommandIdempotencyReservationResult,
        _seal: object,
    ) -> None:
        if _seal is not _RESERVATION_EVIDENCE_SEAL:
            raise SequentialHttpIdempotencyValidationError(
                "construction reservation evidence requires an exact reservation."
            )
        self._command_input = command_input
        self._coordinator_identity = coordinator_identity
        self._scope = scope
        self._request_digest = request_digest
        self._requested_at = requested_at
        self._requested_expires_at = requested_expires_at
        self._requested_idempotency_key = requested_idempotency_key
        self._reservation = reservation
        self._terminal_lock = Lock()
        self._terminal_attempted = False
        _validate_reservation_evidence(self)

    @property
    def namespace(self) -> AgentRunSequentialCommandNamespace:
        return AgentRunSequentialCommandNamespace.START

    @property
    def command_input(self) -> SequentialHttpConstructionStartIdempotencyInput:
        return self._command_input

    @property
    def scope(self) -> CommandIdempotencyScope:
        return self._scope

    @property
    def request_digest(self) -> str:
        return self._request_digest

    @property
    def requested_at(self) -> str:
        return self._requested_at

    @property
    def requested_expires_at(self) -> str:
        return self._requested_expires_at

    @property
    def requested_idempotency_key(self) -> str:
        return self._requested_idempotency_key

    @property
    def reservation(self) -> CommandIdempotencyReservationResult:
        return self._reservation

    @property
    def state(self) -> CommandIdempotencyReservationState:
        return self._reservation.state

    @property
    def record(self) -> CommandIdempotencyRecord:
        return self._reservation.record

    @property
    def is_fresh(self) -> bool:
        return self.state is CommandIdempotencyReservationState.RESERVED

    @property
    def challenge_id(self) -> str:
        return self._command_input.challenge_id

    @property
    def invocation_id(self) -> str:
        return self._command_input.invocation_id

    def _burn_terminal_attempt(self) -> None:
        _validate_reservation_evidence(self)
        with self._terminal_lock:
            if not self.is_fresh or self._terminal_attempted:
                raise SequentialHttpIdempotencyValidationError(
                    "construction terminal attempt is unavailable."
                )
            self._terminal_attempted = True

    def __repr__(self) -> str:
        try:
            state = self.state.value
        except Exception:
            state = "invalid"
        return f"<SequentialHttpConstructionIdempotencyReservationEvidence state={state!r}>"

    def __copy__(self) -> NoReturn:
        raise TypeError("construction reservation evidence is noncopyable.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("construction reservation evidence is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("construction reservation evidence is nonserializable.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("construction reservation evidence is nonserializable.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpConstructionIdempotencyTerminalEvidence:
    """Proof of a strict terminal readback, or conservative uncertainty."""

    requested_disposition: SequentialHttpFreshRowDisposition
    disposition: SequentialHttpFreshRowDisposition
    registry_write_attempted: bool
    strict_readback_attempted: bool
    finalization_proven: bool
    _seal: InitVar[object]
    record: CommandIdempotencyRecord | None = field(default=None, repr=False)

    def __post_init__(self, _seal: object) -> None:
        if _seal is not _TERMINAL_EVIDENCE_SEAL:
            raise SequentialHttpIdempotencyValidationError(
                "construction terminal evidence requires an exact terminal attempt."
            )
        if (
            type(self.requested_disposition) is not SequentialHttpFreshRowDisposition
            or type(self.disposition) is not SequentialHttpFreshRowDisposition
            or self.requested_disposition
            not in {
                SequentialHttpFreshRowDisposition.COMPLETED,
                SequentialHttpFreshRowDisposition.FAILED,
            }
            or type(self.registry_write_attempted) is not bool
            or type(self.strict_readback_attempted) is not bool
            or type(self.finalization_proven) is not bool
        ):
            raise SequentialHttpIdempotencyValidationError(
                "construction terminal evidence is invalid."
            )
        if self.finalization_proven:
            expected_state = CommandIdempotencyRecordState(self.requested_disposition.value)
            if (
                self.disposition is not self.requested_disposition
                or not self.registry_write_attempted
                or not self.strict_readback_attempted
                or type(self.record) is not CommandIdempotencyRecord
                or self.record.state is not expected_state
            ):
                raise SequentialHttpIdempotencyValidationError(
                    "proven construction terminal evidence is invalid."
                )
        elif (
            self.disposition is not SequentialHttpFreshRowDisposition.IN_PROGRESS
            or not self.registry_write_attempted
            or self.record is not None
        ):
            raise SequentialHttpIdempotencyValidationError(
                "unproven construction terminal evidence is invalid."
            )

    @property
    def release_claim_proven(self) -> bool:
        return (
            self.finalization_proven
            and self.disposition is SequentialHttpFreshRowDisposition.COMPLETED
        )

    @property
    def namespace(self) -> AgentRunSequentialCommandNamespace:
        return AgentRunSequentialCommandNamespace.START

    def __repr__(self) -> str:
        return (
            "<SequentialHttpConstructionIdempotencyTerminalEvidence "
            f"disposition={self.disposition.value!r} proven={self.finalization_proven!r}>"
        )

    def __copy__(self) -> NoReturn:
        raise TypeError("construction terminal evidence is noncopyable.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("construction terminal evidence is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("construction terminal evidence is nonserializable.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("construction terminal evidence is nonserializable.")


def reserve_construction_start(
    *,
    storage_provider: ConversationStorageProvider,
    coordinator_identity: object,
    value: SequentialHttpConstructionStartIdempotencyInput,
    idempotency_key: str,
    now: str,
) -> SequentialHttpConstructionIdempotencyReservationEvidence:
    exact = _exact_input(value)
    exact_key = validate_sequential_http_idempotency_key(idempotency_key)
    exact_now, expires_at = sequential_http_idempotency_window(now)
    scope = sequential_http_construction_start_idempotency_scope(exact)
    request_digest = sequential_http_construction_start_request_digest(exact)
    reservation: CommandIdempotencyReservationResult | None = None
    reservation_failed = False
    try:
        reservation = reserve_command_idempotency(
            storage_provider=storage_provider,
            scope=scope,
            idempotency_key=exact_key,
            request_digest=request_digest,
            selected_provider_id=None,
            invocation_id=exact.invocation_id,
            now=exact_now,
            expires_at=expires_at,
        )
    except CommandIdempotencyCommandError:
        reservation_failed = True
    if reservation_failed or reservation is None:
        del storage_provider, value, exact, scope, reservation
        raise SequentialHttpIdempotencyUnavailableError
    evidence: SequentialHttpConstructionIdempotencyReservationEvidence | None = None
    evidence_failed = False
    try:
        evidence = SequentialHttpConstructionIdempotencyReservationEvidence(
            command_input=exact,
            coordinator_identity=coordinator_identity,
            scope=scope,
            request_digest=request_digest,
            requested_at=exact_now,
            requested_expires_at=expires_at,
            requested_idempotency_key=exact_key,
            reservation=reservation,
            _seal=_RESERVATION_EVIDENCE_SEAL,
        )
    except Exception:
        evidence_failed = True
    if evidence_failed or evidence is None:
        del storage_provider, value, exact, scope, reservation
        raise SequentialHttpIdempotencyUnavailableError
    return evidence


def claim_construction_start_release(
    *,
    storage_provider: ConversationStorageProvider,
    coordinator_identity: object,
    reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
    now: str,
) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
    return _terminalize(
        storage_provider=storage_provider,
        coordinator_identity=coordinator_identity,
        reservation=reservation,
        disposition=SequentialHttpFreshRowDisposition.COMPLETED,
        failure_state=None,
        now=now,
    )


def fail_construction_start(
    *,
    storage_provider: ConversationStorageProvider,
    coordinator_identity: object,
    reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
    failure_state: AgentRunSequentialResponseConstructionCommandResultState,
    now: str,
) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
    if (
        type(failure_state) is not AgentRunSequentialResponseConstructionCommandResultState
        or failure_state not in _KNOWN_FAILURE_STATES
    ):
        raise SequentialHttpIdempotencyValidationError(
            "construction start failure state is not a known pre-claim failure."
        )
    return _terminalize(
        storage_provider=storage_provider,
        coordinator_identity=coordinator_identity,
        reservation=reservation,
        disposition=SequentialHttpFreshRowDisposition.FAILED,
        failure_state=failure_state,
        now=now,
    )


def sequential_http_construction_start_idempotency_scope(
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> CommandIdempotencyScope:
    exact = _exact_input(value)
    return CommandIdempotencyScope(
        command_name=SEQUENTIAL_HTTP_START_COMMAND_NAME,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=exact.authority_scope,
        caller_plugin_id=None,
        capability_name=None,
        requested_provider_id=None,
        profile_namespace=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    )


def _terminalize(
    *,
    storage_provider: ConversationStorageProvider,
    coordinator_identity: object,
    reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
    disposition: SequentialHttpFreshRowDisposition,
    failure_state: AgentRunSequentialResponseConstructionCommandResultState | None,
    now: str,
) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
    if type(reservation) is not SequentialHttpConstructionIdempotencyReservationEvidence:
        raise SequentialHttpIdempotencyValidationError(
            "construction terminal attempt requires exact reservation evidence."
        )
    _validate_reservation_evidence(reservation)
    if coordinator_identity is not reservation._coordinator_identity:
        raise SequentialHttpIdempotencyValidationError(
            "construction reservation belongs to another coordinator."
        )
    exact_now = _nondecreasing_timestamp(now, earliest=reservation.record.updated_at)
    expected = _expected_terminal_record(
        reservation=reservation,
        disposition=disposition,
        failure_state=failure_state,
        now=exact_now,
    )
    reservation._burn_terminal_attempt()
    try:
        if disposition is SequentialHttpFreshRowDisposition.COMPLETED:
            returned = complete_command_idempotency(
                storage_provider=storage_provider,
                expected_reservation=reservation.record,
                scope=reservation.scope,
                idempotency_key=reservation.record.idempotency_key,
                selected_provider_id=None,
                invocation_id=reservation.command_input.invocation_id,
                trace_event_id=None,
                trace_event_sequence=None,
                now=exact_now,
            )
        else:
            assert failure_state is not None
            returned = fail_command_idempotency(
                storage_provider=storage_provider,
                expected_reservation=reservation.record,
                scope=reservation.scope,
                idempotency_key=reservation.record.idempotency_key,
                selected_provider_id=None,
                invocation_id=reservation.command_input.invocation_id,
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category=_START_FAILURE_CATEGORY,
                failure_reason=failure_state.value,
                now=exact_now,
            )
    except Exception:
        return _unproven(disposition=disposition, strict_readback_attempted=False)

    returned_exact = type(returned) is CommandIdempotencyRecord and returned == expected
    try:
        readback = read_command_idempotency(
            storage_provider=storage_provider,
            scope=reservation.scope,
            idempotency_key=reservation.record.idempotency_key,
        )
    except Exception:
        return _unproven(disposition=disposition, strict_readback_attempted=True)
    if not returned_exact or type(readback) is not CommandIdempotencyRecord or readback != expected:
        return _unproven(disposition=disposition, strict_readback_attempted=True)
    return SequentialHttpConstructionIdempotencyTerminalEvidence(
        requested_disposition=disposition,
        disposition=disposition,
        registry_write_attempted=True,
        strict_readback_attempted=True,
        finalization_proven=True,
        record=readback,
        _seal=_TERMINAL_EVIDENCE_SEAL,
    )


def _unproven(
    *,
    disposition: SequentialHttpFreshRowDisposition,
    strict_readback_attempted: bool,
) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
    return SequentialHttpConstructionIdempotencyTerminalEvidence(
        requested_disposition=disposition,
        disposition=SequentialHttpFreshRowDisposition.IN_PROGRESS,
        registry_write_attempted=True,
        strict_readback_attempted=strict_readback_attempted,
        finalization_proven=False,
        record=None,
        _seal=_TERMINAL_EVIDENCE_SEAL,
    )


def _expected_terminal_record(
    *,
    reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
    disposition: SequentialHttpFreshRowDisposition,
    failure_state: AgentRunSequentialResponseConstructionCommandResultState | None,
    now: str,
) -> CommandIdempotencyRecord:
    if disposition is SequentialHttpFreshRowDisposition.COMPLETED:
        state = CommandIdempotencyRecordState.COMPLETED
        failure_category = None
        failure_reason = None
        if failure_state is not None:
            raise SequentialHttpIdempotencyValidationError(
                "completed construction release cannot carry a failure state."
            )
    elif disposition is SequentialHttpFreshRowDisposition.FAILED:
        state = CommandIdempotencyRecordState.FAILED
        failure_category = _START_FAILURE_CATEGORY
        if failure_state not in _KNOWN_FAILURE_STATES:
            raise SequentialHttpIdempotencyValidationError(
                "failed construction finalization requires a known failure state."
            )
        assert failure_state is not None
        failure_reason = failure_state.value
    else:
        raise SequentialHttpIdempotencyValidationError(
            "construction terminal disposition is invalid."
        )
    record = reservation.record
    return CommandIdempotencyRecord(
        scope=reservation.scope,
        idempotency_key=record.idempotency_key,
        request_digest=record.request_digest,
        state=state,
        selected_provider_id=None,
        invocation_id=reservation.command_input.invocation_id,
        trace_event_id=None,
        trace_event_sequence=None,
        failure_category=failure_category,
        failure_reason=failure_reason,
        created_at=record.created_at,
        updated_at=now,
        expires_at=record.expires_at,
    )


def _validate_reservation_evidence(
    value: SequentialHttpConstructionIdempotencyReservationEvidence,
) -> None:
    failure = _reservation_evidence_failure(value)
    del value
    if failure is not None:
        raise SequentialHttpIdempotencyValidationError(failure)


def _reservation_evidence_failure(
    value: SequentialHttpConstructionIdempotencyReservationEvidence,
) -> str | None:
    try:
        exact_input = _exact_input(value._command_input)
        expected_scope = sequential_http_construction_start_idempotency_scope(exact_input)
        expected_digest = sequential_http_construction_start_request_digest(exact_input)
        exact_key = validate_sequential_http_idempotency_key(value._requested_idempotency_key)
        requested_at, _ = _canonical_timestamp("requested_at", value._requested_at)
        requested_expires_at, _ = _canonical_timestamp(
            "requested_expires_at", value._requested_expires_at
        )
        if sequential_http_idempotency_window(requested_at) != (
            requested_at,
            requested_expires_at,
        ):
            raise ValueError
        reconstructed = _reconstruct_reservation(value._reservation)
        record = reconstructed.record
        created_at, created_value = _canonical_timestamp("created_at", record.created_at)
        _, updated_value = _canonical_timestamp("updated_at", record.updated_at)
        expires_at, _ = _canonical_timestamp("expires_at", record.expires_at)
        if (
            exact_input != value._command_input
            or value._scope != expected_scope
            or value._request_digest != expected_digest
            or reconstructed != value._reservation
            or record.scope != expected_scope
            or record.idempotency_key != exact_key
            or record.selected_provider_id is not None
            or updated_value < created_value
            or sequential_http_idempotency_window(created_at) != (created_at, expires_at)
        ):
            return "construction reservation evidence drifted."
        if value.state is CommandIdempotencyReservationState.CONFLICT:
            if record.request_digest == expected_digest:
                return "construction conflict retained the requested digest."
            return None
        if (
            record.request_digest != expected_digest
            or record.invocation_id != exact_input.invocation_id
        ):
            return "construction reservation identity drifted."
        if value.is_fresh and (
            record.state is not CommandIdempotencyRecordState.IN_PROGRESS
            or record.created_at != requested_at
            or record.updated_at != requested_at
            or record.expires_at != requested_expires_at
            or record.trace_event_id is not None
            or record.trace_event_sequence is not None
            or record.failure_category is not None
            or record.failure_reason is not None
        ):
            return "fresh construction reservation evidence is inexact."
    except Exception:
        return "construction reservation evidence cannot be reconstructed."
    return None


def _reconstruct_reservation(
    value: CommandIdempotencyReservationResult,
) -> CommandIdempotencyReservationResult:
    if type(value) is not CommandIdempotencyReservationResult:
        raise CommandIdempotencyValidationError("reservation result is invalid.")
    record = value.record
    if type(record) is not CommandIdempotencyRecord:
        raise CommandIdempotencyValidationError("reservation record is invalid.")
    scope = record.scope
    if type(scope) is not CommandIdempotencyScope:
        raise CommandIdempotencyValidationError("reservation scope is invalid.")
    reconstructed_scope = CommandIdempotencyScope(
        command_name=scope.command_name,
        command_origin=scope.command_origin,
        authority_scope=scope.authority_scope,
        caller_plugin_id=scope.caller_plugin_id,
        capability_name=scope.capability_name,
        requested_provider_id=scope.requested_provider_id,
        profile_namespace=scope.profile_namespace,
    )
    reconstructed_record = CommandIdempotencyRecord(
        scope=reconstructed_scope,
        idempotency_key=record.idempotency_key,
        request_digest=record.request_digest,
        state=record.state,
        selected_provider_id=record.selected_provider_id,
        invocation_id=record.invocation_id,
        trace_event_id=record.trace_event_id,
        trace_event_sequence=record.trace_event_sequence,
        failure_category=record.failure_category,
        failure_reason=record.failure_reason,
        created_at=record.created_at,
        updated_at=record.updated_at,
        expires_at=record.expires_at,
    )
    return CommandIdempotencyReservationResult(
        state=value.state,
        record=reconstructed_record,
        reason=value.reason,
    )


def _exact_input(
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> SequentialHttpConstructionStartIdempotencyInput:
    if type(value) is not SequentialHttpConstructionStartIdempotencyInput:
        raise SequentialHttpIdempotencyValidationError(
            "HTTP construction start input must be exact."
        )
    exact = SequentialHttpConstructionStartIdempotencyInput(value.payload)
    if exact != value:
        raise SequentialHttpIdempotencyValidationError("HTTP construction start input drifted.")
    return exact


def _nondecreasing_timestamp(value: str, *, earliest: str) -> str:
    normalized, timestamp = _canonical_timestamp("now", value)
    _, earliest_value = _canonical_timestamp("earliest", earliest)
    if timestamp < earliest_value:
        raise SequentialHttpIdempotencyValidationError(
            "now precedes the current construction reservation timestamp."
        )
    return normalized


def _canonical_timestamp(field_name: str, value: str) -> tuple[str, datetime]:
    if type(value) is not str:
        value = None  # type: ignore[assignment]
        raise SequentialHttpIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    parsed: datetime | None = None
    invalid = False
    try:
        parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        invalid = True
    if invalid or parsed is None:
        value = parsed = None  # type: ignore[assignment]
        raise SequentialHttpIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from None
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        value = parsed = None  # type: ignore[assignment]
        raise SequentialHttpIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    return value, parsed


__all__ = (
    "SequentialHttpConstructionIdempotencyReservationEvidence",
    "SequentialHttpConstructionIdempotencyTerminalEvidence",
    "sequential_http_construction_start_idempotency_scope",
)
