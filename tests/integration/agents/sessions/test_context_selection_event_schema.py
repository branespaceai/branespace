from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path

from branespace.app.services.agents.sessions.context.selection import read_context_selection
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
)
from tests.support.agents.runs.session_service import (
    _completed_turn_and_claimed_successor,
    configured_service,
)


class ContextSelectionEventSchemaIntegrationTests(unittest.TestCase):
    def test_materialization_persists_only_the_closed_metadata_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
            completed, claimed, generation_id = _completed_turn_and_claimed_successor(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="closed-context-event",
            )

            source = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation_id,
                authority_revalidator=lambda _connection, _scope: None,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                store = SQLiteEventStore(connection)
                events = store.list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                )
                reconstructed = tuple(read_context_selection(store, event) for event in events)

        self.assertEqual(len(source.messages), 2)
        self.assertEqual(len(events), 2)
        self.assertEqual(
            tuple(event.payload["turn_id"] for event in events),
            (completed.turn_id, claimed.turn_id),
        )
        self.assertEqual(events[0].payload["record"]["count"], 0)
        payload = events[1].payload
        self.assertEqual(
            set(payload),
            {
                "schema_id",
                "schema_version",
                "turn_id",
                "conversation_id",
                "execution_profile",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "candidate_watermark",
                "selection_contract_digest",
                "truncated",
                "parent_operation_id",
                "record",
            },
        )
        self.assertEqual(
            set(reconstructed[1]["selected_turns"][0]),
            {
                "position",
                "state",
                "turn_id",
                "accepted_event_sequence",
                "submitted_message_id",
                "submitted_content_object_id",
                "output_message_id",
                "output_content_object_id",
                "turn_object_bytes",
                "turn_text_characters",
            },
        )
        durable_representation = repr(tuple(event.payload for event in events))
        self.assertNotIn("Completed question", durable_representation)
        self.assertNotIn("Completed answer", durable_representation)
        self.assertNotIn("prompt", durable_representation)
        self.assertNotIn("api_key", durable_representation)


if __name__ == "__main__":
    unittest.main()
