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
            connection.executescript(
                """
                CREATE TABLE events (
                    sequence INTEGER PRIMARY KEY,
                    id TEXT NOT NULL,
                    event_type TEXT NOT NULL
                );
                CREATE TABLE conversation_agent_turns (
                    history_transition_id TEXT,
                    preset_id TEXT NOT NULL,
                    preset_revision TEXT NOT NULL,
                    state TEXT NOT NULL
                );
                """
            )
            target_id = f"preset_{'a' * 32}"
            queued_revision = f"rev_{'b' * 32}"
            running_revision = f"rev_{'c' * 32}"
            cancellation_revision = f"rev_{'d' * 32}"
            terminal_revision = f"rev_{'e' * 32}"
            historical_revision = f"rev_{'1' * 32}"
            current_transition_id = "00000000-0000-4000-8000-000000000010"
            connection.execute(
                "INSERT INTO events VALUES (1, ?, 'kernel.storage.history_transitioned.v1')",
                (current_transition_id,),
            )
            rows = (
                (current_transition_id, target_id, queued_revision, "queued"),
                (current_transition_id, target_id, running_revision, "running"),
                (current_transition_id, target_id, cancellation_revision, "cancellation_requested"),
                (current_transition_id, target_id, terminal_revision, "completed"),
                (current_transition_id, f"preset_{'f' * 32}", terminal_revision, "queued"),
                (None, target_id, historical_revision, "running"),
            )
            connection.executemany(
                "INSERT INTO conversation_agent_turns VALUES (?, ?, ?, ?)",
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
                    preset_revision=historical_revision,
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
