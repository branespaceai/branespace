import unittest

from pydantic import ValidationError

from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionActivityResponse,
)


class ContextProgressTests(unittest.TestCase):
    def projection(self, payload, **changes):
        return AgentSessionActivityResponse(
            **{
                "session_id": "session",
                "turn_id": "turn",
                "sequence": 1,
                "timestamp": "2026-10-25T10:00:00Z",
                "kind": "context_compaction",
                "source_class": "core",
                "payload": payload,
                **changes,
            }
        )

    def test_http_accepts_content_free_progress_with_exact_counts(self):
        value = {
            "operation_id": "operation",
            "phase": "compacting",
            "input_tokens": 32000,
            "count_kind": "estimated",
        }
        self.assertEqual(self.projection(value).payload, value)

    def test_http_rejects_content_provider_spoofing_and_invalid_states(self):
        valid = {"operation_id": "operation", "phase": "measuring"}
        for changed in (
            {"summary": "private"},
            {"reason": "private exception"},
            {"input_tokens": True},
            {"phase": "success"},
        ):
            with self.subTest(changed=changed), self.assertRaises((TypeError, ValidationError)):
                self.projection(valid | changed)
        with self.assertRaises(ValidationError):
            self.projection(valid, source_class="model")
