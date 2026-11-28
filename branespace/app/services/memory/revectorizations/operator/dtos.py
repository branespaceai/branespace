from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
    MODEL_INFER_PROVIDER_CLASSES,
)

__all__ = (
    "MemoryRevectorizationPendingRecovery",
    "MemoryRevectorizationStartResult",
    "MemoryRevectorizationStatusResult",
)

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
        "consent_required",
        "ready",
        "compatible",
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
_STATUS_RESULT_REASONS = {
    "found": "Memory revectorization status found.",
    "not_found": "Memory revectorization Job not found.",
    "input_invalid": "Memory revectorization status input is invalid.",
    "unavailable": "Memory revectorization status is unavailable.",
}
_AUTHORIZATION_STATES = frozenset(("active", "cancel_requested", "cutover_reserved", "invalidated"))
_NATIVE_PAUSED_REASONS = frozenset(
    (
        "memory_index_unconfirmed",
        "memory_layout_table_unconfirmed",
        "memory_layout_grant_unconfirmed",
    )
)
_PAUSED_REASONS = frozenset(("outcome_unconfirmed",)) | _NATIVE_PAUSED_REASONS
_VERIFICATION_STATES = frozenset(("waiting", "verifying"))
_LAST_CHECK_STATUSES = frozenset(("failed", "inconclusive", "outcome_unknown"))


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizationPendingRecovery:
    """Bounded durable recovery-request identity for Check recovery outcome."""

    request_id: str
    action_id: str
    expected_revision: int

    def __post_init__(self) -> None:
        _require_identifier("request_id", self.request_id)
        _require_identifier("action_id", self.action_id)
        if type(self.expected_revision) is not int or not 1 <= self.expected_revision < 2**53:
            raise ValueError("expected_revision is invalid.")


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

    approval_digest: str | None = None
    source_model_id: str | None = None
    target_provider_id: str | None = None
    target_model_id: str | None = None
    external_egress: bool = False
    latest_job_id: str | None = None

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
        if self.approval_digest is not None:
            _require_sha256_digest(self.approval_digest)
        for name in ("source_model_id", "target_provider_id", "target_model_id"):
            value = getattr(self, name)
            if value is not None:
                _require_bounded_text(name, value)
        if type(self.external_egress) is not bool:
            raise ValueError("external_egress must be a boolean.")
        _require_optional_uuid("latest_job_id", self.latest_job_id)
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
class MemoryRevectorizationStatusResult:
    """Closed, content-free projection of one exact revectorization Job."""

    result_state: str
    result_reason: str
    job_id: str | None = None
    job_type: str | None = None
    job_state: str | None = None
    memory_provider_id: str | None = None
    memory_provider_plugin_id: str | None = None
    memory_scope_id: str | None = None
    desired_settings_revision: str | None = None
    target_embedding_provider_id: str | None = None
    target_embedding_model_id: str | None = None
    target_vector_space_digest: str | None = None
    authorization_state: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    paused_reason: str | None = None
    verification_state: str | None = None
    operational_failure_id: str | None = None
    operational_failure_revision: int | None = None
    operational_recovery_action_id: str | None = None
    operational_pending_recovery: MemoryRevectorizationPendingRecovery | None = None
    operational_last_check_status: str | None = None

    def __post_init__(self) -> None:
        if self.result_state not in _STATUS_RESULT_REASONS:
            raise ValueError("result_state is unsupported.")
        if self.result_reason != _STATUS_RESULT_REASONS[self.result_state]:
            raise ValueError("result_reason does not match result_state.")
        _require_optional_uuid("job_id", self.job_id)

        projection = (
            self.job_type,
            self.job_state,
            self.memory_provider_id,
            self.memory_provider_plugin_id,
            self.memory_scope_id,
            self.desired_settings_revision,
            self.target_embedding_provider_id,
            self.target_embedding_model_id,
            self.target_vector_space_digest,
            self.authorization_state,
            self.created_at,
            self.updated_at,
        )
        operational_fields = (
            self.verification_state,
            self.operational_failure_id,
            self.operational_failure_revision,
            self.operational_recovery_action_id,
            self.operational_pending_recovery,
            self.operational_last_check_status,
        )
        if self.result_state == "found":
            if self.job_id is None or any(value is None for value in projection):
                raise ValueError("found status requires its complete projection.")
            if self.job_type != "memory.revectorize.v1":
                raise ValueError("job_type is unsupported.")
            if self.job_state not in _JOB_STATES:
                raise ValueError("job_state is unsupported.")
            if self.authorization_state not in _AUTHORIZATION_STATES:
                raise ValueError("authorization_state is unsupported.")
            if self.paused_reason is not None and (
                self.paused_reason not in _PAUSED_REASONS
                or self.job_state not in ("queued", "running")
                or self.authorization_state != "active"
            ):
                raise ValueError("paused_reason is inconsistent with job status.")
            if self.paused_reason in _NATIVE_PAUSED_REASONS:
                if self.verification_state not in _VERIFICATION_STATES:
                    raise ValueError("verification_state is inconsistent with paused_reason.")
                if self.operational_failure_id is not None:
                    _require_identifier("operational_failure_id", self.operational_failure_id)
                if self.operational_failure_revision is not None and (
                    type(self.operational_failure_revision) is not int
                    or not 1 <= self.operational_failure_revision < 2**53
                ):
                    raise ValueError("operational_failure_revision is invalid.")
                if (self.operational_failure_id is None) != (
                    self.operational_failure_revision is None
                ):
                    raise ValueError("operational failure identity and revision must pair.")
                if self.operational_recovery_action_id is not None:
                    _require_identifier(
                        "operational_recovery_action_id", self.operational_recovery_action_id
                    )
                if (
                    self.operational_pending_recovery is not None
                    and type(self.operational_pending_recovery)
                    is not MemoryRevectorizationPendingRecovery
                ):
                    raise ValueError("operational_pending_recovery is invalid.")
                if (
                    self.operational_last_check_status is not None
                    and self.operational_last_check_status not in _LAST_CHECK_STATUSES
                ):
                    raise ValueError("operational_last_check_status is invalid.")
            elif any(value is not None for value in operational_fields):
                raise ValueError("verification fields require a native unconfirmed pause reason.")
            _require_identifier("memory_provider_id", self.memory_provider_id)
            _require_identifier(
                "memory_provider_plugin_id",
                self.memory_provider_plugin_id,
            )
            _require_identifier("memory_scope_id", self.memory_scope_id)
            _require_bounded_text(
                "desired_settings_revision",
                self.desired_settings_revision,
            )
            _require_identifier(
                "target_embedding_provider_id",
                self.target_embedding_provider_id,
            )
            _require_bounded_text(
                "target_embedding_model_id",
                self.target_embedding_model_id,
            )
            _require_sha256_digest(self.target_vector_space_digest)
            _require_bounded_text("created_at", self.created_at)
            _require_bounded_text("updated_at", self.updated_at)
            return

        if (
            any(value is not None for value in projection)
            or self.paused_reason is not None
            or any(value is not None for value in operational_fields)
        ):
            raise ValueError("non-found status cannot expose a Job projection.")
        if self.result_state == "input_invalid":
            if self.job_id is not None:
                raise ValueError("input_invalid status cannot expose an invalid Job id.")
            return
        if self.job_id is None:
            raise ValueError("not_found and unavailable statuses require a canonical Job id.")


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
                or self.provider_class not in MODEL_INFER_PROVIDER_CLASSES
                or self.data_egress_class not in MODEL_INFER_DATA_EGRESS_CLASSES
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
