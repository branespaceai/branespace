"""Keyed rows from the registered idempotency owner, for compound native commands."""

from dataclasses import dataclass
from importlib import import_module

from branespace.data_layer.common.transactions.canonical_commands import (
    command_implementations_current,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    validate_idempotency_key,
)

_NATIVE = {
    "sqlite": ("sqlite.governance.command_idempotency.store", "SQLiteCommandIdempotencyRegistry"),
    "postgresql": (
        "postgresql.governance.commands.receipts",
        "PostgreSQLCommandIdempotencyRegistry",
    ),
    "mysql": ("mysql.governance.authority.commands", "MySQLCommandIdempotencyRegistry"),
    "oracle": ("oracle.governance.authority.commands", "OracleCommandIdempotencyRegistry"),
    "sqlserver": ("sqlserver.governance.authority.commands", "SQLServerCommandIdempotencyRegistry"),
}
_SCOPE = (
    "command_name",
    "command_origin",
    "authority_scope",
    "profile_namespace",
    "caller_plugin_id",
    "capability_name",
    "requested_provider_id",
)
_FIELDS = (
    *_SCOPE,
    "idempotency_key",
    "request_digest",
    "state",
    "selected_provider_id",
    "invocation_id",
    "trace_event_id",
    "trace_event_sequence",
    "failure_category",
    "failure_reason",
    "created_at",
    "updated_at",
    "expires_at",
)


def native_registry(session, store, dialect):
    path, name = _NATIVE[dialect]
    module = import_module(f"branespace.data_layer.{path}")
    if (
        type(store) is getattr(module, name)
        and session.idempotency is store
        and store._transactions is session.transactions
        and store._connection is session._connection
        and command_implementations_current(module._RECEIPT_IMPLEMENTATIONS, participants=(store,))
    ):
        return module
    return None


@dataclass(frozen=True, slots=True)
class ReceiptRows:
    native: object
    registry: object
    scope: CommandIdempotencyScope
    key: str

    @classmethod
    def select(cls, session, store, native, scope, key):
        registry = native_registry(session, store, native.dialect)
        if registry is None or type(scope) is not CommandIdempotencyScope:
            return None
        return cls(native, registry, scope, validate_idempotency_key(key))

    def criteria(self):
        if self.native.dialect in ("sqlite", "postgresql"):
            keys = dict(
                zip(_SCOPE, self.registry._scope_key(self.scope), strict=True),
                idempotency_key=self.key,
            )
        else:
            keys = {"storage_key": self.registry._storage_key(self.scope, self.key)}
        return keys

    def part(self):
        native, keys = self.native, self.criteria()
        params = {"receipt_" + name: value for name, value in keys.items()}
        match = " AND ".join(f"cr.{name}={native.bind('receipt_' + name)}" for name in keys)
        # Always return a sentinel, including when the exact receipt is absent.
        role = "SELECT 'idempotency_receipt' AS record_role,'receipt' AS record_key,1 AS record_position"
        if native.dialect == "oracle":
            role += " FROM dual"
        table = native.table("command_idempotency")
        joins = (f"LEFT JOIN {table} cr ON k.record_role='idempotency_receipt' AND {match}",)
        columns = tuple(f"cr.{name} AS receipt_{name}" for name in _FIELDS)
        return (), (role,), columns, joins, params

    def decode(self, rows):
        if len(rows) != 1 or rows[0]["record_key"] != "receipt":
            raise CommandIdempotencyValidationError("command receipt identity is inconsistent.")
        row = {name: rows[0]["receipt_" + name] for name in _FIELDS}
        if row["command_name"] is None:
            return None
        if self.native.dialect in ("sqlite", "postgresql"):
            result = self.registry._record_from_row(row)
        else:
            scope = CommandIdempotencyScope(**{name: row.pop(name) for name in _SCOPE})
            result = CommandIdempotencyRecord(scope=scope, **row)
        if result.scope != self.scope or result.idempotency_key != self.key:
            raise CommandIdempotencyValidationError("command receipt identity is inconsistent.")
        return result


@dataclass(slots=True)
class QueuedReceipt:
    rows: ReceiptRows
    before: CommandIdempotencyRecord
    confirmed: CommandIdempotencyRecord | None = None

    @classmethod
    def prepare(cls, session, dialect, request):
        from branespace.data_layer.common.agent_custody.turns.graph import _Native
        from branespace.kernel.domain.governance.command_idempotency import (
            CommandIdempotencyRecordState,
        )

        store, record, scope, key, provider, now = request
        rows = ReceiptRows.select(session, store, _Native(dialect), scope, key)
        if (
            rows is None
            or type(record) is not CommandIdempotencyRecord
            or record.scope != scope
            or record.idempotency_key != key
            or record.state is not CommandIdempotencyRecordState.IN_PROGRESS
            or record.selected_provider_id != provider
            or record.updated_at != now
            or record.created_at != now
            or any(
                getattr(record, name) is not None
                for name in (
                    "invocation_id",
                    "trace_event_id",
                    "trace_event_sequence",
                    "failure_category",
                    "failure_reason",
                )
            )
        ):
            return None
        return cls(rows, record)

    def expected_values(self):
        values = {name: getattr(self.before.scope, name) for name in _SCOPE}
        values.update({name: getattr(self.before, name) for name in _FIELDS if name not in _SCOPE})
        values["state"] = self.before.state.value
        dialect = self.rows.native.dialect
        if dialect in ("sqlite", "postgresql"):
            for name, value in values.items():
                if value is None and name != "trace_event_sequence":
                    values[name] = ""
        else:
            values.update(self.rows.criteria())
        return values

    def sql(self, turn_id, event_id):
        native = self.rows.native
        bind, table = native.bind, native.table("command_idempotency")
        events = "written_events" if native.dialect == "postgresql" else native.table("events")
        params = dict(receipt_turn=turn_id, receipt_event=event_id)
        clobs = []
        tests = []
        for name, value in self.expected_values().items():
            if value is None:
                tests.append(f"{name} IS NULL")
                continue
            key = "receipt_old_" + name
            params[key] = value
            if native.dialect == "oracle" and name in self.rows.registry._RECEIPT_CLOBS:
                tests.append(f"DBMS_LOB.COMPARE({name},{bind(key)})=0")
                clobs.append(key)
            elif native.dialect == "sqlserver" and type(value) is str:
                tests.append(
                    f"CONVERT(varbinary(max),CONVERT(nvarchar(max),{name}))="
                    f"CONVERT(varbinary(max),CONVERT(nvarchar(max),{bind(key)}))"
                )
            else:
                tests.append(f"{name}={bind(key)}")
        eid = bind("receipt_event")
        sql = (
            f"UPDATE {table} SET state='completed',invocation_id={bind('receipt_turn')},trace_event_id={eid},"
            f"trace_event_sequence=(SELECT sequence FROM {events} WHERE id={eid}) WHERE "
            + " AND ".join(tests)
        )
        return sql, params, clobs

    def confirm(self, turn, event):
        from dataclasses import replace

        from branespace.kernel.domain.governance.command_idempotency import (
            CommandIdempotencyRecordState,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        expected = replace(
            self.before,
            state=CommandIdempotencyRecordState.COMPLETED,
            invocation_id=turn.turn_id,
            trace_event_id=event.id,
            trace_event_sequence=event.sequence,
        )
        if self.confirmed != expected:
            raise TransactionScopeError("Queued turn receipt differs from its accepted event.")
        return self.confirmed
