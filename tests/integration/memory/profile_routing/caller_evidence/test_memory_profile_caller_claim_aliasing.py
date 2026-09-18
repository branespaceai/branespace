from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from tests.support.memory.profiles.profile_scoped_callers import _begin_recall, _build_fixture


class MemoryProfileCallerClaimAliasingTests(unittest.TestCase):
    def test_claimed_copy_cannot_retarget_the_private_selection_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_fixture(Path(tmpdir))
            selections = tuple(replace(selection) for selection in fixture.recall_prebinding)
            claim = _begin_recall(fixture, selections=selections)
            lease = claim._begin_plan_admission(selections=selections)
            lease._bind_caller_activation(caller_activation=fixture.agent_activation)

            claimed = lease._claim_selection_once(selection=selections[0])
            retargeted_provider_id = "ai.branespace.fixture.retargeted_memory_recall"
            object.__setattr__(selections[0], "provider_id", retargeted_provider_id)
            object.__setattr__(claimed, "provider_id", retargeted_provider_id)

            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                lease._claim_selection_once(selection=selections[1])


if __name__ == "__main__":
    unittest.main()
