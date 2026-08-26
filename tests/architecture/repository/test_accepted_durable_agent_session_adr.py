from __future__ import annotations

import unittest

from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_status,
    markdown_section,
)


class AcceptedDurableAgentSessionAdrTests(unittest.TestCase):
    def test_archived_sessions_are_restore_only_and_never_context_selectors(self) -> None:
        path = ADR_DIRECTORY / "ADR-134-durable-agent-session-and-conversation-turn-boundary.md"
        adr = path.read_text(encoding="utf-8")
        normalized_adr = " ".join(adr.split())

        self.assertEqual(adr_status(adr), "Accepted")
        for required_rule in (
            "solely so the user can invoke Restore for that exact Core session identity",
            "The only action admitted from that inventory is Restore for that exact identity",
            (
                "not an Agentic view, transcript, active session, conversation selector, "
                "history selector, or alternate model-context selector"
            ),
            "opening the inventory must not bind or disclose the archived conversation",
            "Only a successful exact Restore returns the session to the non-archived listing",
            "The restore inventory is therefore not a historical-session selector",
        ):
            self.assertIn(required_rule, normalized_adr)

        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        spine = " ".join(markdown_section(register, "Current Decision Spine").split())
        self.assertIn("ADR-134", spine)
        self.assertIn(
            "only in an exact-identity Restore inventory",
            spine,
        )
        self.assertIn("alternate model-context source", spine)


if __name__ == "__main__":
    unittest.main()
