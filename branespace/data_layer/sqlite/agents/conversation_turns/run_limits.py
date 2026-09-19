"""Read captured limits from their canonical acceptance, with no new projection."""

from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    run_limits_from_accepted_event,
)


def read_sequential_conversation_run_limits(connection, *, claimed):
    return run_limits_from_accepted_event(
        SQLiteEventStore(connection).get_event(claimed.accepted_event_id), claimed=claimed
    )
