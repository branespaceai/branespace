from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def durable_snapshot(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
        relation_rows = connection.execute(
            "SELECT id, relation_type, source_event_id FROM relations ORDER BY id"
        ).fetchall()
        job_rows = connection.execute("SELECT id, state FROM jobs ORDER BY id").fetchall()
        run_rows = connection.execute("SELECT id, state FROM runs ORDER BY id").fetchall()
        move_rows = connection.execute(
            "SELECT id, state, sequence FROM moves ORDER BY id"
        ).fetchall()
    return (
        events,
        tuple(tuple(row) for row in relation_rows),
        tuple(tuple(row) for row in job_rows),
        tuple(tuple(row) for row in run_rows),
        tuple(tuple(row) for row in move_rows),
    )
