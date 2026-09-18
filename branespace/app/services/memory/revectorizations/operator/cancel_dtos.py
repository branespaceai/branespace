from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

_CANCEL_COMMAND = "kernel.memory_revectorizations.cancel"
_CAPABILITY_NAME = "memory.revectorize"
_COMMAND_ORIGINS = frozenset(("local.cli", "local.http"))
_RESULT_STATES = frozenset(
    (
        "cancel_requested",
        "already_requested",
        "cutover_won",
        "already_terminal",
        "input_invalid",
        "unavailable",
        "outcome_unknown",
        "idempotency_conflict",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
    )
)
_JOB_STATES = frozenset(("queued", "running", "completed", "failed", "cancelled"))
_AUTHORIZATION_STATES = frozenset(("active", "cancel_requested", "cutover_reserved", "invalidated"))
_IDEMPOTENCY_STATES = frozenset(
    (
        "reserved",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "conflict",
    )
)
_IDEMPOTENCY_RECORD_STATES = frozenset(("in_progress", "completed", "failed"))


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizationCancelResult:
    """Bounded, content-free result of one direct cancellation command."""

    app_home: Path | None
    command_name: str
    command_origin: str
    capability_name: str
    requested_job_id: str | None
    requested_provider_id: str | None
    memory_scope_id: str | None
    result_state: str
    result_reason: str
    job_id: str | None = None
    job_state: str | None = None
    authorization_state: str | None = None
    idempotency_state: str | None = None
    idempotency_reason: str | None = None
    idempotency_record_state: str | None = None

    def __post_init__(self) -> None:
        if self.app_home is not None and not isinstance(self.app_home, Path):
            raise ValueError("app_home must be a Path or None.")
        if self.command_name != _CANCEL_COMMAND:
            raise ValueError("command_name is unsupported.")
        if self.command_origin not in _COMMAND_ORIGINS:
            raise ValueError("command_origin is unsupported.")
        if self.capability_name != _CAPABILITY_NAME:
            raise ValueError("capability_name is unsupported.")
        _require_optional_uuid("requested_job_id", self.requested_job_id)
        _require_optional_uuid("job_id", self.job_id)
        _require_optional_bounded_text("requested_provider_id", self.requested_provider_id)
        _require_optional_bounded_text("memory_scope_id", self.memory_scope_id)
        if self.result_state not in _RESULT_STATES:
            raise ValueError("result_state is unsupported.")
        _require_bounded_text("result_reason", self.result_reason, maximum_utf8_bytes=256)
        if self.job_state is not None and self.job_state not in _JOB_STATES:
            raise ValueError("job_state is unsupported.")
        if (
            self.authorization_state is not None
            and self.authorization_state not in _AUTHORIZATION_STATES
        ):
            raise ValueError("authorization_state is unsupported.")
        if self.idempotency_state is not None and self.idempotency_state not in _IDEMPOTENCY_STATES:
            raise ValueError("idempotency_state is unsupported.")
        _require_optional_bounded_text(
            "idempotency_reason",
            self.idempotency_reason,
            maximum_utf8_bytes=256,
        )
        if (
            self.idempotency_record_state is not None
            and self.idempotency_record_state not in _IDEMPOTENCY_RECORD_STATES
        ):
            raise ValueError("idempotency_record_state is unsupported.")


def _require_optional_uuid(field_name: str, value: object) -> None:
    if value is None:
        return
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a canonical UUID or None.")
    try:
        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        raise ValueError(f"{field_name} must be a canonical UUID or None.") from None
    if str(parsed) != value:
        raise ValueError(f"{field_name} must be a canonical UUID or None.")


def _require_optional_bounded_text(
    field_name: str,
    value: object,
    *,
    maximum_utf8_bytes: int = 255,
) -> None:
    if value is None:
        return
    _require_bounded_text(field_name, value, maximum_utf8_bytes=maximum_utf8_bytes)


def _require_bounded_text(
    field_name: str,
    value: object,
    *,
    maximum_utf8_bytes: int,
) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty unpadded string.")
    try:
        if len(value.encode("utf-8")) > maximum_utf8_bytes:
            raise ValueError(f"{field_name} is too long.")
    except UnicodeEncodeError:
        raise ValueError(f"{field_name} is invalid.") from None
