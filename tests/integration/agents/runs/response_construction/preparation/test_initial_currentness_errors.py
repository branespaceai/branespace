from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_memory as challenge_memory,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
)


class SequentialResponseConstructionInitialCurrentnessErrorTests(unittest.TestCase):
    def test_transferred_cleanup_terminal_state_replays_interrupted_scrub(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            delegate = _CleanupDelegate()
            with arranged.currentness._lock:
                arranged.currentness._state = "transferred"
                arranged.currentness._transferred_cleanup_delegate = delegate
                arranged.currentness._composition = None
                arranged.currentness._mounted_loading_result = None

            def interrupt_after_delegate_clear(custody: object) -> None:
                custody._transferred_cleanup_delegate = None  # type: ignore[attr-defined]
                raise KeyboardInterrupt

            with patch.object(
                challenge_memory,
                "_scrub_revoked_initial_currentness",
                side_effect=interrupt_after_delegate_clear,
            ):
                self.assertTrue(
                    challenge_memory._revoke_initial_currentness_attempt(
                        arranged.currentness,
                    )
                )
            self.assertEqual(delegate.calls, 1)
            self.assertEqual(arranged.currentness._state, "revoked")
            self.assertIsNone(arranged.currentness._transferred_cleanup_delegate)

            self.assertFalse(
                challenge_memory._revoke_initial_currentness_attempt(
                    arranged.currentness,
                )
            )
            self.assertEqual(delegate.calls, 1)
            self.assertEqual(arranged.currentness._state, "revoked")
            self.assertIsNone(arranged.currentness._composition)
            self.assertIsNone(arranged.currentness._mounted_loading_result)


class _CleanupDelegate:
    def __init__(self) -> None:
        self.calls = 0

    def _revoke_for_live_challenge_registry(self) -> None:
        self.calls += 1


if __name__ == "__main__":
    unittest.main()
