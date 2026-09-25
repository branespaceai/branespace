"""Read durable agent activity for local plugin lifecycle admission."""

from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_readonly_database


def has_pending_agent_activity(database: Path) -> bool:
    # A submitted turn owns activity before its Run exists and through response
    # construction/Memory settlement after the Run itself becomes terminal.
    # Direct Runs are covered by the host counter, not historical Run rows: an
    # interrupted Run may remain nonterminal as failure evidence after restart.
    with closing(connect_readonly_database(database)) as connection:
        return (
            connection.execute(
                """SELECT 1 FROM conversation_agent_turns
               WHERE state IN ('queued', 'running', 'cancellation_requested')
               LIMIT 1""",
            ).fetchone()
            is not None
        )
