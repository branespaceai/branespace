from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

__all__ = ("MemoryRevectorizationStartResult",)

_TARGET_INSPECTION_UNAVAILABLE_REASON = (
    "Memory revectorization embedding target inspection unavailable."
)
_MAX_IDENTIFIER_CHARACTERS = 255
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_START_COMMAND = "kernel.memory_revectorizations.start"
_CAPABILITY_NAME = "memory.revectorize"
_COMMAND_ORIGINS = frozenset(("local.cli", "local.http"))
_RESULT_STATES = frozenset(
    (
        "queued",
        "completed",
        "no_generation",
        "input_invalid",
        "unavailable",
        "revision_conflict",
        "authority_denied",
        "conflict",
        "outcome_unknown",
        "idempotency_conflict",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
    )
)
_JOB_STATES = frozenset(("queued", "running", "completed", "failed", "cancelled"))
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


class _MemoryRevectorizationTargetInspectionUnavailable(RuntimeError):
    """Fixed internal failure for the autonomous revectorization target gate."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizationStartResult:
    """Bounded, content-free result of one direct revectorization start command."""

    app_home: Path | None
    command_name: str
    command_origin: str
    capability_name: str
    requested_provider_id: str
    memory_scope_id: str
    expected_settings_revision: str
    result_state: str
    result_reason: str
    job_id: str | None = None
    job_state: str | None = None
    idempotency_state: str | None = None
    idempotency_reason: str | None = None
    idempotency_record_state: str | None = None

    def __post_init__(self) -> None:
        if self.app_home is not None and not isinstance(self.app_home, Path):
            raise ValueError("app_home must be a Path or None.")
        if self.command_name != _START_COMMAND:
            raise ValueError("command_name is unsupported.")
        if self.command_origin not in _COMMAND_ORIGINS:
            raise ValueError("command_origin is unsupported.")
        if self.capability_name != _CAPABILITY_NAME:
            raise ValueError("capability_name is unsupported.")
        _require_bounded_text("requested_provider_id", self.requested_provider_id)
        _require_bounded_text("memory_scope_id", self.memory_scope_id)
        _require_bounded_text("expected_settings_revision", self.expected_settings_revision)
        if self.result_state not in _RESULT_STATES:
            raise ValueError("result_state is unsupported.")
        _require_bounded_text(
            "result_reason",
            self.result_reason,
            maximum_utf8_bytes=256,
        )
        _require_optional_uuid("job_id", self.job_id)
        if self.job_state is not None and self.job_state not in _JOB_STATES:
            raise ValueError("job_state is unsupported.")
        if self.idempotency_state is not None and self.idempotency_state not in _IDEMPOTENCY_STATES:
            raise ValueError("idempotency_state is unsupported.")
        if self.idempotency_reason is not None:
            _require_bounded_text(
                "idempotency_reason",
                self.idempotency_reason,
                maximum_utf8_bytes=256,
            )
        if (
            self.idempotency_record_state is not None
            and self.idempotency_record_state not in _IDEMPOTENCY_RECORD_STATES
        ):
            raise ValueError("idempotency_record_state is unsupported.")


@dataclass(frozen=True, slots=True, repr=False)
class _EligibleMemoryRevectorizationEmbeddingTarget:
    """Callable-free evidence that one exact target may proceed to binding resolution."""

    provider_id: str
    provider_plugin_id: str
    model_id: str
    capability_name: str
    risk_class: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str
    connection_type_digest: str

    def __post_init__(self) -> None:
        try:
            _require_identifier("provider_id", self.provider_id)
            _require_identifier("provider_plugin_id", self.provider_plugin_id)
            _require_identifier("model_id", self.model_id)
            _require_identifier("connection_type_id", self.connection_type_id)
            _require_sha256_digest(self.connection_type_digest)
            if (
                self.provider_id == self.provider_plugin_id
                or self.capability_name != "model.embed"
                or self.risk_class != "high"
                or self.provider_class != "local_runtime"
                or self.data_egress_class != "local_process"
            ):
                raise ValueError
        except Exception:
            raise ValueError(_TARGET_INSPECTION_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<eligible Memory revectorization embedding target>"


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


def _require_bounded_text(
    field_name: str,
    value: object,
    *,
    maximum_utf8_bytes: int = 255,
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty unpadded string.")
    try:
        if len(value.encode("utf-8")) > maximum_utf8_bytes:
            raise ValueError(f"{field_name} is too long.")
    except UnicodeEncodeError:
        raise ValueError(f"{field_name} is invalid.") from None
    return value


def _require_identifier(field_name: str, value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > _MAX_IDENTIFIER_CHARACTERS
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ValueError(f"{field_name} is invalid")
    return value


def _require_sha256_digest(value: object) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError
    return value
