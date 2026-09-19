from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.conversations import (
    append_capability_result_message,
    create_text_message,
    inspect_capability_invocation_message_links,
    inspect_message_capability_result_provenance,
)
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.conversations.events import append_capability_trace_event
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.home import initialized_home


class ConversationCapabilityResultProvenanceTests(unittest.TestCase):
    def test_inspect_message_capability_result_provenance_reports_trace_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            trace = append_capability_trace_event(app_home)
            result_message = append_capability_result_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace.id,
                text_blocks=("private search result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_message_capability_result_provenance(
                home=app_home,
                message_id=result_message.message_id,
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertEqual(result.message_id, result_message.message_id)
        self.assertEqual(result.brane_type, "core.message")
        self.assertEqual(result.relation_count, 1)
        relation = result.relations[0]
        self.assertEqual(
            relation.relation_type,
            CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
        )
        self.assertEqual(
            relation.relation_id,
            result_message.capability_result_provenance_relation_id,
        )
        self.assertEqual(relation.message_id, result_message.message_id)
        self.assertEqual(relation.trace_event_id, trace.id)
        self.assertIsNone(relation.relation_error)
        self.assertTrue(relation.trace_event.found)
        self.assertEqual(
            relation.trace_event.event_type,
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        )
        self.assertEqual(relation.trace_event.invocation_id, "capability-invocation-1")
        self.assertEqual(relation.trace_event.invocation_state, "succeeded")
        self.assertEqual(relation.trace_event.capability_name, "fixture.search")
        self.assertEqual(
            relation.trace_event.selected_provider_plugin_id,
            "ai.branespace.fixture.search",
        )
        self.assertNotIn("private search result", repr(result))

    def test_inspect_message_without_capability_result_provenance_reports_empty(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            message = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="ordinary private text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_message_capability_result_provenance(
                home=app_home,
                message_id=message.message_id,
            )

        self.assertTrue(result.found)
        self.assertEqual(result.relation_count, 0)
        self.assertEqual(result.relations, ())
        self.assertNotIn("ordinary private text", repr(result))

    def test_inspect_capability_invocation_message_links_reports_linked_messages(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                text="seed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            trace = append_capability_trace_event(app_home)
            result_message = append_capability_result_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace.id,
                text_blocks=("private linked result",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_capability_invocation_message_links(
                home=app_home,
                trace_event_id=trace.id,
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.trace_event_id, trace.id)
        self.assertTrue(result.trace_event.found)
        self.assertEqual(result.trace_event.invocation_state, "succeeded")
        self.assertEqual(result.relation_count, 1)
        self.assertEqual(result.relations[0].message_id, result_message.message_id)
        self.assertEqual(result.relations[0].trace_event_id, trace.id)
        self.assertNotIn("private linked result", repr(result))


if __name__ == "__main__":
    unittest.main()
