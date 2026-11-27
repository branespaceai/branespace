"""Connection projections retain references only; credential custody stays local."""

from branespace.data_layer.common.transactions.observations import (
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.data_layer.postgresql.governance.composition.reads import (
    UTC_NOW,
    authority_snapshot,
    decode,
    encode,
)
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
from branespace.kernel.domain.substrate.events import Event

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
_LATEST_EVENT = """SELECT * FROM events
                WHERE source = %s AND event_type IN (%s, %s, %s, %s)
                    AND (payload_json::jsonb->>'connection_id') COLLATE "C" = %s
                ORDER BY sequence DESC LIMIT 1"""


class PostgreSQLConnectionStore:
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
        with authority_snapshot(self._connection, self._transactions):
            native = (
                type(self) is PostgreSQLConnectionStore
                and getattr(self.get, "__func__", None) is _ORIGINAL_GET
            )
            record = None if native else self.get(connection_id)
            statement = _LATEST_EVENT
            parameters = (
                CONNECTION_EVENT_SOURCE,
                CONNECTION_CREATED_EVENT_TYPE,
                CONNECTION_UPDATED_EVENT_TYPE,
                CONNECTION_DISABLED_EVENT_TYPE,
                CONNECTION_DELETED_EVENT_TYPE,
                connection_id,
            )
            if native:
                # Acquire the projection and canonical lifecycle fact in one snapshot row.
                statement = (
                    "SELECT c.*, "
                    + ", ".join(f"e.{name} AS fact_{name}" for name in _EVENT_FIELDS)
                    + " FROM connections c LEFT JOIN ("
                    + statement
                    + ") e ON 1=1"
                    + " WHERE c.connection_id = %s"
                )
                parameters = (*parameters, connection_id)
            row = self._connection.execute(statement, parameters).fetchone()
            if native:
                record = (
                    None
                    if row is None
                    else _record(
                        {
                            key: value
                            for key, value in dict(row).items()
                            if not key.startswith("fact_")
                        }
                    )
                )
                row = (
                    None
                    if row is None or row["fact_sequence"] is None
                    else {name: row["fact_" + name] for name in _EVENT_FIELDS}
                )
            return _active_record(record, row)

    def create(self, **snapshot):
        self._transactions.require_writable(self._connection)
        record = _validate_snapshot(snapshot)
        self._connection.execute(
            f"""INSERT INTO connections
                (connection_id, display_name, connection_type_id, declaring_plugin_id,
                 connection_type_digest, settings_json, secret_refs_json, status,
                 created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', {UTC_NOW}, {UTC_NOW})""",
            _snapshot_values(record),
        )
        return self._required(record.connection_id)

    def update(self, **snapshot):
        self._transactions.require_writable(self._connection)
        record = _validate_snapshot(snapshot)
        if self._required(record.connection_id).status is ConnectionStatus.DELETED:
            raise ConnectionValidationError("deleted connections cannot be updated.")
        values = _snapshot_values(record)
        result = self._connection.execute(
            f"""UPDATE connections SET display_name = %s, connection_type_id = %s,
                declaring_plugin_id = %s, connection_type_digest = %s,
                settings_json = %s, secret_refs_json = %s, updated_at = {UTC_NOW}
                WHERE connection_id = %s AND status != 'deleted'""",
            (*values[1:], values[0]),
        )
        _require_changed(result)
        return self._required(record.connection_id)

    def mark_disabled(self, *, connection_id):
        self._transactions.require_writable(self._connection)
        connection_id = validate_connection_id(connection_id)
        if self._required(connection_id).status is ConnectionStatus.DELETED:
            raise ConnectionValidationError("deleted connections cannot be disabled.")
        result = self._connection.execute(
            f"""UPDATE connections SET status = 'disabled', updated_at = {UTC_NOW},
                disabled_at = {UTC_NOW}, deleted_at = NULL
                WHERE connection_id = %s AND status != 'deleted'""",
            (connection_id,),
        )
        _require_changed(result)
        return self._required(connection_id)

    def mark_deleted(self, *, connection_id):
        self._transactions.require_writable(self._connection)
        connection_id = validate_connection_id(connection_id)
        result = self._connection.execute(
            f"""UPDATE connections SET status = 'deleted', updated_at = {UTC_NOW},
                deleted_at = {UTC_NOW} WHERE connection_id = %s""",
            (connection_id,),
        )
        _require_changed(result)
        return self._required(connection_id)

    def get(self, connection_id):
        row = self._connection.execute(
            "SELECT * FROM connections WHERE connection_id = %s", (connection_id,)
        ).fetchone()
        return None if row is None else _record(row)

    def list_records(self):
        rows = self._connection.execute(
            'SELECT * FROM connections ORDER BY connection_type_id COLLATE "C", '
            'display_name COLLATE "C", connection_id COLLATE "C"'
        ).fetchall()
        return tuple(_record(row) for row in rows)

    def set_global_default(self, *, connection_type_id, connection_id):
        self._transactions.require_writable(self._connection)
        connection_type_id = validate_connection_type_id(connection_type_id)
        connection_id = validate_connection_id(connection_id)
        record = self._required(connection_id)
        if record.status is not ConnectionStatus.ACTIVE:
            raise ConnectionValidationError("default connection must be active.")
        if record.connection_type_id != connection_type_id:
            raise ConnectionValidationError("default connection type does not match.")
        self._connection.execute(
            f"""INSERT INTO connection_defaults (connection_type_id, connection_id, set_at)
                VALUES (%s, %s, {UTC_NOW}) ON CONFLICT (connection_type_id) DO UPDATE SET
                connection_id = excluded.connection_id, set_at = excluded.set_at""",
            (connection_type_id, connection_id),
        )
        return self.get_global_default(connection_type_id)

    def get_global_default(self, connection_type_id):
        connection_type_id = validate_connection_type_id(connection_type_id)
        row = self._connection.execute(
            "SELECT * FROM connection_defaults WHERE connection_type_id = %s",
            (connection_type_id,),
        ).fetchone()
        return None if row is None else ConnectionDefaultRecord(**row)

    def _required(self, connection_id):
        record = self.get(connection_id)
        if record is None:
            raise ConnectionValidationError("connection was not persisted.")
        return record


def _require_changed(result):
    if result.rowcount != 1:
        raise ConnectionValidationError("connection revision is no longer current.")


def _validate_snapshot(snapshot):
    return ConnectionRecord(
        **snapshot,
        status=ConnectionStatus.ACTIVE,
        created_at="1970-01-01T00:00:00.000Z",
        updated_at="1970-01-01T00:00:00.000Z",
    )


def _snapshot_values(record):
    return (
        record.connection_id,
        record.display_name,
        record.connection_type_id,
        record.declaring_plugin_id,
        record.connection_type_digest,
        encode(record.settings),
        encode(record.secret_refs),
    )


def _record(row):
    try:
        values = dict(row)
        values["settings"] = decode(values.pop("settings_json"))
        values["secret_refs"] = decode(values.pop("secret_refs_json"))
        return ConnectionRecord(**values)
    except ValueError, TypeError, KeyError:
        raise ConnectionValidationError("persisted connection row is malformed.") from None


_ORIGINAL_GET = PostgreSQLConnectionStore.get


def _active_record(record, row):
    """Validate detached projection/lifecycle rows with the ordinary getter rules."""
    if record is None or record.status is not ConnectionStatus.ACTIVE or row is None:
        raise ConnectionValidationError("active connection event is unavailable.")
    event = Event(
        sequence=row["sequence"],
        id=row["id"],
        event_type=row["event_type"],
        actor_id=row["actor_id"],
        source=row["source"],
        payload=decode(row["payload_json"]),
        created_at=row["created_at"],
    )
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


_CONNECTION_READERS = graph_reader_implementations(PostgreSQLConnectionStore)
