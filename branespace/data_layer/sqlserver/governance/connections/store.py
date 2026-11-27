"""Native connection projections; credential values remain in the host vault."""

import hashlib
import json

from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.data_layer.sqlserver.substrate.events import _event
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionDefaultRecord,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    parse_connection_created_payload,
    parse_connection_updated_payload,
    validate_connection_id,
    validate_connection_type_id,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)

_UTC_NOW = "CONVERT(nvarchar(23),CAST(SYSUTCDATETIME() AS datetime2(3)),126)+N'Z'"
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
_LATEST_EVENT = (
    "SELECT * FROM events WHERE source=%(source)s AND event_type IN (%(created)s, %(updated)s, "
    "%(disabled)s, %(deleted)s) AND ((CASE "
    "[__core__].core_json_type(payload_json,N'$',N'connection_id') WHEN 0 THEN 'null' WHEN 1 "
    "THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN 'array' WHEN 5 THEN "
    "'object' END)='string' AND "
    "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'connection_id',N'1')"
    " COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(connection_id)s)) ORDER "
    "BY sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY"
)


class SQLServerConnectionStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    def get_active_with_event_revision(self, connection_id):
        connection_id = validate_connection_id(connection_id)

        def read():
            return self._read_active_with_event_revision(connection_id)

        if not native_readers_match((self,), _CONNECTION_READERS, self._connection):
            return read()
        return read_observed_record(
            self,
            participant="connections",
            key=("active_revision", connection_id),
            read=read,
        )

    def _read_active_with_event_revision(self, connection_id):
        connection_id = validate_connection_id(connection_id)
        with self._transactions.coherent_read():
            native = (
                type(self) is SQLServerConnectionStore
                and getattr(self.get, "__func__", None) is _ORIGINAL_GET
            )
            record = None if native else self.get(connection_id)
            statement = _LATEST_EVENT
            parameters = {
                "source": CONNECTION_EVENT_SOURCE,
                "created": CONNECTION_CREATED_EVENT_TYPE,
                "updated": CONNECTION_UPDATED_EVENT_TYPE,
                "disabled": CONNECTION_DISABLED_EVENT_TYPE,
                "deleted": CONNECTION_DELETED_EVENT_TYPE,
                "connection_id": connection_id,
            }
            if native:
                # Acquire the projection and canonical lifecycle fact in one snapshot row.
                statement = (
                    "SELECT c.*, "
                    + ", ".join(f"e.{name} AS fact_{name}" for name in _EVENT_FIELDS)
                    + " FROM connections c LEFT JOIN ("
                    + statement
                    + ") e ON 1=1"
                    + " WHERE c.connection_id = %(connection_id)s"
                )
            fact = row(self._connection, statement, parameters)
            if native:
                record = (
                    None
                    if fact is None
                    else _record(
                        {
                            key: value
                            for key, value in dict(fact).items()
                            if not key.startswith("fact_")
                        }
                    )
                )
                fact = (
                    None
                    if fact is None or fact["fact_sequence"] is None
                    else {name: fact["fact_" + name] for name in _EVENT_FIELDS}
                )
            return _active_record(record, fact)

    def create(
        self,
        *,
        connection_id,
        display_name,
        connection_type_id,
        declaring_plugin_id,
        connection_type_digest,
        settings,
        secret_refs,
    ):
        self._transactions.require_writable(self._connection)
        values = _snapshot(
            connection_id,
            display_name,
            connection_type_id,
            declaring_plugin_id,
            connection_type_digest,
            settings,
            secret_refs,
        )
        execute(
            self._connection,
            (
                "INSERT INTO connections (connection_id, display_name, connection_type_id, "
                "declaring_plugin_id, connection_type_digest, settings_json, secret_refs_json, "
                "status) VALUES (%(connection_id)s, %(display_name)s, %(connection_type_id)s, "
                "%(declaring_plugin_id)s, %(connection_type_digest)s, %(settings_json)s, "
                "%(secret_refs_json)s, 'active')"
            ),
            values,
        )
        return self._required(connection_id)

    def update(
        self,
        *,
        connection_id,
        display_name,
        connection_type_id,
        declaring_plugin_id,
        connection_type_digest,
        settings,
        secret_refs,
    ):
        self._transactions.require_writable(self._connection)
        values = _snapshot(
            connection_id,
            display_name,
            connection_type_id,
            declaring_plugin_id,
            connection_type_digest,
            settings,
            secret_refs,
        )
        if self._required(connection_id).status is ConnectionStatus.DELETED:
            raise ConnectionValidationError("deleted connections cannot be updated.")
        _require_changed(
            execute(
                self._connection,
                (
                    f"UPDATE connections SET display_name=%(display_name)s, "
                    f"connection_type_id=%(connection_type_id)s, "
                    f"declaring_plugin_id=%(declaring_plugin_id)s, "
                    f"connection_type_digest=%(connection_type_digest)s, "
                    f"settings_json=%(settings_json)s, secret_refs_json=%(secret_refs_json)s, "
                    f"updated_at="
                    f"{_UTC_NOW}"
                    f" WHERE connection_id=%(connection_id)s AND status!='deleted'"
                ),
                values,
            )
        )
        return self._required(connection_id)

    def mark_disabled(self, *, connection_id):
        self._transactions.require_writable(self._connection)
        connection_id = validate_connection_id(connection_id)
        if self._required(connection_id).status is ConnectionStatus.DELETED:
            raise ConnectionValidationError("deleted connections cannot be disabled.")
        _require_changed(
            execute(
                self._connection,
                (
                    f"UPDATE connections SET status='disabled', updated_at="
                    f"{_UTC_NOW}"
                    f", disabled_at="
                    f"{_UTC_NOW}"
                    f", deleted_at=NULL WHERE connection_id=%(connection_id)s AND "
                    f"status!='deleted'"
                ),
                {"connection_id": connection_id},
            )
        )
        return self._required(connection_id)

    def mark_deleted(self, *, connection_id):
        self._transactions.require_writable(self._connection)
        connection_id = validate_connection_id(connection_id)
        _require_changed(
            execute(
                self._connection,
                (
                    f"UPDATE connections SET status='deleted', updated_at="
                    f"{_UTC_NOW}"
                    f", deleted_at="
                    f"{_UTC_NOW}"
                    f" WHERE connection_id=%(connection_id)s"
                ),
                {"connection_id": connection_id},
            )
        )
        return self._required(connection_id)

    def get(self, connection_id):
        record = row(
            self._connection,
            "SELECT * FROM connections WHERE connection_id=%(connection_id)s",
            {"connection_id": connection_id},
        )
        return None if record is None else _record(record)

    def list_records(self):
        # This port returns the complete inventory. Sort the unbounded text
        # fields exactly, without truncating CLOBs or using linguistic defaults.
        return tuple(
            sorted(
                (_record(record) for record in rows(self._connection, "SELECT * FROM connections")),
                key=lambda record: (
                    record.connection_type_id,
                    record.display_name,
                    record.connection_id,
                ),
            )
        )

    def set_global_default(self, *, connection_type_id, connection_id):
        self._transactions.require_writable(self._connection)
        connection_type_id = validate_connection_type_id(connection_type_id)
        connection_id = validate_connection_id(connection_id)
        record = self._required(connection_id)
        if record.status is not ConnectionStatus.ACTIVE:
            raise ConnectionValidationError("default connection must be active.")
        if record.connection_type_id != connection_type_id:
            raise ConnectionValidationError("default connection type does not match.")
        # Check the original type even when a physical digest index collides.
        current = self.get_global_default(connection_type_id)
        parameters = {"type_key": _type_key(connection_type_id), "connection_id": connection_id}
        if current is None:
            execute(
                self._connection,
                (
                    "INSERT INTO connection_defaults (type_key, connection_type_id, "
                    "connection_id) VALUES (%(type_key)s, %(connection_type_id)s, "
                    "%(connection_id)s)"
                ),
                parameters | {"connection_type_id": connection_type_id},
            )
        else:
            _require_changed(
                execute(
                    self._connection,
                    (
                        f"UPDATE connection_defaults SET connection_id=%(connection_id)s, "
                        f"set_at="
                        f"{_UTC_NOW}"
                        f" WHERE type_key=%(type_key)s"
                    ),
                    parameters,
                )
            )
        return self.get_global_default(connection_type_id)

    def get_global_default(self, connection_type_id):
        connection_type_id = validate_connection_type_id(connection_type_id)
        record = row(
            self._connection,
            "SELECT connection_type_id, connection_id, set_at FROM connection_defaults WHERE type_key=%(type_key)s",
            {"type_key": _type_key(connection_type_id)},
        )
        if record is None:
            return None
        if record["connection_type_id"] != connection_type_id:
            raise ConnectionValidationError("connection default index is inconsistent.")
        return ConnectionDefaultRecord(**record)

    def _required(self, connection_id):
        record = self.get(connection_id)
        if record is None:
            raise ConnectionValidationError("connection was not persisted.")
        return record


def _type_key(connection_type_id):
    return hashlib.sha256(connection_type_id.encode("utf-8")).digest()


def _require_changed(count):
    if count != 1:
        raise ConnectionValidationError("connection revision is no longer current.")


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


_ORIGINAL_GET = SQLServerConnectionStore.get


def _active_record(record, fact):
    """Validate detached projection/lifecycle rows with the ordinary getter rules."""
    if record is None or record.status is not ConnectionStatus.ACTIVE or fact is None:
        raise ConnectionValidationError("active connection event is unavailable.")
    event = _event(fact)
    if event.event_type == CONNECTION_CREATED_EVENT_TYPE:
        payload = parse_connection_created_payload(event.payload)
    elif event.event_type == CONNECTION_UPDATED_EVENT_TYPE:
        payload = parse_connection_updated_payload(event.payload)
    else:
        raise ConnectionValidationError("active connection event is unavailable.")
    if event.sequence >= 2**63 or any(
        getattr(record, name) != payload[name] for name in _SNAPSHOT_FIELDS
    ):
        raise ConnectionValidationError("connection projection does not match its current event.")
    return record, event.sequence


_CONNECTION_READERS = graph_reader_implementations(SQLServerConnectionStore)
