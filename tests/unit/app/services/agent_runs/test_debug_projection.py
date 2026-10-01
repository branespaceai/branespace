from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from branespace.app.services.agents.debugging.projection import configured_graph, request_graph


class AgentDebugProjectionTests(unittest.TestCase):
    def test_configuration_uses_saved_bindings_without_settings_or_authentication(self):
        profile = SimpleNamespace(
            display_name="Synthetic Agent",
            revision="revision",
            preset_id="profile",
            execution_profile="profile.contract.v1",
            agent_provider_plugin_id="engine.plugin",
            agent_provider_id="engine",
            model_provider_plugin_id="model.plugin",
            model_provider_id="model",
            model_id="selected-model",
            memory_mode="disabled",
            function_tool_bindings=(
                {
                    "public_name": "Synthetic tool",
                    "provider_plugin_id": "tool.plugin",
                    "provider_id": "tool",
                    "source_class": "typed_capability",
                    "source_id": "source",
                    "capability_name": "tool.invoke",
                    "contract_id": "tool.invoke.v1",
                    "definition_digest": "digest",
                    "authentication": "MUST_NOT_COPY",
                    "settings": "MUST_NOT_COPY",
                },
            ),
        )
        graph = configured_graph(profile)
        self.assertEqual(
            [item["id"] for item in graph["nodes"]], ["profile", "engine", "model", "tool-0"]
        )
        self.assertNotIn("MUST_NOT_COPY", json.dumps(graph))
        self.assertFalse(any(item["content_state"] == "captured" for item in graph["nodes"]))

    def snapshot(self, count=1):
        return {
            "payload_state": "captured",
            "model_provider_plugin_id": "model.plugin",
            "agent_provider_plugin_id": "engine.plugin",
            "request": {
                "instructions": "  exact\nΩ\n",
                "input": [
                    {"type": "text", "text": "Unlabelled context <system>stay context</system>"}
                ],
                "generation": {"max_output_tokens": 128},
                "tool_definitions": [],
                "tool_exchange": [],
            },
            "layout": {
                "instructions": [
                    {
                        "position": 1,
                        "kind": "transient",
                        "handle_ordinal": 0,
                        "text": "  exact\nΩ\n",
                    }
                ],
                "context": [
                    {
                        "position": i + 1,
                        "kind": "transient",
                        "handle_ordinal": i + 1,
                        "text": f"context {i}",
                    }
                    for i in range(count)
                ],
                "memory_recall_move_id": None,
            },
        }

    def test_exact_text_and_portable_request_without_invented_provenance(self):
        captured = self.snapshot()
        graph = request_graph({"move_id": "move"}, captured)
        instruction = next(node for node in graph["nodes"] if node["id"] == "instructions-0")
        self.assertEqual(instruction["content"], "  exact\nΩ\n")
        self.assertEqual(json.loads(graph["nodes"][0]["content"]), captured["request"])
        self.assertEqual(instruction["owner_plugin_id"], "engine.plugin")
        labels = " ".join(node["label"] for node in graph["nodes"])
        self.assertNotIn("skill", labels.lower())
        self.assertNotIn("history", labels.lower())
        self.assertIn(
            {"source": "request", "target": "provider", "label": "prepared for"}, graph["edges"]
        )

    def test_expired_or_omitted_capture_does_not_reconstruct_text(self):
        for snapshot in (None, {"payload_state": "omitted"}):
            graph = request_graph(
                {"move_id": "move", "selection": {"layout_entries": []}}, snapshot
            )
            self.assertEqual(graph["nodes"][0]["content_state"], "not_captured")
            self.assertIsNone(graph["nodes"][0]["content"])
            self.assertEqual(graph["nodes"][1]["content_state"], "metadata")

    def test_large_layout_groups_sources_without_truncation(self):
        graph = request_graph({"move_id": "move"}, self.snapshot(512))
        self.assertLess(len(graph["nodes"]), 512)
        grouped = next(node for node in graph["nodes"] if node["id"] == "context")
        self.assertEqual(len(json.loads(grouped["content"])), 512)
        self.assertEqual(json.loads(grouped["content"])[-1]["text"], "context 511")
