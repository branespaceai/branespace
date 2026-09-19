"""Request normalization, idempotency values, and results for revectorization starts."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from branespace.kernel.domain.extensions.runtime import (
    Job,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MemorySettingsActionHostCommandName,
)
from branespace.kernel.domain.memory.revectorization_bindings import (
    MemoryRevectorizeAuthorityScope,
    MemoryRevectorizeBinding,
)

from .dtos import MemoryRevectorizationStartResult

MEMORY_REVECTORIZATION_START_COMMAND = (
    MemorySettingsActionHostCommandName.START_REVECTORIZATION.value
)


def _idempotency_scope(
    *,
    command_origin: str,
    authority_scope: str,
    provider_id: str,
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=MEMORY_REVECTORIZATION_START_COMMAND,
        command_origin=command_origin,
        authority_scope=authority_scope,
        caller_plugin_id=None,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        requested_provider_id=provider_id,
    )


def _start_request_digest(
    *,
    scope: CommandIdempotencyScope,
    binding: MemoryRevectorizeBinding,
    authority_scope: MemoryRevectorizeAuthorityScope,
) -> str:
    return command_idempotency_request_digest(
        scope=scope,
        payload={
            "provider_id": binding.provider_id,
            "memory_scope_id": binding.payload["memory_scope"]["memory_scope_id"],
            "desired_settings_revision": binding.payload["desired_settings_revision"],
            "binding": {"schema_id": binding.schema_id, "digest": binding.digest},
            "authority_scope": {
                "schema_id": authority_scope.schema_id,
                "digest": authority_scope.digest,
            },
        },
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
    scope = _require_bounded_text(verified_authority_scope, maximum_utf8_bytes=255)
    if idempotency_key is None:
        raise ValueError
    return scope, validate_idempotency_key(idempotency_key)


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser() for root in source_roots)
    if not roots:
        raise ValueError
    return roots


def _require_identifier(value: Any) -> str:
    return _require_bounded_text(value, maximum_utf8_bytes=255)


def _require_bounded_text(value: Any, *, maximum_utf8_bytes: int) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError
    try:
        if len(value.encode("utf-8")) > maximum_utf8_bytes:
            raise ValueError
    except UnicodeEncodeError:
        raise ValueError from None
    return value


def _safe_output_text(value: Any) -> str:
    try:
        return _require_bounded_text(value, maximum_utf8_bytes=255)
    except ValueError:
        return "invalid"


def _timestamp_string(value: datetime) -> str:
    if type(value) is not datetime:
        raise ValueError
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def _result(
    *,
    app_home: Path | None,
    command_origin: str,
    provider_id: str,
    memory_scope_id: str,
    expected_revision: str,
    state: str,
    reason: str,
    job: Job | None = None,
    idempotency_state: str | None = None,
    idempotency_reason: str | None = None,
    idempotency_record_state: str | None = None,
) -> MemoryRevectorizationStartResult:
    return MemoryRevectorizationStartResult(
        app_home=app_home,
        command_name=MEMORY_REVECTORIZATION_START_COMMAND,
        command_origin=command_origin,
        capability_name=MEMORY_REVECTORIZE_CAPABILITY_NAME,
        requested_provider_id=provider_id,
        memory_scope_id=memory_scope_id,
        expected_settings_revision=expected_revision,
        result_state=state,
        result_reason=reason,
        job_id=job.id if job is not None else None,
        job_state=job.state.value if job is not None else None,
        idempotency_state=idempotency_state,
        idempotency_reason=idempotency_reason,
        idempotency_record_state=idempotency_record_state,
    )
