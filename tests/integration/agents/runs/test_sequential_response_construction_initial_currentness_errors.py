from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    response_construction_initial_challenge_memory as challenge_memory,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_currentness import (
    SequentialRunResponseConstructionInitialCurrentnessUnavailableError,
    _capture_sequential_run_response_construction_initial_currentness_custody,
)
from tests.integration.agents.runs.test_sequential_response_construction_initial_challenge import (
    _arranged,
)

_PATH_CANARY = "PRIVATE_SELECTED_V2_CURRENTNESS_PATH_CANARY"


class SequentialResponseConstructionInitialCurrentnessErrorTests(unittest.TestCase):
    def test_capture_fixed_error_exposes_no_path_plan_or_preflight_graph(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            composition = arranged.currentness._composition
            private_home = Path(temporary) / _PATH_CANARY
            with self.assertRaises(
                SequentialRunResponseConstructionInitialCurrentnessUnavailableError
            ) as caught:
                _capture_sequential_run_response_construction_initial_currentness_custody(
                    app_home=private_home,
                    plugin_source_roots=composition.source_roots,
                    mounted_runtime=composition.mounted_runtime,
                    runtime_scope=composition.runtime_scope,
                    initiator=composition.initiator,
                    binding=composition.binding,
                    authority_scope=composition.authority_scope,
                    prepare_result=composition.prepare_result,
                    preflight=composition.preflight,
                    request=composition.request,
                    worker_settings=composition.worker_settings,
                    computer_plan=composition.computer_plan,
                    worker_recipe=composition.worker_recipe,
                    computer=composition.computer,
                    model=composition.model,
                )
            error = caught.exception
            self.assertEqual(
                str(error),
                "selected v2 initial Run currentness is unavailable.",
            )
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            retained: list[object] = []
            traceback = error.__traceback__
            while traceback is not None:
                if traceback.tb_frame.f_globals.get("__name__", "").startswith("branespace."):
                    retained.extend(traceback.tb_frame.f_locals.values())
                traceback = traceback.tb_next
            self.assertNotIn(composition.prepare_result, retained)
            self.assertNotIn(composition.preflight, retained)
            self.assertNotIn(_PATH_CANARY, repr(retained))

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
