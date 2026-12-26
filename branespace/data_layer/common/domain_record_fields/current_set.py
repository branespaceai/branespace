"""Exact current record selectors under their existing private native owner."""

from importlib import import_module

from branespace.data_layer.common.domain_record_fields.page_native import PageNative
from branespace.kernel.domain.domain_records.projections import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    _identity_values,
)
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def selectors(values):
    if (
        type(values) is not tuple
        or len(values) > 100
        or any(type(value) is not tuple or len(value) != 3 for value in values)
    ):
        raise RecordFieldsIntegrityError("Current record set selectors are invalid.")
    for value in values:
        _identity_values(*value)
    if len(set(values)) != len(values):
        raise RecordFieldsIntegrityError("Current record set repeats a selector.")
    return values


def current_rows(native, wanted):
    """Caller has pinned the owner; this performs no nested owner acquisition."""
    if not wanted:
        return ()
    values, predicates = {}, []
    if native.engine in ("mysql", "oracle", "sqlserver"):
        adapter = import_module(f"branespace.data_layer.{native.engine}.extensions.domain_records")
        for index, coordinate in enumerate(wanted):
            values["k" + str(index)] = adapter._key(*coordinate)
        predicates.append(
            "c.storage_key IN (" + ",".join(native.bind(name) for name in values) + ")"
        )
    else:
        for index, coordinate in enumerate(wanted):
            terms = []
            for name, value in zip(
                ("declaring_plugin_id", "record_type_id", "record_id"), coordinate, strict=True
            ):
                parameter = name + str(index)
                values[parameter] = value
                terms.append("c." + name + "=" + native.bind(parameter))
            predicates.append("(" + " AND ".join(terms) + ")")
    principal = native.store._principal_scope
    values.update(principal=principal.principal_id, space=principal.private_space_id)
    private = (
        f"EXISTS (SELECT 1 FROM {native.table('resource_ownerships')} own "
        f"WHERE own.resource_id=c.record_id AND own.principal_id={native.bind('principal')} "
        f"AND own.private_space_id={native.bind('space')})"
    )
    columns = "c.*"
    if native.engine == "oracle":
        columns += (
            ",DBMS_LOB.GETLENGTH(c.summary) AS summary_chars,"
            "DBMS_LOB.GETLENGTH(c.semantic_text) AS semantic_text_chars"
        )
    sql = (
        f"SELECT {columns} FROM {native.table('plugin_domain_record_current')} c WHERE ("
        + " OR ".join(predicates)
        + ") AND "
        + private
        + " ORDER BY c.record_id"
    )
    found = {}
    for raw in native.rows(sql, values, limit=len(wanted)):
        row = native.store._decode_row(raw)
        coordinate = row.declaring_plugin_id, row.record_type_id, row.record_id
        if coordinate not in wanted or coordinate in found:
            raise RecordFieldsIntegrityError("Current record set has contradictory coordinates.")
        found[coordinate] = row
    return tuple(found.get(coordinate) for coordinate in wanted)


def read_many(store, wanted, *, engine):
    wanted = selectors(wanted)
    if not wanted:
        return ()
    native = PageNative(engine, store)
    transactions = store._transactions
    if (
        engine == "sqlite"
        and transactions is not None
        and transactions._scope is None
        and transactions._storage_phase is None
        and transactions._phase_guard is None
    ):
        if (
            transactions._connection is not store._connection
            or transactions._read_token is None
            or not store._connection.in_transaction
            or type(store._principal_scope) is not PrincipalScope
            or store._ownership is None
            or store._ownership._connection is not store._connection
            or store._ownership._transactions is not transactions
        ):
            raise TransactionScopeError("Current record set requires its original read owner.")
        return tuple(
            store.get(declaring_plugin_id=plugin, record_type_id=kind, record_id=identity)
            for plugin, kind, identity in wanted
        )
    with native.original_owner():
        rows = current_rows(native, wanted)
        identities = tuple(dict.fromkeys(row.record_id for row in rows if row is not None))
        owners = store._ownership.get_owned_many(identities, store._principal_scope)
        if any(owner is None for owner in owners):
            raise ResourceAuthorityError("Private record authority is unavailable.")
        return rows


def require_owned_ids(store, identities):
    """Stream a selected corpus in bounded sets, without a total valid-state cap."""
    from itertools import batched

    if store._principal_scope is None:
        return
    for chunk in batched(identities, 100, strict=False):
        wanted = tuple(dict.fromkeys(chunk))
        if any(
            value is None
            for value in store._ownership.get_owned_many(wanted, store._principal_scope)
        ):
            raise ResourceAuthorityError("Private record authority is unavailable.")


def decode_current_row(row) -> DomainRecordCurrentRow:
    return DomainRecordCurrentRow(
        declaring_plugin_id=row["declaring_plugin_id"],
        record_type_id=row["record_type_id"],
        record_id=row["record_id"],
        declaration_digest=row["declaration_digest"],
        stable_brane_type=row["stable_brane_type"],
        version_brane_type=row["version_brane_type"],
        revision=row["revision"],
        current_version_brane_id=row["current_version_brane_id"],
        content_object_id=row["content_object_id"],
        lifecycle_state=DomainRecordLifecycleState(row["lifecycle_state"]),
        label=row["label"],
        summary=row["summary"],
        semantic_text=row["semantic_text"],
        created_event_id=row["created_event_id"],
        created_event_sequence=row["created_event_sequence"],
        created_event_at=row["created_event_at"],
        changed_event_id=row["changed_event_id"],
        changed_event_sequence=row["changed_event_sequence"],
        changed_event_at=row["changed_event_at"],
    )


def decode_rows(store, rows):
    values = tuple(store._decode_row(row) for row in rows)
    require_owned_ids(store, (row.record_id for row in values))
    return values
