"""Release only current-authorized, bounded canonical text to routing."""

from contextlib import closing

from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.history import (
    conversation_history_before,
)
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot


def routing_context(*, home, record, profile, binding):
    from branespace.app.services.agents.routing_profiles.authority import (
        require_routing_profile_authority,
    )

    with (
        closing(connect_readonly_database(database_path(home))) as connection,
        sqlite_read_snapshot(connection),
    ):
        require_routing_profile_authority(connection, record=profile, binding=binding)
        current = SQLiteRoutingAttemptStore(connection).get(record.attempt_id)
        if current != record or current.cancellation_requested:
            raise ValueError("Routing context custody changed.")
        candidates = conversation_history_before(
            connection,
            conversation_id=record.session_id,
            accepted_event_sequence=2**63 - 1,
            limit=8,
        )
        source, _ = _materialize_bounded_conversation_history(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            objects=LocalObjectStore(root=home / "objects"),
            conversation_id=record.session_id,
            candidates=candidates,
        )
        blocks = tuple(
            f"{message.role}: " + "\n".join(message.text_blocks) for message in source.messages
        )
        if source.truncated or len("\n\n".join(blocks).encode("utf-8")) > 65_536:
            raise ValueError("Selected routing context exceeds its bound.")
        previous = SQLiteRoutingAttemptStore(connection).previous_submission(record.session_id)
        alias = None
        if previous is not None:
            chosen = previous.selected_target
            if any(
                (item.alias, item.family, item.preset_id, item.preset_revision)
                == (chosen.alias, chosen.family, chosen.preset_id, chosen.preset_revision)
                for item in profile.document.candidates
            ):
                alias = chosen.alias
        return blocks, alias
