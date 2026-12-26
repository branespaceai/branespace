"""Current record projection checks under the caller's native transaction."""

from branespace.kernel.domain.domain_records.projections import (
    DomainRecordCurrentRow,
    DomainRecordProjectionConflict,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError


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
