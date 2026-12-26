"""Canonical generic permission reads over the selected SQLite authority session."""

import sqlite3
from contextlib import contextmanager, nullcontext
from dataclasses import asdict

from branespace.data_layer.common.authorization_journal.resource.permissions import (
    _FAILED,
    _TYPES,
    _limit,
    canonical_grant_event,
    checked_grant_record,
    current_grant_status,
    require_audit_window,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    require_non_empty,
    validate_grant_status,
)
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantAuditReadResult,
    PermissionGrantReadError,
)

_INVALID_AUDIT = "Permission audit event is invalid."
_KEYS = ("caller_plugin_id", "capability_name", "risk_class")
_FIELDS = (*_KEYS, "granted_by", "granted_at", "status", "revoked_by", "revoked_at")
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


@contextmanager
def _snapshot(store):
    try:
        boundary = (
            nullcontext()
            if store._connection.in_transaction
            else sqlite_read_snapshot(store._connection, transactions=store._transactions)
        )
        with boundary:
            yield
    except sqlite3.Error, ValueError, TypeError, KeyError:
        raise PermissionGrantReadError(_FAILED) from None


def get_current_grant(store, *, caller_plugin_id, capability_name, risk_class):
    key = PermissionGrant(caller_plugin_id, capability_name, risk_class)
    with _snapshot(store):
        record = store._get_projection(**asdict(key))
        latest = _latest(store, key)
        if record is None and latest is None:
            return None
        return _validate_current(record, latest, lambda: _latest(store, key, grant_only=True), key)


def _validate_current(record, latest, read_grant, key):
    if record is None or latest is None:
        raise PermissionGrantReadError(_FAILED)
    event = _canonical(latest, key)
    expected = current_grant_status(record, event)
    grant = event if expected is PermissionGrantStatus.ACTIVE else _canonical(read_grant(), key)
    return checked_grant_record(record, event, grant, expected)


def _latest(store, key, *, grant_only=False):
    return store._connection.execute(
        """SELECT * FROM events WHERE event_type IN (?, ?)
            AND json_extract(payload_json, '$.caller_plugin_id') = ?
            AND json_extract(payload_json, '$.capability_name') = ?
            AND json_extract(payload_json, '$.risk_class') = ?
            ORDER BY sequence DESC LIMIT 1""",
        (
            _TYPES[0],
            _TYPES[0] if grant_only else _TYPES[1],
            key.caller_plugin_id,
            key.capability_name,
            key.risk_class.value,
        ),
    ).fetchone()


def list_current_grants(
    store, *, caller_plugin_id=None, capability_name=None, status=None, limit=None
):
    if limit is not None:
        _limit(limit)
    filters, values = [], []
    for name, value in (
        ("caller_plugin_id", caller_plugin_id),
        ("capability_name", capability_name),
    ):
        if value is not None:
            require_non_empty(name, value)
            filters.append(f"{name} = ?")
            values.append(value)
    if status is not None:
        filters.append("status = ?")
        values.append(validate_grant_status(status).value)
    predicate = " WHERE " + " AND ".join(filters) if filters else ""
    query = """WITH facts AS (
        SELECT sequence, id, event_type, actor_id, source, payload_json, created_at,
            json_extract(payload_json, '$.caller_plugin_id') AS caller_plugin_id,
            json_extract(payload_json, '$.capability_name') AS capability_name,
            json_extract(payload_json, '$.risk_class') AS risk_class
        FROM events WHERE event_type IN (?, ?)
    ), ranked AS (
        SELECT *, ROW_NUMBER() OVER (
            PARTITION BY caller_plugin_id, capability_name, risk_class
            ORDER BY sequence DESC) AS ordinal FROM facts
    ), candidates AS (
        SELECT caller_plugin_id, capability_name, risk_class, status FROM permission_grants
        UNION
        SELECT caller_plugin_id, capability_name, risk_class,
            CASE WHEN event_type = ? THEN 'active' ELSE 'revoked' END AS status
        FROM ranked WHERE ordinal = 1
    ), selected AS (
        SELECT DISTINCT caller_plugin_id, capability_name, risk_class FROM candidates"""
    query += predicate + " ORDER BY caller_plugin_id, capability_name, risk_class"
    parameters = [*_TYPES, _TYPES[0], *values]
    if limit is not None:
        query += " LIMIT ?"
        parameters.append(limit)
    # Keep candidate status/filter/limit semantics, then attach both sides of
    # canonical validation in the same statement. No candidate performs a get().
    query += ") SELECT "
    columns = [f"k.{name}" for name in _KEYS]
    columns += [f"p.{name} AS p_{name}" for name in _FIELDS]
    columns += [
        f"{alias}.{name} AS {alias}_{name}" for alias in ("e", "g") for name in _EVENT_FIELDS
    ]
    query += ", ".join(columns) + " FROM selected k "
    query += "LEFT JOIN permission_grants p ON " + " AND ".join(
        f"p.{name}=k.{name}" for name in _KEYS
    )
    query += " LEFT JOIN ranked e ON e.ordinal=1 AND "
    query += " AND ".join(f"e.{name}=k.{name}" for name in _KEYS)
    # Active records use the already fetched current grant event. Only revoked
    # records need an older grant event to prove their original granting actor.
    query += " LEFT JOIN facts g ON e.event_type=? AND g.sequence=("
    query += "SELECT MAX(gf.sequence) FROM facts gf WHERE gf.event_type=? AND "
    query += " AND ".join(f"gf.{name}=k.{name}" for name in _KEYS) + ")"
    parameters.extend((_TYPES[1], _TYPES[0]))
    query += " ORDER BY " + ", ".join(f"k.{name}" for name in _KEYS)
    with _snapshot(store):
        rows = store._connection.execute(query, parameters).fetchall()
        return tuple(_batch_record(row) for row in rows)


def _batch_record(row):
    key = PermissionGrant(**{name: row[name] for name in _KEYS})
    record = (
        None
        if row["p_caller_plugin_id"] is None
        else PermissionGrantRecord(**{name: row["p_" + name] for name in _FIELDS})
    )

    def event(alias):
        return (
            None
            if row[alias + "_id"] is None
            else {name: row[alias + "_" + name] for name in _EVENT_FIELDS}
        )

    return _validate_current(record, event("e"), lambda: event("g"), key)


def read_audit_after(store, *, after_sequence, limit):
    require_audit_window(after_sequence, limit)
    with _snapshot(store):
        rows = store._connection.execute(
            "SELECT * FROM events WHERE event_type IN (?, ?) AND sequence > ? "
            "ORDER BY sequence LIMIT ?",
            (*_TYPES, after_sequence, limit),
        ).fetchall()
        return tuple(_audit(row) for row in rows)


def _canonical(row, key=None):
    if row is None:
        raise PermissionGrantReadError(_FAILED)
    event = event_from_row(row)
    return canonical_grant_event(event, key)


def _audit(row):
    try:
        event, error = _canonical(row), None
    except PermissionGrantReadError, ValueError, TypeError, KeyError:
        event, error = None, _INVALID_AUDIT
    return PermissionGrantAuditReadResult(
        sequence=row["sequence"],
        event_id=row["id"],
        event_type=row["event_type"],
        created_at=row["created_at"],
        event=event,
        error=error,
    )
