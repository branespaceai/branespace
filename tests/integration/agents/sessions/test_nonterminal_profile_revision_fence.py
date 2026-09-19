from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    has_nonterminal_agent_turn_for_sequential_preset_revision,
)


class NonterminalProfileRevisionFenceTests(unittest.TestCase):
    def test_only_the_exact_nonterminal_revision_blocks_profile_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "turns.sqlite3"
            connection = sqlite3.connect(path)
            self.addCleanup(connection.close)
            connection.execute(
                """
                CREATE TABLE conversation_agent_turns (
                    preset_id TEXT NOT NULL,
                    preset_revision TEXT NOT NULL,
                    state TEXT NOT NULL
                )
                """
            )
            target_id = f"preset_{'a' * 32}"
            queued_revision = f"rev_{'b' * 32}"
            running_revision = f"rev_{'c' * 32}"
            cancellation_revision = f"rev_{'d' * 32}"
            terminal_revision = f"rev_{'e' * 32}"
            rows = (
                (target_id, queued_revision, "queued"),
                (target_id, running_revision, "running"),
                (target_id, cancellation_revision, "cancellation_requested"),
                (target_id, terminal_revision, "completed"),
                (f"preset_{'f' * 32}", terminal_revision, "queued"),
            )
            connection.executemany(
                "INSERT INTO conversation_agent_turns VALUES (?, ?, ?)",
                rows,
            )
            connection.commit()

            for state, preset_revision in (
                ("queued", queued_revision),
                ("running", running_revision),
                ("cancellation_requested", cancellation_revision),
            ):
                with self.subTest(state=state):
                    self.assertTrue(
                        has_nonterminal_agent_turn_for_sequential_preset_revision(
                            path=path,
                            preset_id=target_id,
                            preset_revision=preset_revision,
                        )
                    )
            self.assertFalse(
                has_nonterminal_agent_turn_for_sequential_preset_revision(
                    path=path,
                    preset_id=target_id,
                    preset_revision=terminal_revision,
                )
            )
            self.assertFalse(
                has_nonterminal_agent_turn_for_sequential_preset_revision(
                    path=path,
                    preset_id=target_id,
                    preset_revision=f"rev_{'0' * 32}",
                )
            )


if __name__ == "__main__":
    unittest.main()
