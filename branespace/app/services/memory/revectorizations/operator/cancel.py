from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .cancel_dtos import MemoryRevectorizationCancelResult

__all__ = ("cancel_memory_revectorization_from_local_operator",)

MEMORY_REVECTORIZATION_CANCEL_COMMAND = "kernel.memory_revectorizations.cancel"
MEMORY_REVECTORIZATION_CANCEL_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MEMORY_REVECTORIZATION_CANCEL_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)

IDEMPOTENCY_TTL = timedelta(hours=24)

CANCEL_REQUESTED_REASON = "Memory revectorization cancellation requested."
ALREADY_REQUESTED_REASON = "Memory revectorization cancellation was already requested."
CUTOVER_WON_REASON = "Memory revectorization cutover won; completion reconciliation is required."
ALREADY_TERMINAL_REASON = "Memory revectorization Job is already terminal."
INPUT_INVALID_REASON = "Memory revectorization cancellation input is invalid."
UNAVAILABLE_REASON = "Memory revectorization cancellation is unavailable."
OUTCOME_UNKNOWN_REASON = "Memory revectorization cancellation outcome is unknown."
IDEMPOTENCY_CONFLICT_REASON = "Memory revectorization cancellation idempotency key conflicts."


class _MemoryRevectorizationCancelUnavailable(RuntimeError):
    pass


class _MemoryRevectorizationCancelIdempotencyReplay(BaseException):
    def __init__(self, reservation: CommandIdempotencyReservationResult) -> None:
        super().__init__()
        self.reservation = reservation


@dataclass(frozen=True, slots=True, repr=False)
class _LoadedMemoryRevectorizationCancelTarget:
    job: Job = field(repr=False)
    metadata: MemoryRevectorizeJobMetadata = field(repr=False)
    authorization_record: MemoryRevectorizeJobAuthorizationRecord = field(repr=False)

    @property
    def provider_id(self) -> str:
        return self.authorization_record.provider_id

    @property
    def memory_scope_id(self) -> str:
        return self.authorization_record.memory_scope_id


@dataclass(frozen=True, slots=True, repr=False)
class _PersistedMemoryRevectorizationCancel:
    state: str
    reason: str
    target: _LoadedMemoryRevectorizationCancelTarget | None = field(
        default=None,
        repr=False,
    )
    authorization_record: MemoryRevectorizeJobAuthorizationRecord | None = field(
        default=None,
        repr=False,
    )
    idempotency_state: str | None = None
    idempotency_reason: str | None = None
    idempotency_record_state: str | None = None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def cancel_memory_revectorization_from_local_operator(
    *,
    home: Path | None,
    job_id: str,
    actor_id: str | None = None,
) -> MemoryRevectorizationCancelResult:
    """Request cancellation through the trusted local CLI without a retry key."""

    return _cancel_memory_revectorization(
        home=home,
        job_id=job_id,
        actor_id=actor_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        verified_authority_scope=None,
        idempotency_key=None,
    )


def _cancel_memory_revectorization_from_local_http(
    *,
    home: Path | None,
    job_id: str,
    verified_authority_scope: str,
    idempotency_key: str,
    actor_id: str | None = None,
) -> MemoryRevectorizationCancelResult:
    """Request cancellation after the HTTP surface has verified its bearer."""

    return _cancel_memory_revectorization(
        home=home,
        job_id=job_id,
        actor_id=actor_id,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        verified_authority_scope=verified_authority_scope,
        idempotency_key=idempotency_key,
    )


def _cancel_memory_revectorization(
    *,
    home: Path | None,
    job_id: str,
    actor_id: str | None,
    command_origin: str,
    verified_authority_scope: str | None,
    idempotency_key: str | None,
) -> MemoryRevectorizationCancelResult:
    app_home: Path | None = None
    safe_job_id = _safe_job_id(job_id)
    try:
        decision = MEMORY_REVECTORIZATION_CANCEL_POLICY.require_allowed(
            CommandRequest(
                command_name=MEMORY_REVECTORIZATION_CANCEL_COMMAND,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
        exact_job_id = _require_job_id(job_id)
        app_home = resolve_home(home)
        if not database_path(app_home).is_file():
            raise _MemoryRevectorizationCancelUnavailable
        exact_http_scope, exact_idempotency_key = _validate_http_inputs(
            command_origin=decision.origin,
            verified_authority_scope=verified_authority_scope,
            idempotency_key=idempotency_key,
        )
    except _MemoryRevectorizationCancelUnavailable:
        return _result(
            app_home=app_home,
            command_origin=command_origin,
            requested_job_id=safe_job_id,
            persisted=_PersistedMemoryRevectorizationCancel(
                state="unavailable",
                reason=UNAVAILABLE_REASON,
            ),
        )
    except OSError:
        return _result(
            app_home=app_home,
            command_origin=command_origin,
            requested_job_id=safe_job_id,
            persisted=_PersistedMemoryRevectorizationCancel(
                state="unavailable",
                reason=UNAVAILABLE_REASON,
            ),
        )
    except (
        AttributeError,
        CommandPolicyDenied,
        CommandValidationError,
        TypeError,
        ValueError,
    ):
        return _result(
            app_home=app_home,
            command_origin=command_origin,
            requested_job_id=safe_job_id,
            persisted=_PersistedMemoryRevectorizationCancel(
                state="input_invalid",
                reason=INPUT_INVALID_REASON,
            ),
        )

    persisted = _persist_cancel(
        app_home=app_home,
        job_id=exact_job_id,
        command_origin=decision.origin,
        verified_authority_scope=exact_http_scope,
        idempotency_key=exact_idempotency_key,
    )
    return _result(
        app_home=app_home,
        command_origin=decision.origin,
        requested_job_id=exact_job_id,
        persisted=persisted,
    )


def _persist_cancel(
    *,
    app_home: Path,
    job_id: str,
    command_origin: str,
    verified_authority_scope: str | None,
    idempotency_key: str | None,
) -> _PersistedMemoryRevectorizationCancel:
    target: _LoadedMemoryRevectorizationCancelTarget | None = None
    state: str | None = None
    reason: str | None = None
    current_authorization: MemoryRevectorizeJobAuthorizationRecord | None = None
    idempotency_scope: CommandIdempotencyScope | None = None
    request_digest: str | None = None
    final_record: CommandIdempotencyRecord | None = None
    try:
        now_value = _utc_now()
        now = _timestamp_string(now_value)
        expires_at = _timestamp_string(now_value + IDEMPOTENCY_TTL)
        with closing(connect_existing_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_store = SQLiteRuntimeStore(connection)
            authorization_store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            try:
                with transactions.transaction():
                    target = _load_exact_cancel_target(
                        runtime_store=runtime_store,
                        authorization_store=authorization_store,
                        job_id=job_id,
                    )
                    idempotency_scope, request_digest = _http_idempotency_values(
                        command_origin=command_origin,
                        verified_authority_scope=verified_authority_scope,
                        target=target,
                    )
                    reservation = _reserve_http_idempotency(
                        connection=connection,
                        scope=idempotency_scope,
                        idempotency_key=idempotency_key,
                        request_digest=request_digest,
                        target=target,
                        now=now,
                        expires_at=expires_at,
                    )
                    if (
                        reservation is not None
                        and reservation.state is not CommandIdempotencyReservationState.RESERVED
                    ):
                        raise _MemoryRevectorizationCancelIdempotencyReplay(reservation)
                    state, reason, current_authorization = _apply_cancel_state(
                        store=authorization_store,
                        target=target,
                        now=now,
                    )
                    final_record = _complete_http_idempotency(
                        connection=connection,
                        scope=idempotency_scope,
                        idempotency_key=idempotency_key,
                        target=target,
                        expected_reservation=(
                            reservation.record if reservation is not None else None
                        ),
                        now=now,
                    )
            except _MemoryRevectorizationCancelIdempotencyReplay as replay:
                if target is None:
                    raise _MemoryRevectorizationCancelUnavailable from None
                return _result_from_replay(
                    target=target,
                    reservation=replay.reservation,
                    expected_request_digest=request_digest,
                )
        if state is None or reason is None or target is None or current_authorization is None:
            raise _MemoryRevectorizationCancelUnavailable
        return _PersistedMemoryRevectorizationCancel(
            state=state,
            reason=reason,
            target=target,
            authorization_record=current_authorization,
            idempotency_state=(
                CommandIdempotencyReservationState.RESERVED.value
                if idempotency_scope is not None
                else None
            ),
            idempotency_reason=(
                "idempotency key reserved." if idempotency_scope is not None else None
            ),
            idempotency_record_state=(
                final_record.state.value if final_record is not None else None
            ),
        )
    except TransactionOutcomeUnknownError:
        return _PersistedMemoryRevectorizationCancel(
            state="outcome_unknown",
            reason=OUTCOME_UNKNOWN_REASON,
        )
    except DATABASE_OPERATION_ERRORS:
        return _PersistedMemoryRevectorizationCancel(
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )
    except MemoryRevectorizationValidationError:
        return _PersistedMemoryRevectorizationCancel(
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )
    except Exception:
        return _PersistedMemoryRevectorizationCancel(
            state="unavailable",
            reason=UNAVAILABLE_REASON,
        )


def _load_exact_cancel_target(
    *,
    runtime_store: SQLiteRuntimeStore,
    authorization_store: SQLiteMemoryRevectorizeJobAuthorizationStore,
    job_id: str,
) -> _LoadedMemoryRevectorizationCancelTarget:
    job = runtime_store.get_job(job_id)
    record = authorization_store.get(job_id)
    if (
        type(job) is not Job
        or job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or type(record) is not MemoryRevectorizeJobAuthorizationRecord
        or record.job_id != job.id
    ):
        raise _MemoryRevectorizationCancelUnavailable

    metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
    authorization = MemoryRevectorizeJobAuthorization.from_payload(record.authorization.payload)
    if (
        metadata.payload != job.payload
        or authorization.payload != record.authorization.payload
        or authorization.job_id != job.id
        or authorization.digest != record.authorization_digest
        or metadata.digest != authorization.payload["job_metadata_digest"]
    ):
        raise _MemoryRevectorizationCancelUnavailable
    for field_name in (
        "job_type",
        "provider",
        "memory_scope",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
    ):
        if authorization.payload[field_name] != metadata.payload[field_name]:
            raise _MemoryRevectorizationCancelUnavailable

    if record.state is MemoryRevectorizeJobAuthorizationState.INVALIDATED:
        if job.state not in (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED):
            raise _MemoryRevectorizationCancelUnavailable
    elif job.state not in (JobState.QUEUED, JobState.RUNNING):
        raise _MemoryRevectorizationCancelUnavailable
    return _LoadedMemoryRevectorizationCancelTarget(
        job=job,
        metadata=metadata,
        authorization_record=record,
    )


def _apply_cancel_state(
    *,
    store: SQLiteMemoryRevectorizeJobAuthorizationStore,
    target: _LoadedMemoryRevectorizationCancelTarget,
    now: str,
) -> tuple[str, str, MemoryRevectorizeJobAuthorizationRecord]:
    record = target.authorization_record
    if record.state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
        updated = store.transition(
            job_id=target.job.id,
            authorization_digest=record.authorization_digest,
            expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
            expected_acquisition_generation=record.acquisition_generation,
            state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
            now=now,
        )
        return "cancel_requested", CANCEL_REQUESTED_REASON, updated
    if record.state is MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED:
        return "already_requested", ALREADY_REQUESTED_REASON, record
    if record.state is MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED:
        return "cutover_won", CUTOVER_WON_REASON, record
    if record.state is MemoryRevectorizeJobAuthorizationState.INVALIDATED:
        return "already_terminal", ALREADY_TERMINAL_REASON, record
    raise _MemoryRevectorizationCancelUnavailable


def _http_idempotency_values(
    *,
    command_origin: str,
    verified_authority_scope: str | None,
    target: _LoadedMemoryRevectorizationCancelTarget,
) -> tuple[CommandIdempotencyScope | None, str | None]:
    if command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        if verified_authority_scope is not None:
            raise _MemoryRevectorizationCancelUnavailable
        return None, None
    if command_origin != LOCAL_HTTP_COMMAND_ORIGIN or verified_authority_scope is None:
        raise _MemoryRevectorizationCancelUnavailable
    scope = CommandIdempotencyScope(
        command_name=MEMORY_REVECTORIZATION_CANCEL_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=verified_authority_scope,
        caller_plugin_id=None,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        requested_provider_id=target.provider_id,
    )
    return scope, command_idempotency_request_digest(
        scope=scope,
        payload={"job_id": target.job.id},
    )


def _reserve_http_idempotency(
    *,
    connection: Any,
    scope: CommandIdempotencyScope | None,
    idempotency_key: str | None,
    request_digest: str | None,
    target: _LoadedMemoryRevectorizationCancelTarget,
    now: str,
    expires_at: str,
) -> CommandIdempotencyReservationResult | None:
    if scope is None:
        if idempotency_key is not None or request_digest is not None:
            raise _MemoryRevectorizationCancelUnavailable
        return None
    if idempotency_key is None or request_digest is None:
        raise _MemoryRevectorizationCancelUnavailable
    return SQLiteCommandIdempotencyRegistry(connection).reserve(
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=target.provider_id,
        invocation_id=target.job.id,
        now=now,
        expires_at=expires_at,
    )


def _complete_http_idempotency(
    *,
    connection: Any,
    scope: CommandIdempotencyScope | None,
    idempotency_key: str | None,
    target: _LoadedMemoryRevectorizationCancelTarget,
    expected_reservation: CommandIdempotencyRecord | None,
    now: str,
) -> CommandIdempotencyRecord | None:
    if scope is None:
        return None
    if idempotency_key is None or expected_reservation is None:
        raise _MemoryRevectorizationCancelUnavailable
    return SQLiteCommandIdempotencyRegistry(connection).complete(
        expected_reservation=expected_reservation,
        scope=scope,
        idempotency_key=idempotency_key,
        selected_provider_id=target.provider_id,
        invocation_id=target.job.id,
        trace_event_id=None,
        trace_event_sequence=None,
        now=now,
    )


def _result_from_replay(
    *,
    target: _LoadedMemoryRevectorizationCancelTarget,
    reservation: CommandIdempotencyReservationResult,
    expected_request_digest: str | None,
) -> _PersistedMemoryRevectorizationCancel:
    record = reservation.record
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        return _PersistedMemoryRevectorizationCancel(
            state="idempotency_conflict",
            reason=IDEMPOTENCY_CONFLICT_REASON,
            idempotency_state=reservation.state.value,
            idempotency_reason=reservation.reason,
            idempotency_record_state=(record.state.value if record is not None else None),
        )
    if (
        record is None
        or expected_request_digest is None
        or record.request_digest != expected_request_digest
        or record.selected_provider_id != target.provider_id
        or record.invocation_id != target.job.id
    ):
        raise _MemoryRevectorizationCancelUnavailable
    return _PersistedMemoryRevectorizationCancel(
        state=reservation.state.value,
        reason=reservation.reason,
        target=target,
        authorization_record=target.authorization_record,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value,
    )


def _validate_http_inputs(
    *,
    command_origin: str,
    verified_authority_scope: str | None,
    idempotency_key: str | None,
) -> tuple[str | None, str | None]:
    if command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        if verified_authority_scope is not None or idempotency_key is not None:
            raise ValueError
        return None, None
    if command_origin != LOCAL_HTTP_COMMAND_ORIGIN:
        raise ValueError
    exact_scope = _require_bounded_text(
        verified_authority_scope,
        maximum_utf8_bytes=255,
    )
    if idempotency_key is None:
        raise ValueError
    return exact_scope, validate_idempotency_key(idempotency_key)


def _require_job_id(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError
    try:
        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        raise ValueError from None
    if str(parsed) != value:
        raise ValueError
    return value


def _safe_job_id(value: object) -> str | None:
    try:
        return _require_job_id(value)
    except ValueError:
        return None


def _require_bounded_text(value: object, *, maximum_utf8_bytes: int) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError
    try:
        if len(value.encode("utf-8")) > maximum_utf8_bytes:
            raise ValueError
    except UnicodeEncodeError:
        raise ValueError from None
    return value


def _timestamp_string(value: object) -> str:
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def _result(
    *,
    app_home: Path | None,
    command_origin: str,
    requested_job_id: str | None,
    persisted: _PersistedMemoryRevectorizationCancel,
) -> MemoryRevectorizationCancelResult:
    target = persisted.target
    authorization = persisted.authorization_record
    return MemoryRevectorizationCancelResult(
        app_home=app_home,
        command_name=MEMORY_REVECTORIZATION_CANCEL_COMMAND,
        command_origin=command_origin,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        requested_job_id=requested_job_id,
        requested_provider_id=target.provider_id if target is not None else None,
        memory_scope_id=target.memory_scope_id if target is not None else None,
        result_state=persisted.state,
        result_reason=persisted.reason,
        job_id=target.job.id if target is not None else None,
        job_state=target.job.state.value if target is not None else None,
        authorization_state=(authorization.state.value if authorization is not None else None),
        idempotency_state=persisted.idempotency_state,
        idempotency_reason=persisted.idempotency_reason,
        idempotency_record_state=persisted.idempotency_record_state,
    )
