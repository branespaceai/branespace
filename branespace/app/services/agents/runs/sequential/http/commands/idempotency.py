"""Transport-neutral HTTP idempotency custody for ADR-123 sequential commands."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpConstructionStartIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
    sequential_http_cancel_request_digest,
    sequential_http_start_request_digest,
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
    validate_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
        SequentialHttpConstructionIdempotencyReservationEvidence,
        SequentialHttpConstructionIdempotencyTerminalEvidence,
    )
    from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
        AgentRunSequentialResponseConstructionCommandResultState,
    )

SEQUENTIAL_HTTP_START_COMMAND_NAME = "kernel.agent_runs.invoke"
SEQUENTIAL_HTTP_CANCEL_COMMAND_NAME = "kernel.agent_runs.cancel_sequential"
SEQUENTIAL_HTTP_IDEMPOTENCY_TTL_SECONDS = 86_400

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_CHALLENGE_TOKEN_SHAPED_KEY = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_START_FAILURE_CATEGORY = "agent_run_sequential_start"
_CANCELLATION_FAILURE_CATEGORY = "agent_run_sequential_cancellation"
_RESERVATION_EVIDENCE_SEAL = object()
_FINALIZATION_EVIDENCE_SEAL = object()


class SequentialHttpStartFreshOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ALREADY_RUNNING = "already_running"
    ALREADY_TERMINAL = "already_terminal"
    CHALLENGE_EXPIRED = "challenge_expired"
    PROVEN_PRECONSUMPTION_ROLLBACK = "proven_preconsumption_rollback"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialHttpCancellationFreshOutcome(StrEnum):
    CANCELLED = "cancelled"
    CANCELLATION_IN_PROGRESS = "cancellation_in_progress"
    REVISION_CONFLICT = "revision_conflict"
    ALREADY_TERMINAL = "already_terminal"
    PROVEN_NO_EFFECT_ROLLBACK = "proven_no_effect_rollback"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


class SequentialHttpFreshRowDisposition(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    IN_PROGRESS = "in_progress"


class SequentialHttpIdempotencyValidationError(ValueError):
    """Raised before registry access when idempotency evidence is not exact."""


class SequentialHttpIdempotencyUnavailableError(RuntimeError):
    """Raised without persistence detail when reservation cannot be classified."""

    def __init__(self) -> None:
        super().__init__("sequential HTTP idempotency is unavailable.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpIdempotencyReservationEvidence:
    """Closed reserve-or-classify evidence; only ``reserved`` may own effects."""

    namespace: AgentRunSequentialCommandNamespace
    scope: CommandIdempotencyScope
    request_digest: str
    requested_at: str
    requested_expires_at: str
    requested_idempotency_key: str = field(repr=False)
    command_input: SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput = (
        field(repr=False)
    )
    reservation: CommandIdempotencyReservationResult = field(repr=False)
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _RESERVATION_EVIDENCE_SEAL:
            raise SequentialHttpIdempotencyValidationError(
                "reservation evidence requires a coordinator reservation."
            )
        _validate_reservation_evidence(self)

    @property
    def state(self) -> CommandIdempotencyReservationState:
        return self.reservation.state

    @property
    def record(self) -> CommandIdempotencyRecord:
        return self.reservation.record

    @property
    def is_fresh(self) -> bool:
        return self.state is CommandIdempotencyReservationState.RESERVED

    @property
    def challenge_id(self) -> str | None:
        if type(self.command_input) is SequentialHttpStartIdempotencyInput:
            return self.command_input.challenge_id
        return None

    @property
    def invocation_id(self) -> str | None:
        if type(self.command_input) is SequentialHttpStartIdempotencyInput:
            return self.command_input.invocation_id
        return None

    def __repr__(self) -> str:
        return (
            "<SequentialHttpIdempotencyReservationEvidence "
            f"namespace={self.namespace.value!r} state={self.state.value!r}>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpIdempotencyFinalizationEvidence:
    """Exact proven finalization or conservative in-progress treatment."""

    namespace: AgentRunSequentialCommandNamespace
    requested_disposition: SequentialHttpFreshRowDisposition
    disposition: SequentialHttpFreshRowDisposition
    registry_write_attempted: bool
    finalization_proven: bool
    record: CommandIdempotencyRecord | None = field(default=None, repr=False)
    _seal: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _FINALIZATION_EVIDENCE_SEAL:
            raise SequentialHttpIdempotencyValidationError(
                "finalization evidence requires a coordinator disposition."
            )
        _validate_finalization_evidence(self)

    def __repr__(self) -> str:
        return (
            "<SequentialHttpIdempotencyFinalizationEvidence "
            f"namespace={self.namespace.value!r} disposition={self.disposition.value!r} "
            f"proven={self.finalization_proven!r}>"
        )


class SequentialHttpIdempotencyCoordinator:
    """Reserve/classify and finalize without owning a Run or public result."""

    __slots__ = ("_construction_identity", "_storage_provider")

    def __init__(self, *, storage_provider: ConversationStorageProvider) -> None:
        if storage_provider is None:
            raise TypeError("sequential command receipts require a storage provider.")
        self._storage_provider = storage_provider
        self._construction_identity = object()

    def reserve_start(
        self,
        *,
        value: SequentialHttpStartIdempotencyInput,
        idempotency_key: str,
        now: str,
    ) -> SequentialHttpIdempotencyReservationEvidence:
        exact = _exact_start_input(value)
        return self._reserve(
            namespace=AgentRunSequentialCommandNamespace.START,
            command_input=exact,
            scope=sequential_http_start_idempotency_scope(exact),
            request_digest=sequential_http_start_request_digest(exact),
            idempotency_key=idempotency_key,
            now=now,
            registry_invocation_id=exact.invocation_id,
        )

    def reserve_construction_start(
        self,
        *,
        value: SequentialHttpConstructionStartIdempotencyInput,
        idempotency_key: str,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyReservationEvidence:
        from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
            reserve_construction_start,
        )

        return reserve_construction_start(
            storage_provider=self._storage_provider,
            coordinator_identity=self._construction_identity,
            value=value,
            idempotency_key=idempotency_key,
            now=now,
        )

    def claim_construction_start_release(
        self,
        *,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
        from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
            claim_construction_start_release,
        )

        return claim_construction_start_release(
            storage_provider=self._storage_provider,
            coordinator_identity=self._construction_identity,
            reservation=reservation,
            now=now,
        )

    def fail_construction_start(
        self,
        *,
        reservation: SequentialHttpConstructionIdempotencyReservationEvidence,
        failure_state: AgentRunSequentialResponseConstructionCommandResultState,
        now: str,
    ) -> SequentialHttpConstructionIdempotencyTerminalEvidence:
        from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
            fail_construction_start,
        )

        return fail_construction_start(
            storage_provider=self._storage_provider,
            coordinator_identity=self._construction_identity,
            reservation=reservation,
            failure_state=failure_state,
            now=now,
        )

    def reserve_cancellation(
        self,
        *,
        value: SequentialHttpCancelIdempotencyInput,
        idempotency_key: str,
        now: str,
    ) -> SequentialHttpIdempotencyReservationEvidence:
        exact = _exact_cancel_input(value)
        return self._reserve(
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            command_input=exact,
            scope=sequential_http_cancellation_idempotency_scope(exact),
            request_digest=sequential_http_cancel_request_digest(exact),
            idempotency_key=idempotency_key,
            now=now,
            registry_invocation_id=None,
        )

    def finalize_start(
        self,
        *,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        outcome: SequentialHttpStartFreshOutcome,
        now: str,
    ) -> SequentialHttpIdempotencyFinalizationEvidence:
        exact = _fresh_evidence(
            reservation,
            namespace=AgentRunSequentialCommandNamespace.START,
        )
        if type(outcome) is not SequentialHttpStartFreshOutcome:
            raise SequentialHttpIdempotencyValidationError("start outcome is unsupported.")
        return self._finalize(
            reservation=exact,
            disposition=sequential_http_start_fresh_row_disposition(outcome),
            failure_category=_START_FAILURE_CATEGORY,
            failure_reason=outcome.value,
            now=now,
        )

    def finalize_cancellation(
        self,
        *,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        outcome: SequentialHttpCancellationFreshOutcome,
        now: str,
    ) -> SequentialHttpIdempotencyFinalizationEvidence:
        exact = _fresh_evidence(
            reservation,
            namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
        )
        if type(outcome) is not SequentialHttpCancellationFreshOutcome:
            raise SequentialHttpIdempotencyValidationError("cancellation outcome is unsupported.")
        return self._finalize(
            reservation=exact,
            disposition=sequential_http_cancellation_fresh_row_disposition(outcome),
            failure_category=_CANCELLATION_FAILURE_CATEGORY,
            failure_reason=outcome.value,
            now=now,
        )

    def _reserve(
        self,
        *,
        namespace: AgentRunSequentialCommandNamespace,
        command_input: (SequentialHttpStartIdempotencyInput | SequentialHttpCancelIdempotencyInput),
        scope: CommandIdempotencyScope,
        request_digest: str,
        idempotency_key: str,
        now: str,
        registry_invocation_id: str | None,
    ) -> SequentialHttpIdempotencyReservationEvidence:
        exact_key = validate_sequential_http_idempotency_key(idempotency_key)
        exact_now, expires_at = sequential_http_idempotency_window(now)
        try:
            reservation = reserve_command_idempotency(
                storage_provider=self._storage_provider,
                scope=scope,
                idempotency_key=exact_key,
                request_digest=request_digest,
                selected_provider_id=None,
                invocation_id=registry_invocation_id,
                now=exact_now,
                expires_at=expires_at,
            )
        except CommandIdempotencyCommandError:
            raise SequentialHttpIdempotencyUnavailableError from None
        return SequentialHttpIdempotencyReservationEvidence(
            namespace=namespace,
            scope=scope,
            request_digest=request_digest,
            requested_at=exact_now,
            requested_expires_at=expires_at,
            requested_idempotency_key=exact_key,
            command_input=command_input,
            reservation=reservation,
            _seal=_RESERVATION_EVIDENCE_SEAL,
        )

    def _finalize(
        self,
        *,
        reservation: SequentialHttpIdempotencyReservationEvidence,
        disposition: SequentialHttpFreshRowDisposition,
        failure_category: str,
        failure_reason: str,
        now: str,
    ) -> SequentialHttpIdempotencyFinalizationEvidence:
        exact_now = _nondecreasing_timestamp(
            now,
            earliest=reservation.record.updated_at,
        )
        if disposition is SequentialHttpFreshRowDisposition.IN_PROGRESS:
            return SequentialHttpIdempotencyFinalizationEvidence(
                namespace=reservation.namespace,
                requested_disposition=disposition,
                disposition=disposition,
                registry_write_attempted=False,
                finalization_proven=False,
                record=None,
                _seal=_FINALIZATION_EVIDENCE_SEAL,
            )
        try:
            if disposition is SequentialHttpFreshRowDisposition.COMPLETED:
                record = complete_command_idempotency(
                    storage_provider=self._storage_provider,
                    expected_reservation=reservation.record,
                    scope=reservation.scope,
                    idempotency_key=reservation.record.idempotency_key,
                    selected_provider_id=None,
                    invocation_id=reservation.record.invocation_id,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now=exact_now,
                )
            elif disposition is SequentialHttpFreshRowDisposition.FAILED:
                record = fail_command_idempotency(
                    storage_provider=self._storage_provider,
                    expected_reservation=reservation.record,
                    scope=reservation.scope,
                    idempotency_key=reservation.record.idempotency_key,
                    selected_provider_id=None,
                    invocation_id=reservation.record.invocation_id,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    failure_category=failure_category,
                    failure_reason=failure_reason,
                    now=exact_now,
                )
            else:  # pragma: no cover - closed enum
                raise SequentialHttpIdempotencyValidationError(
                    "fresh-row disposition is unsupported."
                )
            _validate_final_record(
                record,
                reservation=reservation,
                disposition=disposition,
                now=exact_now,
                failure_category=failure_category,
                failure_reason=failure_reason,
            )
        except CommandIdempotencyCommandError, SequentialHttpIdempotencyValidationError:
            return SequentialHttpIdempotencyFinalizationEvidence(
                namespace=reservation.namespace,
                requested_disposition=disposition,
                disposition=SequentialHttpFreshRowDisposition.IN_PROGRESS,
                registry_write_attempted=True,
                finalization_proven=False,
                record=None,
                _seal=_FINALIZATION_EVIDENCE_SEAL,
            )
        return SequentialHttpIdempotencyFinalizationEvidence(
            namespace=reservation.namespace,
            requested_disposition=disposition,
            disposition=disposition,
            registry_write_attempted=True,
            finalization_proven=True,
            record=record,
            _seal=_FINALIZATION_EVIDENCE_SEAL,
        )


def sequential_http_start_idempotency_scope(
    value: SequentialHttpStartIdempotencyInput,
) -> CommandIdempotencyScope:
    exact = _exact_start_input(value)
    return _scope(
        command_name=SEQUENTIAL_HTTP_START_COMMAND_NAME,
        authority_scope=exact.authority_scope,
    )


def sequential_http_cancellation_idempotency_scope(
    value: SequentialHttpCancelIdempotencyInput,
) -> CommandIdempotencyScope:
    exact = _exact_cancel_input(value)
    return _scope(
        command_name=SEQUENTIAL_HTTP_CANCEL_COMMAND_NAME,
        authority_scope=exact.authority_scope,
    )


def sequential_http_start_fresh_row_disposition(
    outcome: SequentialHttpStartFreshOutcome,
) -> SequentialHttpFreshRowDisposition:
    if type(outcome) is not SequentialHttpStartFreshOutcome:
        raise SequentialHttpIdempotencyValidationError("start outcome is unsupported.")
    if outcome is SequentialHttpStartFreshOutcome.SUCCEEDED:
        return SequentialHttpFreshRowDisposition.COMPLETED
    if outcome is SequentialHttpStartFreshOutcome.OUTCOME_UNKNOWN:
        return SequentialHttpFreshRowDisposition.IN_PROGRESS
    return SequentialHttpFreshRowDisposition.FAILED


def sequential_http_cancellation_fresh_row_disposition(
    outcome: SequentialHttpCancellationFreshOutcome,
) -> SequentialHttpFreshRowDisposition:
    if type(outcome) is not SequentialHttpCancellationFreshOutcome:
        raise SequentialHttpIdempotencyValidationError("cancellation outcome is unsupported.")
    if outcome is SequentialHttpCancellationFreshOutcome.CANCELLED:
        return SequentialHttpFreshRowDisposition.COMPLETED
    if outcome is SequentialHttpCancellationFreshOutcome.OUTCOME_UNKNOWN:
        return SequentialHttpFreshRowDisposition.IN_PROGRESS
    return SequentialHttpFreshRowDisposition.FAILED


def sequential_http_idempotency_window(now: str) -> tuple[str, str]:
    exact_now, now_value = _canonical_timestamp("now", now)
    expires_at = now_value + timedelta(seconds=SEQUENTIAL_HTTP_IDEMPOTENCY_TTL_SECONDS)
    return exact_now, expires_at.strftime(_CANONICAL_TIMESTAMP_FORMAT)


def validate_sequential_http_idempotency_key(value: str) -> str:
    if type(value) is str and _CHALLENGE_TOKEN_SHAPED_KEY.fullmatch(value) is not None:
        raise SequentialHttpIdempotencyValidationError(
            "idempotency_key must not occupy the challenge-token namespace."
        )
    try:
        return validate_idempotency_key(value)
    except CommandIdempotencyValidationError as exc:
        raise SequentialHttpIdempotencyValidationError(str(exc)) from exc


def _scope(*, command_name: str, authority_scope: str) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        caller_plugin_id=None,
        capability_name=None,
        requested_provider_id=None,
        profile_namespace=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    )


def _exact_start_input(
    value: SequentialHttpStartIdempotencyInput,
) -> SequentialHttpStartIdempotencyInput:
    if type(value) is not SequentialHttpStartIdempotencyInput:
        raise SequentialHttpIdempotencyValidationError("HTTP start input must be exact.")
    exact = SequentialHttpStartIdempotencyInput(value.payload)
    if exact != value:
        raise SequentialHttpIdempotencyValidationError("HTTP start input drifted.")
    return exact


def _exact_cancel_input(
    value: SequentialHttpCancelIdempotencyInput,
) -> SequentialHttpCancelIdempotencyInput:
    if type(value) is not SequentialHttpCancelIdempotencyInput:
        raise SequentialHttpIdempotencyValidationError("HTTP cancellation input must be exact.")
    exact = SequentialHttpCancelIdempotencyInput(value.payload)
    if exact != value:
        raise SequentialHttpIdempotencyValidationError("HTTP cancellation input drifted.")
    return exact


def _fresh_evidence(
    value: SequentialHttpIdempotencyReservationEvidence,
    *,
    namespace: AgentRunSequentialCommandNamespace,
) -> SequentialHttpIdempotencyReservationEvidence:
    if type(value) is not SequentialHttpIdempotencyReservationEvidence:
        raise SequentialHttpIdempotencyValidationError("fresh reservation evidence must be exact.")
    _validate_reservation_evidence(value)
    if value.namespace is not namespace or not value.is_fresh:
        raise SequentialHttpIdempotencyValidationError(
            "finalization requires the exact fresh namespace reservation."
        )
    return value


def _rebuild_reservation_record(
    record: CommandIdempotencyRecord, scope: CommandIdempotencyScope
) -> CommandIdempotencyRecord:
    """Rerun the scope and record constructors after the caller checks their exact types."""
    reconstructed_scope = CommandIdempotencyScope(
        command_name=scope.command_name,
        command_origin=scope.command_origin,
        authority_scope=scope.authority_scope,
        caller_plugin_id=scope.caller_plugin_id,
        capability_name=scope.capability_name,
        requested_provider_id=scope.requested_provider_id,
        profile_namespace=scope.profile_namespace,
    )
    return CommandIdempotencyRecord(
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


def _validate_reservation_evidence(
    value: SequentialHttpIdempotencyReservationEvidence,
) -> None:
    if type(value.namespace) is not AgentRunSequentialCommandNamespace:
        raise SequentialHttpIdempotencyValidationError("idempotency namespace is invalid.")
    if type(value.scope) is not CommandIdempotencyScope:
        raise SequentialHttpIdempotencyValidationError("idempotency scope is invalid.")
    requested_key = validate_sequential_http_idempotency_key(value.requested_idempotency_key)
    if value.namespace is AgentRunSequentialCommandNamespace.START:
        if type(value.command_input) is not SequentialHttpStartIdempotencyInput:
            raise SequentialHttpIdempotencyValidationError("start reservation input is invalid.")
        command_input = _exact_start_input(value.command_input)
        expected_scope = sequential_http_start_idempotency_scope(command_input)
        expected_digest = sequential_http_start_request_digest(command_input)
        expected_invocation_id = command_input.invocation_id
    else:
        if type(value.command_input) is not SequentialHttpCancelIdempotencyInput:
            raise SequentialHttpIdempotencyValidationError(
                "cancellation reservation input is invalid."
            )
        command_input = _exact_cancel_input(value.command_input)
        expected_scope = sequential_http_cancellation_idempotency_scope(command_input)
        expected_digest = sequential_http_cancel_request_digest(command_input)
        expected_invocation_id = None
    if value.scope != expected_scope or value.request_digest != expected_digest:
        raise SequentialHttpIdempotencyValidationError(
            "reservation input, scope, and digest are inconsistent."
        )
    try:
        validate_digest(value.request_digest)
    except CommandIdempotencyValidationError as exc:
        raise SequentialHttpIdempotencyValidationError(str(exc)) from exc
    requested_at, requested_value = _canonical_timestamp("requested_at", value.requested_at)
    requested_expires_at, requested_expires_value = _canonical_timestamp(
        "requested_expires_at",
        value.requested_expires_at,
    )
    if requested_expires_value - requested_value != timedelta(
        seconds=SEQUENTIAL_HTTP_IDEMPOTENCY_TTL_SECONDS
    ):
        raise SequentialHttpIdempotencyValidationError(
            "requested idempotency lifetime must be exactly 24 hours."
        )
    if type(value.reservation) is not CommandIdempotencyReservationResult:
        raise SequentialHttpIdempotencyValidationError("reservation result is invalid.")
    record = value.reservation.record
    if (
        type(record) is not CommandIdempotencyRecord
        or type(record.scope) is not CommandIdempotencyScope
    ):
        raise SequentialHttpIdempotencyValidationError("reservation record is invalid.")
    try:
        reconstructed_record = _rebuild_reservation_record(record, record.scope)
        reconstructed_reservation = CommandIdempotencyReservationResult(
            state=value.reservation.state,
            record=reconstructed_record,
            reason=value.reservation.reason,
        )
    except CommandIdempotencyValidationError as exc:
        raise SequentialHttpIdempotencyValidationError(
            "reservation result cannot be reconstructed."
        ) from exc
    if reconstructed_reservation != value.reservation:
        raise SequentialHttpIdempotencyValidationError("reservation result drifted.")
    if record.scope != value.scope:
        raise SequentialHttpIdempotencyValidationError("reservation scope drifted.")
    validate_sequential_http_idempotency_key(record.idempotency_key)
    if record.idempotency_key != requested_key:
        raise SequentialHttpIdempotencyValidationError("reservation idempotency key drifted.")
    created_at, created_value = _canonical_timestamp("created_at", record.created_at)
    updated_at, updated_value = _canonical_timestamp("updated_at", record.updated_at)
    expires_at, expires_value = _canonical_timestamp("expires_at", record.expires_at)
    if (
        expires_value - created_value != timedelta(seconds=SEQUENTIAL_HTTP_IDEMPOTENCY_TTL_SECONDS)
        or not created_value <= updated_value
        or not created_at
        or not updated_at
        or not expires_at
    ):
        raise SequentialHttpIdempotencyValidationError(
            "reservation timestamps or lifetime are invalid."
        )
    if value.state is CommandIdempotencyReservationState.CONFLICT:
        if record.request_digest == value.request_digest:
            raise SequentialHttpIdempotencyValidationError(
                "conflict must retain a different request digest."
            )
    elif record.request_digest != value.request_digest:
        raise SequentialHttpIdempotencyValidationError("matching reservation digest drifted.")
    if value.state is CommandIdempotencyReservationState.RESERVED and (
        record.created_at != requested_at
        or record.updated_at != requested_at
        or record.expires_at != requested_expires_at
    ):
        raise SequentialHttpIdempotencyValidationError(
            "fresh reservation timestamps do not match the request."
        )
    expected_command = (
        SEQUENTIAL_HTTP_START_COMMAND_NAME
        if value.namespace is AgentRunSequentialCommandNamespace.START
        else SEQUENTIAL_HTTP_CANCEL_COMMAND_NAME
    )
    if (
        value.scope.command_name != expected_command
        or value.scope.command_origin != LOCAL_HTTP_COMMAND_ORIGIN
        or value.scope.profile_namespace != AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
        or value.scope.caller_plugin_id is not None
        or value.scope.capability_name is not None
        or value.scope.requested_provider_id is not None
        or record.selected_provider_id is not None
    ):
        raise SequentialHttpIdempotencyValidationError("idempotency namespace scope is invalid.")
    if (
        value.state is not CommandIdempotencyReservationState.CONFLICT
        and record.invocation_id != expected_invocation_id
    ):
        raise SequentialHttpIdempotencyValidationError("reservation invocation identity drifted.")


def _validate_finalization_evidence(
    value: SequentialHttpIdempotencyFinalizationEvidence,
) -> None:
    if (
        type(value.namespace) is not AgentRunSequentialCommandNamespace
        or type(value.requested_disposition) is not SequentialHttpFreshRowDisposition
        or type(value.disposition) is not SequentialHttpFreshRowDisposition
        or type(value.registry_write_attempted) is not bool
        or type(value.finalization_proven) is not bool
    ):
        raise SequentialHttpIdempotencyValidationError("finalization evidence is invalid.")
    if value.finalization_proven:
        if type(value.record) is not CommandIdempotencyRecord:
            raise SequentialHttpIdempotencyValidationError(
                "proven finalization requires one exact record."
            )
        expected_state = CommandIdempotencyRecordState(value.disposition.value)
        if value.record.state is not expected_state:
            raise SequentialHttpIdempotencyValidationError(
                "finalization record state is inconsistent."
            )
        if value.disposition is not value.requested_disposition:
            raise SequentialHttpIdempotencyValidationError(
                "proven finalization cannot change disposition."
            )
    else:
        intentional_leave = (
            value.requested_disposition is SequentialHttpFreshRowDisposition.IN_PROGRESS
        )
        if (
            value.record is not None
            or value.disposition is not SequentialHttpFreshRowDisposition.IN_PROGRESS
            or value.registry_write_attempted is intentional_leave
        ):
            raise SequentialHttpIdempotencyValidationError(
                "unproven finalization must conservatively remain in progress."
            )


def _validate_final_record(
    record: CommandIdempotencyRecord,
    *,
    reservation: SequentialHttpIdempotencyReservationEvidence,
    disposition: SequentialHttpFreshRowDisposition,
    now: str,
    failure_category: str,
    failure_reason: str,
) -> None:
    if type(record) is not CommandIdempotencyRecord:
        raise SequentialHttpIdempotencyValidationError("finalization record is invalid.")
    expected = reservation.record
    expected_state = CommandIdempotencyRecordState(disposition.value)
    if (
        record.scope != expected.scope
        or record.idempotency_key != expected.idempotency_key
        or record.request_digest != expected.request_digest
        or record.state is not expected_state
        or record.selected_provider_id is not None
        or record.invocation_id != expected.invocation_id
        or record.trace_event_id is not None
        or record.trace_event_sequence is not None
        or record.created_at != expected.created_at
        or record.updated_at != now
        or record.expires_at != expected.expires_at
    ):
        raise SequentialHttpIdempotencyValidationError("finalization record drifted.")
    if disposition is SequentialHttpFreshRowDisposition.COMPLETED:
        if record.failure_category is not None or record.failure_reason is not None:
            raise SequentialHttpIdempotencyValidationError(
                "completed finalization cannot carry failure metadata."
            )
    elif record.failure_category != failure_category or record.failure_reason != failure_reason:
        raise SequentialHttpIdempotencyValidationError("failed finalization metadata drifted.")


def _nondecreasing_timestamp(value: str, *, earliest: str) -> str:
    exact, parsed = _canonical_timestamp("now", value)
    _, earliest_value = _canonical_timestamp("reservation.updated_at", earliest)
    if parsed < earliest_value:
        raise SequentialHttpIdempotencyValidationError(
            "finalization timestamp precedes the current reservation."
        )
    return exact


def _canonical_timestamp(field_name: str, value: str) -> tuple[str, datetime]:
    if type(value) is not str:
        raise SequentialHttpIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    try:
        parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise SequentialHttpIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from exc
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise SequentialHttpIdempotencyValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    return value, parsed
