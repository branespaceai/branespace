"""Scheduling has one durable owner and a replaceable effect-free provider."""

from __future__ import annotations

import unittest
from pathlib import Path


class AcceptedSchedulingAdrTests(unittest.TestCase):
    def test_host_has_no_concrete_scheduler_dependency_or_generic_invoker(self) -> None:
        root = Path(__file__).resolve().parents[3]
        for base in (
            "branespace/app/services/agents/scheduling",
            "branespace/app/server/features/agents/scheduling",
        ):
            for path in (root / base).glob("*.py"):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("ai.branespace.scheduler.local", text)
                self.assertNotIn("import scheduler_runtime", text)
        for relative in ("invocation_preflights/queries.py", "invocation_traces/commands.py"):
            self.assertIn(
                '"schedule.next"',
                (root / "branespace/app/services/governance/capabilities" / relative).read_text(
                    encoding="utf-8"
                ),
            )


if __name__ == "__main__":
    unittest.main()
