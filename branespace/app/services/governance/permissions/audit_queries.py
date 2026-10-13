from __future__ import annotations

from pathlib import Path
from time import monotonic

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.permissions import (
    PermissionValidationError,
    parse_permission_grant_audit_payload,
    permission_grant_audit_action_for_event_type,
    require_non_empty,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantAuditReadResult,
    PermissionGrantReadError,
)

from .dtos import (
    InvalidPermissionGrantAuditEntry,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
)
from .storage import permission_read_session

DEFAULT_PERMISSION_GRANT_AUDIT_LIMIT = 50
MAX_PERMISSION_GRANT_AUDIT_LIMIT = 100
# Operational scan guards: elapsed time is checked between bounded native pages.
# They do not interrupt a running SQLite statement or promise a wall-time bound.
MAX_PERMISSION_AUDIT_SCAN_ROWS = 10_000
PERMISSION_AUDIT_PAGE_BUDGET_SECONDS = 5.0
PERMISSION_AUDIT_BUDGET_EXHAUSTED = "Permission audit inspection budget exhausted."


def list_permission_grant_audit_entries(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = DEFAULT_PERMISSION_GRANT_AUDIT_LIMIT,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
    storage_provider: ConversationStorageProvider | None = None,
) -> PermissionGrantAuditListResult:
    normalized_after_sequence = _validate_after_sequence(after_sequence)
    normalized_limit = _validate_limit(limit)
    normalized_caller_plugin_id = _validate_optional_filter(
        "caller_plugin_id",
        caller_plugin_id,
    )
    normalized_capability_name = _validate_optional_filter(
        "capability_name",
        capability_name,
    )
    app_home = resolve_home(home)
    entries: list[PermissionGrantAuditEntry] = []
    invalid_entries: list[InvalidPermissionGrantAuditEntry] = []
    read_after_sequence = normalized_after_sequence
    inspected_rows = 0
    started_at = monotonic()

    try:
        with permission_read_session(app_home, storage_provider) as session:
            while len(entries) + len(invalid_entries) < normalized_limit:
                if (
                    inspected_rows >= MAX_PERMISSION_AUDIT_SCAN_ROWS
                    or monotonic() - started_at >= PERMISSION_AUDIT_PAGE_BUDGET_SECONDS
                ):
                    raise PermissionGrantReadError(PERMISSION_AUDIT_BUDGET_EXHAUSTED)
                event_results = session.permissions.read_audit_after(
                    after_sequence=read_after_sequence,
                    limit=min(normalized_limit, MAX_PERMISSION_AUDIT_SCAN_ROWS - inspected_rows),
                )
                inspected_rows += len(event_results)
                if not event_results:
                    break

                for result in event_results:
                    read_after_sequence = result.sequence
                    if result.event is None:
                        invalid_entries.append(_invalid_entry_from_read_result(result))
                    else:
                        try:
                            entry = _entry_from_event(result.event)
                        except PermissionValidationError as exc:
                            invalid_entries.append(
                                _invalid_entry_from_event(result.event, str(exc))
                            )
                        else:
                            if _entry_matches_filters(
                                entry,
                                caller_plugin_id=normalized_caller_plugin_id,
                                capability_name=normalized_capability_name,
                            ):
                                entries.append(entry)
                    if len(entries) + len(invalid_entries) >= normalized_limit:
                        break
    except PermissionGrantReadError as exc:
        return PermissionGrantAuditListResult(
            app_home=app_home,
            database_error=str(exc),
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            returned_count=0,
            invalid_entry_count=0,
            entries=(),
            invalid_entries=(),
        )

    return PermissionGrantAuditListResult(
        app_home=app_home,
        database_error=None,
        after_sequence=normalized_after_sequence,
        limit=normalized_limit,
        caller_plugin_id=normalized_caller_plugin_id,
        capability_name=normalized_capability_name,
        returned_count=len(entries) + len(invalid_entries),
        invalid_entry_count=len(invalid_entries),
        entries=tuple(entries),
        invalid_entries=tuple(invalid_entries),
    )


def _validate_after_sequence(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("after_sequence must be an integer.")
    if value < 0:
        raise ValueError("after_sequence must be non-negative.")
    return value


def _validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be between 1 and 100.")
    if value < 1 or value > MAX_PERMISSION_GRANT_AUDIT_LIMIT:
        raise ValueError("limit must be between 1 and 100.")
    return value


def _validate_optional_filter(field_name: str, value: str | None) -> str | None:
    if value is None:
        return None
    try:
        require_non_empty(field_name, value)
    except PermissionValidationError as exc:
        raise ValueError(str(exc)) from exc
    return value


def _entry_from_event(event: Event) -> PermissionGrantAuditEntry:
    action = permission_grant_audit_action_for_event_type(event.event_type)
    parsed = parse_permission_grant_audit_payload(event.payload)
    return PermissionGrantAuditEntry(
        sequence=event.sequence,
        event_id=event.id,
        actor_id=event.actor_id,
        source=event.source,
        created_at=event.created_at,
        action=action.value,
        caller_plugin_id=parsed["caller_plugin_id"],
        capability_name=parsed["capability_name"],
        risk_class=parsed["risk_class"],
    )


def _entry_matches_filters(
    entry: PermissionGrantAuditEntry,
    *,
    caller_plugin_id: str | None,
    capability_name: str | None,
) -> bool:
    if caller_plugin_id is not None and entry.caller_plugin_id != caller_plugin_id:
        return False
    return capability_name is None or entry.capability_name == capability_name


def _invalid_entry_from_event(
    event: Event,
    error: str,
) -> InvalidPermissionGrantAuditEntry:
    return InvalidPermissionGrantAuditEntry(
        sequence=event.sequence,
        event_id=event.id,
        created_at=event.created_at,
        event_type=event.event_type,
        error=error or "event row could not be materialized.",
    )


def _invalid_entry_from_read_result(
    result: PermissionGrantAuditReadResult,
) -> InvalidPermissionGrantAuditEntry:
    return InvalidPermissionGrantAuditEntry(
        sequence=result.sequence,
        event_id=result.event_id,
        created_at=result.created_at,
        event_type=result.event_type,
        error=result.error or "event row could not be materialized.",
    )
