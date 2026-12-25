import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PermissionGrantRecord,
    RiskClass,
)
from branespace.kernel.services.permissions.grants import PermissionGrantService

CHAT_WRITE = dict(
    caller_plugin_id="core.chat", capability_name="filesystem.write", risk_class=RiskClass.HIGH
)


def command_args(home: Path, **overrides):
    # The command boundary receives a string, the store fixtures use RiskClass.
    return (
        dict(CHAT_WRITE, home=home, risk_class="high", command_origin=LOCAL_CLI_COMMAND_ORIGIN)
        | overrides
    )


@contextmanager
def grant_session(home: Path):
    with closing(connect_database(database_path(home))) as connection:
        store = SQLitePermissionGrantStore(connection)
        events = SQLiteEventStore(connection)
        service = PermissionGrantService(
            grants=store, events=events, transactions=SQLiteUnitOfWork(connection)
        )
        yield service, store, events


def grant_permission(
    home: Path, caller_plugin_id: str, capability_name: str, risk_class: RiskClass
) -> PermissionGrantRecord:
    with grant_session(home) as (service, _, _):
        return service.grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def revoke_chat_write(home: Path) -> None:
    with grant_session(home) as (service, _, _):
        service.revoke(**CHAT_WRITE, actor_id="system")


def seed_filter_grants(home: Path) -> PermissionGrantRecord:
    first = grant_permission(home, "core.chat", "filesystem.read", RiskClass.LOW)
    grant_permission(home, **CHAT_WRITE)
    grant_permission(home, "core.agent", "filesystem.read", RiskClass.LOW)
    return first


MALFORMED_AUDIT_PAYLOAD = '{"token":"never-print-this"}'


def insert_malformed_audit_row(
    connection: sqlite3.Connection, *, event_id: str, actor_id: str
) -> sqlite3.Row:
    connection.execute(
        "INSERT INTO events (id, event_type, actor_id, source, payload_json) VALUES (?, ?, ?, ?, ?)",
        (
            event_id,
            PERMISSION_GRANTED_EVENT_TYPE,
            actor_id,
            PERMISSION_EVENT_SOURCE,
            MALFORMED_AUDIT_PAYLOAD,
        ),
    )
    row = connection.execute(
        "SELECT sequence, id, created_at FROM events WHERE id = ?", (event_id,)
    ).fetchone()
    if row is None:
        raise AssertionError("malformed permission audit row was not inserted")
    return row


def append_audit_marker(connection: sqlite3.Connection) -> None:
    # Admission validates the latest event before the reader can inspect earlier rows.
    SQLiteEventStore(connection).append(
        event_type="test.permission_audit.marker",
        actor_id="system",
        source="test.permission_audit",
        payload={},
    )
