from __future__ import annotations

import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import copy

from branespace.app.services.agents.sessions import (
    AgentSessionActivityError,
    AgentSessionActivityHub,
)


class AgentSessionActivityHubTests(unittest.TestCase):
    def test_complete_answer_snapshot_is_core_only_one_use_and_thread_affine(self):
        hub = AgentSessionActivityHub()
        sink = hub.sink_for(session_id="s", turn_id="t", default_source_class="core")
        with self.assertRaisesRegex(AgentSessionActivityError, "Core-owned"):
            sink("output_text_snapshot", {"text_blocks": ["spoofed"]})
        publisher = hub.answer_snapshot_publisher_for(session_id="s", turn_id="t")
        with self.assertRaises(TypeError):
            copy(publisher)
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaisesRegex(AgentSessionActivityError, "unavailable"),
        ):
            pool.submit(publisher.publish, ("wrong thread",)).result()
        with self.assertRaisesRegex(AgentSessionActivityError, "unavailable"):
            publisher.require_turn(session_id="other", turn_id="t")
        publisher.publish(("Complete", "", "\nanswer"))
        with self.assertRaisesRegex(AgentSessionActivityError, "unavailable"):
            publisher.publish(("replayed",))
        items = hub.snapshot(session_id="s", after_by_turn={})
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].kind, "output_text_snapshot")
        self.assertEqual(items[0].source_class, "core")
        self.assertEqual(tuple(items[0].payload["text_blocks"]), ("Complete", "", "\nanswer"))

    def test_snapshot_payload_and_size_remain_bounded_without_truncation(self):
        for blocks in ([], [""], [1], ["x" * 16_384]):
            with self.subTest(blocks_type=type(blocks[0]) if blocks else None):
                hub = AgentSessionActivityHub()
                publisher = hub.answer_snapshot_publisher_for(session_id="s", turn_id="t")
                with self.assertRaises(AgentSessionActivityError):
                    publisher.publish(blocks)
                self.assertEqual(hub.snapshot(session_id="s", after_by_turn={}), ())
                with self.assertRaises(AgentSessionActivityError):
                    publisher.publish(["no retry"])

    def test_assigns_turn_local_sequences_timestamps_and_host_owned_sources(self) -> None:
        hub = AgentSessionActivityHub()
        sink = hub.sink_for(
            session_id="session-one",
            turn_id="turn-one",
            default_source_class="agent",
        )

        sink("status", {"message": "Planning the next bounded step."})
        sink("reasoning_summary", {"summary": "Prepared a public progress summary."})
        sink("tool_started", {"tool_name": "Search", "summary": "Searching approved context."})
        sink("output_text_delta", {"text": "Hello"})

        items = hub.snapshot(session_id="session-one", after_by_turn={})

        self.assertEqual([item.sequence for item in items], [1, 2, 3, 4])
        self.assertEqual(
            [item.source_class for item in items],
            ["agent", "agent", "tool", "model"],
        )
        self.assertTrue(
            all(
                re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", item.timestamp)
                for item in items
            )
        )
        self.assertEqual(
            hub.snapshot(session_id="session-one", after_by_turn={"turn-one": 3}),
            (items[3],),
        )

    def test_rejects_open_payloads_spoofed_sources_and_cross_session_turns(self) -> None:
        hub = AgentSessionActivityHub()
        hub.publish(
            session_id="session-one",
            turn_id="turn-one",
            kind="status",
            source_class="core",
            payload={"message": "Core claimed the turn."},
        )

        with self.assertRaisesRegex(AgentSessionActivityError, "payload fields"):
            hub.publish(
                session_id="session-one",
                turn_id="turn-one",
                kind="output_text_delta",
                source_class="model",
                payload={"text": "safe", "raw_provider_response": "forbidden"},
            )
        with self.assertRaisesRegex(AgentSessionActivityError, "source class does not match"):
            hub.publish(
                session_id="session-one",
                turn_id="turn-one",
                kind="tool_completed",
                source_class="agent",
                payload={"tool_name": "Search", "summary": "Search completed."},
            )
        with self.assertRaisesRegex(AgentSessionActivityError, "another session"):
            hub.publish(
                session_id="session-two",
                turn_id="turn-one",
                kind="status",
                source_class="core",
                payload={"message": "This session does not own the turn."},
            )

    def test_preserves_whitespace_only_model_text_deltas(self) -> None:
        hub = AgentSessionActivityHub()

        item = hub.publish(
            session_id="session-one",
            turn_id="turn-one",
            kind="output_text_delta",
            source_class="model",
            payload={"text": " \n"},
        )

        self.assertEqual(item.payload, {"text": " \n"})
        with self.assertRaisesRegex(AgentSessionActivityError, "payload text"):
            hub.publish(
                session_id="session-one",
                turn_id="turn-one",
                kind="output_text_delta",
                source_class="model",
                payload={"text": ""},
            )


if __name__ == "__main__":
    unittest.main()
