"""Current record projection checks under the caller's native transaction."""

from branespace.kernel.domain.domain_records.projections import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    DomainRecordProjectionConflict,
    _next_revision,
    _require_unpadded,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError

REPLACEMENT_FIELDS = (
    "declaration_digest",
    "revision",
    "current_version_brane_id",
    "content_object_id",
    "label",
    "summary",
    "semantic_text",
    "changed_event_id",
    "changed_event_sequence",
    "changed_event_at",
)


def for_private_scope(store, principal_scope):
    if store._ownership is None or store._transactions is None:
        raise ResourceAuthorityError("Private record storage is unavailable.")
    store._ownership.require_private_scope(principal_scope)
    return type(store)(
        store._connection,
        transactions=store._transactions,
        ownership=store._ownership,
        principal_scope=principal_scope,
    )


def require_owned(store, record_id):
    if (
        store._principal_scope is not None
        and store._ownership.get_owned(record_id, store._principal_scope) is None
    ):
        raise ResourceAuthorityError("Private record authority is unavailable.")


def field_store(store, fields_type):
    return fields_type(
        store._connection,
        transactions=store._transactions,
        ownership=store._ownership,
        principal=store._principal_scope,
    )


def bind_private_fields(store, principal):
    store._ownership.require_private_scope(principal)
    return type(store)(
        store._connection,
        transactions=store._transactions,
        ownership=store._ownership,
        principal=principal,
    )


def persisted(
    store, declaring_plugin_id: str, record_type_id: str, record_id: str
) -> DomainRecordCurrentRow:
    row = store.get(
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        record_id=record_id,
    )
    if row is None:
        raise DomainRecordProjectionConflict("domain record projection was not persisted.")
    return row


def require_change_event(
    changed_event_id: str, changed_event_sequence: int, changed_event_at: str
) -> None:
    _require_unpadded("changed_event_id", changed_event_id)
    _require_unpadded("changed_event_at", changed_event_at)
    if type(changed_event_sequence) is not int or changed_event_sequence < 1:
        raise ValueError("changed_event_sequence must be a positive integer.")


def replacement(
    store,
    *,
    declaring_plugin_id: str,
    record_type_id: str,
    record_id: str,
    declaration_digest: str,
    expected_revision: int,
    current_version_brane_id: str,
    content_object_id: str,
    label: str,
    summary: str,
    semantic_text: str,
    changed_event_id: str,
    changed_event_sequence: int,
    changed_event_at: str,
) -> DomainRecordCurrentRow:
    current = store.get(
        declaring_plugin_id=declaring_plugin_id,
        record_type_id=record_type_id,
        record_id=record_id,
    )
    if current is None:
        raise DomainRecordProjectionConflict("domain record projection was not found.")
    return DomainRecordCurrentRow(
        declaring_plugin_id=current.declaring_plugin_id,
        record_type_id=current.record_type_id,
        record_id=current.record_id,
        declaration_digest=declaration_digest,
        stable_brane_type=current.stable_brane_type,
        version_brane_type=current.version_brane_type,
        revision=_next_revision(expected_revision),
        current_version_brane_id=current_version_brane_id,
        content_object_id=content_object_id,
        lifecycle_state=DomainRecordLifecycleState.ACTIVE,
        label=label,
        summary=summary,
        semantic_text=semantic_text,
        created_event_id=current.created_event_id,
        created_event_sequence=current.created_event_sequence,
        created_event_at=current.created_event_at,
        changed_event_id=changed_event_id,
        changed_event_sequence=changed_event_sequence,
        changed_event_at=changed_event_at,
    )
