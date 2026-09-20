from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.governance.local_access.http_setup import (
    IDEMPOTENCY_TTL,
    timestamp_string,
    utc_now,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.objects import ObjectId

from .commands import (
    ARTIFACT_IMPORT_COMMAND,
    ArtifactImportError,
    ArtifactImportOutcomeUnknown,
    import_artifact,
    validate_artifact_content,
    validate_artifact_display_name,
    validate_artifact_media_type,
)
from .dtos import ArtifactImportResult, LocalHttpArtifactImportResult

ARTIFACT_IMPORT_FAILURE_CATEGORY = "artifact_import"
ARTIFACT_IMPORT_FAILURE_REASON = "command_failed"


def import_artifact_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    content: bytes,
    display_name: str,
    media_type: str | None,
    actor_id: str | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpArtifactImportResult:
    normalized_content = validate_artifact_content(content)
    normalized_name = validate_artifact_display_name(display_name)
    normalized_media_type = validate_artifact_media_type(media_type)
    scope = CommandIdempotencyScope(
        command_name=ARTIFACT_IMPORT_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
    )
    payload = {
        "display_name_sha256": hashlib.sha256(normalized_name.encode("utf-8")).hexdigest(),
        "media_type": normalized_media_type,
        "content_size_bytes": len(normalized_content),
        "content_object_id": ObjectId.from_bytes(normalized_content).value,
    }
    request_digest = command_idempotency_request_digest(scope=scope, payload=payload)
    now = clock()
    reservation = reserve_command_idempotency(
        home=home,
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=None,
        invocation_id=None,
        now=timestamp_string(now),
        expires_at=timestamp_string(now + IDEMPOTENCY_TTL),
    )
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return _duplicate_result(reservation)

    try:
        artifact = import_artifact(
            home=home,
            plugin_source_roots=plugin_source_roots,
            content=normalized_content,
            display_name=normalized_name,
            media_type=normalized_media_type,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=actor_id,
        )
    except ArtifactImportOutcomeUnknown:
        # The original reservation must continue to fence any possible commit.
        raise
    except ArtifactImportError:
        with suppress(CommandIdempotencyCommandError):
            fail_command_idempotency(
                home=home,
                expected_reservation=reservation.record,
                scope=scope,
                idempotency_key=idempotency_key,
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category=ARTIFACT_IMPORT_FAILURE_CATEGORY,
                failure_reason=ARTIFACT_IMPORT_FAILURE_REASON,
                now=timestamp_string(clock()),
            )
        raise

    try:
        completed = complete_command_idempotency(
            home=home,
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=None,
            invocation_id=artifact.artifact_id,
            trace_event_id=None,
            trace_event_sequence=None,
            now=timestamp_string(clock()),
        )
    except CommandIdempotencyCommandError:
        raise ArtifactImportOutcomeUnknown(
            "artifact import outcome is unknown; inspect durable state before retrying."
        ) from None
    return _completed_result(reservation, completed, artifact)


def _duplicate_result(
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpArtifactImportResult:
    record = reservation.record
    state = (
        "idempotency_conflict"
        if reservation.state is CommandIdempotencyReservationState.CONFLICT
        else reservation.state.value
    )
    return LocalHttpArtifactImportResult(
        command_name=ARTIFACT_IMPORT_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state=state,
        result_reason=reservation.reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value,
        idempotency_failure_category=record.failure_category,
        idempotency_failure_reason=record.failure_reason,
        artifact_id=record.invocation_id,
        artifact=None,
    )


def _completed_result(
    reservation: CommandIdempotencyReservationResult,
    record: CommandIdempotencyRecord,
    artifact: ArtifactImportResult,
) -> LocalHttpArtifactImportResult:
    return LocalHttpArtifactImportResult(
        command_name=ARTIFACT_IMPORT_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state="completed",
        result_reason="artifact import completed.",
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value,
        idempotency_failure_category=record.failure_category,
        idempotency_failure_reason=record.failure_reason,
        artifact_id=artifact.artifact_id,
        artifact=artifact,
    )
