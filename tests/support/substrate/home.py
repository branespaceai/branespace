from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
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


def sqlite_storage_provider(app_home: Path, *, expected_history=None):
    """Compose the explicitly SQLite test profile without opening or initializing it."""
    from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
        SQLiteConversationStorageProvider,
    )

    return SQLiteConversationStorageProvider(
        database_path(app_home),
        expected_identity=None if expected_history is None else expected_history.identity,
        expected_history=expected_history,
    )


def sqlite_session(connection, transactions=None):
    """Explicit native test composition, preserving the caller's writer identity."""
    from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
        SQLiteConversationSession,
    )

    return SQLiteConversationSession(connection, transactions=transactions)


def sqlite_session_arguments(connection, transactions=None):
    session = sqlite_session(connection, transactions)
    with session.read_snapshot():
        history = session.history.current()
    return {"storage": session, "expected_history": history}
