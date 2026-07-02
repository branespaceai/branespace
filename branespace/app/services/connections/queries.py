from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.connections.store import (
    ConnectionReadError,
    read_connection_records,
)
from branespace.data_layer.sqlite.database.manager import database_path

from .dtos import (
    ConnectionInspectResult,
    ConnectionListResult,
    connection_record_result,
)


class ConnectionQueryError(RuntimeError):
    """Raised when connection records cannot be inspected."""


def list_connections(*, home: Path | None) -> ConnectionListResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ConnectionListResult(app_home=app_home, connections=())
    try:
        records = read_connection_records(db_path)
    except ConnectionReadError as exc:
        raise ConnectionQueryError(str(exc)) from exc
    return ConnectionListResult(
        app_home=app_home,
        connections=tuple(connection_record_result(record) for record in records),
    )


def get_connection(*, home: Path | None, connection_id: str) -> ConnectionInspectResult:
    result = list_connections(home=home)
    for record in result.connections:
        if record.connection_id == connection_id:
            return ConnectionInspectResult(app_home=result.app_home, connection=record)
    raise ConnectionQueryError(f"connection not found: {connection_id}.")
