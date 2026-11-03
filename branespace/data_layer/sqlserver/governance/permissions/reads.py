"""Canonical grant reads in one native SQLServer snapshot."""

from contextlib import contextmanager
from dataclasses import asdict

from pyodbc import Error

from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot, decode
from branespace.data_layer.sqlserver.database.statements import rows
from branespace.data_layer.sqlserver.governance.permissions.batch import (
    candidate_facts,
    split_facts,
)
from branespace.data_layer.sqlserver.governance.permissions.queries import latest_fact
from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    parse_permission_grant_audit_payload,
    require_non_empty,
    validate_grant_status,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantAuditReadResult,
    PermissionGrantReadError,
)

_TYPES = (PERMISSION_GRANTED_EVENT_TYPE, PERMISSION_REVOKED_EVENT_TYPE)
_FAILED = "Permission grants contradict canonical authority or are unavailable."
_INVALID_AUDIT = "Permission audit event is invalid."
_KEYS = ("caller_plugin_id", "capability_name", "risk_class")


@contextmanager
def _snapshot(store):
    try:
        with authority_snapshot(store._connection, store._transactions):
            yield
    except Error, ValueError, TypeError, KeyError:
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
    expected = (
        PermissionGrantStatus.ACTIVE
        if event.event_type == PERMISSION_GRANTED_EVENT_TYPE
        else PermissionGrantStatus.REVOKED
    )
    if record.status is not expected:
        raise PermissionGrantReadError(_FAILED)
    grant = event if expected is PermissionGrantStatus.ACTIVE else _canonical(read_grant(), key)
    if (
        record.granted_by != grant.actor_id
        or grant.sequence > event.sequence
        or (expected is PermissionGrantStatus.REVOKED and record.revoked_by != event.actor_id)
    ):
        raise PermissionGrantReadError(_FAILED)
    return record


def _limit(value):
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("limit must be an integer between 1 and 100.")


def _canonical(row, key=None):
    if row is None:
        raise PermissionGrantReadError(_FAILED)
    event = Event(
        sequence=row["sequence"],
        id=row["id"],
        event_type=row["event_type"],
        actor_id=row["actor_id"],
        source=row["source"],
        payload=decode(row["payload_json"]),
        created_at=row["created_at"],
    )
    payload = parse_permission_grant_audit_payload(event.payload)
    if (
        event.source != PERMISSION_EVENT_SOURCE
        or event.event_type not in _TYPES
        or (key is not None and payload != asdict(key))
    ):
        raise PermissionGrantReadError(_FAILED)
    return event


def _audit(row):
    try:
        event, error = (_canonical(row), None)
    except PermissionGrantReadError, ValueError, TypeError, KeyError:
        event, error = (None, _INVALID_AUDIT)
    return PermissionGrantAuditReadResult(
        sequence=row["sequence"],
        event_id=row["id"],
        event_type=row["event_type"],
        created_at=row["created_at"],
        event=event,
        error=error,
    )


def _latest(store, key, *, grant_only=False):
    return latest_fact(store._connection, asdict(key), (_TYPES[0],) if grant_only else _TYPES)


def list_current_grants(
    store, *, caller_plugin_id=None, capability_name=None, status=None, limit=None
):
    if limit is not None:
        _limit(limit)
    filters = {}
    for name, value in (
        ("caller_plugin_id", caller_plugin_id),
        ("capability_name", capability_name),
    ):
        if value is not None:
            require_non_empty(name, value)
            filters[name] = value
    state = None if status is None else validate_grant_status(status).value
    with _snapshot(store):
        records = []
        for values, facts in candidate_facts(store, filters, state, limit, _TYPES):
            key = PermissionGrant(**dict(zip(_KEYS, values, strict=True)))
            projection, latest, grant = split_facts(store, values, facts)
            record = None if projection is None else PermissionGrantRecord(**projection)
            records.append(_validate_current(record, latest, lambda grant=grant: grant, key))
        return tuple(records)


def read_audit_after(store, *, after_sequence, limit):
    _limit(limit)
    if type(after_sequence) is not int or not 0 <= after_sequence < 2**63:
        raise ValueError("after_sequence must be a nonnegative ledger sequence.")
    with _snapshot(store):
        return tuple(
            _audit(record)
            for record in rows(
                store._connection,
                (
                    "SELECT * FROM events WHERE event_type IN (%(granted)s, %(revoked)s) AND "
                    "sequence > %(after_sequence)s ORDER BY sequence OFFSET 0 ROWS FETCH NEXT "
                    "%(row_limit)s ROWS ONLY"
                ),
                {
                    "granted": _TYPES[0],
                    "revoked": _TYPES[1],
                    "after_sequence": after_sequence,
                    "row_limit": limit,
                },
            )
        )
