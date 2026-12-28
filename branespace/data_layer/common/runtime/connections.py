"""Connection projections and their canonical lifecycle evidence."""

import hashlib
import json

from branespace.kernel.domain.substrate.connections import (
    ConnectionDefaultRecord,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)

_SNAPSHOT_FIELDS = (
    "connection_id",
    "display_name",
    "connection_type_id",
    "declaring_plugin_id",
    "connection_type_digest",
    "settings",
    "secret_refs",
)

_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def _snapshot(
    connection_id,
    display_name,
    connection_type_id,
    declaring_plugin_id,
    connection_type_digest,
    settings,
    secret_refs,
):
    record = ConnectionRecord(
        connection_id=connection_id,
        display_name=display_name,
        connection_type_id=connection_type_id,
        declaring_plugin_id=declaring_plugin_id,
        connection_type_digest=connection_type_digest,
        status=ConnectionStatus.ACTIVE,
        settings=settings,
        secret_refs=secret_refs,
        created_at="1970-01-01T00:00:00.000Z",
        updated_at="1970-01-01T00:00:00.000Z",
    )
    values = {key: getattr(record, key) for key in _SNAPSHOT_FIELDS[:5]}
    for field in ("settings", "secret_refs"):
        values[field + "_json"] = json.dumps(
            to_json_compatible(getattr(record, field)),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    return values


def _record(record):
    try:
        values = dict(record)
        for field in ("settings", "secret_refs"):
            values[field] = json.loads(
                values.pop(field + "_json"), object_pairs_hook=json_object_without_duplicate_keys
            )
        return ConnectionRecord(**values)
    except ValueError, TypeError, KeyError, RecursionError:
        pass
    raise ConnectionValidationError("persisted connection row is malformed.")


def ordered_connections(records):
    # Sort the complete inventory without truncating CLOBs or using linguistic defaults.
    return tuple(
        sorted(
            records,
            key=lambda record: (
                record.connection_type_id,
                record.display_name,
                record.connection_id,
            ),
        )
    )


def joined_connection(row, decode, fields):
    """Decode the projection first, even if its joined event is absent."""
    if row is None:
        return None, None
    record = decode({key: value for key, value in dict(row).items() if not key.startswith("fact_")})
    fact = None if row["fact_sequence"] is None else {name: row["fact_" + name] for name in fields}
    return record, fact


def checked_revision(record, event, payload):
    if event.sequence >= 2**63 or any(
        getattr(record, name) != payload[name] for name in _SNAPSHOT_FIELDS
    ):
        raise ConnectionValidationError("connection projection does not match its current event.")
    return record, event.sequence


def required_connection(self, connection_id):
    record = self.get(connection_id)
    if record is None:
        raise ConnectionValidationError("connection was not persisted.")
    return record


def require_default_connection(record, connection_type_id):
    if record.status is not ConnectionStatus.ACTIVE:
        raise ConnectionValidationError("default connection must be active.")
    if record.connection_type_id != connection_type_id:
        raise ConnectionValidationError("default connection type does not match.")


def indexed_default(record, connection_type_id):
    if record is None:
        return None
    if record["connection_type_id"] != connection_type_id:
        raise ConnectionValidationError("connection default index is inconsistent.")
    return ConnectionDefaultRecord(**record)


def _type_key(connection_type_id):
    return hashlib.sha256(connection_type_id.encode("utf-8")).digest()


def _require_changed(count):
    if count != 1:
        raise ConnectionValidationError("connection revision is no longer current.")
