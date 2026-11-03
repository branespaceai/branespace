from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    CommandIdempotencyOutcomeUnknown,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.governance.local_access.http_setup import (
    IDEMPOTENCY_TTL,
    timestamp_string,
    utc_now,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.storage import storage_error_identity

from .commands import (
    _ARTIFACT_OPERATION_ERRORS,
    ARTIFACT_IMPORT_COMMAND,
    ArtifactImportError,
    ArtifactImportOutcomeUnknown,
    artifact_storage_scope,
    import_artifact,
    validate_artifact_content,
    validate_artifact_display_name,
    validate_artifact_media_type,
)
from .dtos import ArtifactImportResult, LocalHttpArtifactImportResult
from .receipts import require_completed_import

ARTIFACT_IMPORT_FAILURE_CATEGORY = "artifact_import"
ARTIFACT_IMPORT_FAILURE_REASON = "command_failed"
_LOGGER = logging.getLogger(__name__)


def _report_import_failure(stage: str, error: Exception) -> None:
    """Keep phase and closed error identities, never file, authority or exception prose."""
    with suppress(Exception):
        families, database_errors, seen = [], [], set()
        current = error
        for _ in range(8):
            if current is None or id(current) in seen:
                break
            seen.add(id(current))
            family = next(
                (
                    kind.__name__
                    for kind in (OSError, ValueError, TypeError, RuntimeError)
                    if isinstance(current, kind)
                ),
                "Exception",
            )
            families.append(family)
            identity = storage_error_identity(current)
            if identity is not None:
                name, code = identity
                label = name if code is None else f"{name}:{code}"
                if label not in database_errors:
                    database_errors.append(label)
            current = current.__cause__ or current.__context__
        _LOGGER.warning(
            "artifact_import_failure stage=%s exception_families=%s database_errors=%s",
            stage,
            ",".join(families),
            ",".join(database_errors) or "unavailable",
        )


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
    storage_provider: ConversationStorageProvider | None = None,
) -> LocalHttpArtifactImportResult:
    normalized_content = validate_artifact_content(content)
    normalized_name = validate_artifact_display_name(display_name)
    normalized_media_type = validate_artifact_media_type(media_type)
    if storage_provider is None:
        acknowledged = False
        with artifact_storage_scope(
            resolve_home(home), preserve_result=lambda: acknowledged
        ) as provider:
            result = import_artifact_from_local_http(
                home=home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                plugin_source_roots=plugin_source_roots,
                content=content,
                display_name=display_name,
                media_type=media_type,
                actor_id=actor_id,
                clock=clock,
                storage_provider=provider,
            )
            acknowledged = True
        return result
    # One retained selection spans the separately committed receipt and graph.
    provider = storage_provider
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
    try:
        reservation = reserve_command_idempotency(
            scope=scope,
            idempotency_key=idempotency_key,
            request_digest=request_digest,
            selected_provider_id=None,
            invocation_id=None,
            now=timestamp_string(now),
            expires_at=timestamp_string(now + IDEMPOTENCY_TTL),
            storage_provider=provider,
        )
    except CommandIdempotencyOutcomeUnknown as exc:
        _report_import_failure("reservation", exc)
        raise ArtifactImportOutcomeUnknown(
            "artifact import reservation outcome is unknown; inspect before retrying."
        ) from None
    except CommandIdempotencyCommandError as exc:
        _report_import_failure("reservation", exc)
        raise ArtifactImportError("artifact import reservation is unavailable.") from None
    except Exception as exc:
        _report_import_failure("reservation", exc)
        raise
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
            try:
                require_completed_import(
                    provider,
                    observed=reservation.record,
                    home=resolve_home(home),
                    content_object_id=payload["content_object_id"],
                    content_size_bytes=len(normalized_content),
                )
            except (
                *_ARTIFACT_OPERATION_ERRORS,
                ValueError,
                OSError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
            ):
                raise ArtifactImportOutcomeUnknown(
                    "artifact import result cannot be confirmed; inspect before retrying."
                ) from None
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
            storage_provider=provider,
        )
    except ArtifactImportOutcomeUnknown as exc:
        # The original reservation must continue to fence any possible commit.
        _report_import_failure("graph", exc)
        raise
    except ArtifactImportError as exc:
        _report_import_failure("graph", exc)
        with suppress(CommandIdempotencyCommandError):
            fail_command_idempotency(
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
                storage_provider=provider,
            )
        raise
    except Exception as exc:
        _report_import_failure("graph", exc)
        raise

    try:
        completed = complete_command_idempotency(
            expected_reservation=reservation.record,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=None,
            invocation_id=artifact.artifact_id,
            trace_event_id=None,
            trace_event_sequence=None,
            now=timestamp_string(clock()),
            storage_provider=provider,
        )
    except CommandIdempotencyCommandError as exc:
        _report_import_failure("completion", exc)
        raise ArtifactImportOutcomeUnknown(
            "artifact import outcome is unknown; inspect durable state before retrying."
        ) from exc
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
