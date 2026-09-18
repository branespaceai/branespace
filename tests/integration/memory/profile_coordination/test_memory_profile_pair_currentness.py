from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path

from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
    _MemoryProfileCoordinationCurrentnessPhase,
    _MemoryProfileCoordinationPairCurrentnessSeal,
    _seal_memory_profile_coordination_pair_currentness,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_coordination import _prepare_joined
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
)


class MemoryProfilePairCurrentnessTests(unittest.TestCase):
    def test_ready_claimed_and_retired_terminal_pair_remains_inspectable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall = observe = None
            try:
                recall, observe = _prepare_joined(joined)
                seal = _seal_memory_profile_coordination_pair_currentness(
                    recall=recall,
                    observe=observe,
                )
                binding, authority, recall_plan, observe_plan = (
                    seal._binding_evidence_for_sequential_join()
                )
                self.assertIs(binding, joined.binding)
                self.assertIs(authority, joined.authority_scope)
                self.assertIs(recall_plan, joined.recall_admitted.plan)
                self.assertIs(observe_plan, joined.observe_admitted.plan)

                self.assertIs(
                    _inspect_pair(
                        seal,
                        joined,
                        recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                        observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                    ),
                    _MemoryOperationAuthorityInspectionState.DENIED,
                )
                _grant_plan_authorities(joined)
                self.assertIs(
                    _inspect_pair(
                        seal,
                        joined,
                        recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                        observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                    ),
                    _MemoryOperationAuthorityInspectionState.READY,
                )

                recall._claim_for_fanout()
                observe._claim_for_fanout()
                self.assertIs(
                    _inspect_pair(
                        seal,
                        joined,
                        recall_phase=_MemoryProfileCoordinationCurrentnessPhase.CLAIMED,
                        observe_phase=_MemoryProfileCoordinationCurrentnessPhase.CLAIMED,
                    ),
                    _MemoryOperationAuthorityInspectionState.READY,
                )

                recall._revoke()
                self.assertIs(
                    _inspect_pair(
                        seal,
                        joined,
                        recall_phase=(_MemoryProfileCoordinationCurrentnessPhase.RETIRED_TERMINAL),
                        observe_phase=_MemoryProfileCoordinationCurrentnessPhase.CLAIMED,
                    ),
                    _MemoryOperationAuthorityInspectionState.READY,
                )

                observe._revoke()
                self.assertIs(
                    _inspect_pair(
                        seal,
                        joined,
                        recall_phase=(_MemoryProfileCoordinationCurrentnessPhase.RETIRED_TERMINAL),
                        observe_phase=(_MemoryProfileCoordinationCurrentnessPhase.RETIRED_TERMINAL),
                    ),
                    _MemoryOperationAuthorityInspectionState.READY,
                )
                self.assertEqual(
                    profile_fixtures._total_memory_provider_calls(joined.fixture),
                    0,
                )
            finally:
                for owner in (recall, observe):
                    if owner is not None:
                        with suppress(BaseException):
                            owner._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_foreign_atomic_pair_is_rejected_without_revoking_counterparts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            first = _build_profile_fixture(
                Path(tmpdir) / "first",
                recall_count=1,
                observe_count=1,
            )
            second = _build_profile_fixture(
                Path(tmpdir) / "second",
                recall_count=1,
                observe_count=1,
            )
            first_recall = first_observe = second_recall = second_observe = None
            try:
                first_recall, first_observe = _prepare_joined(first)
                second_recall, second_observe = _prepare_joined(second)
                with self.assertRaises(_MemoryProfileCoordinationUnavailable) as raised:
                    _seal_memory_profile_coordination_pair_currentness(
                        recall=first_recall,
                        observe=second_observe,
                    )
                self.assertEqual(
                    str(raised.exception),
                    "Memory profile coordination unavailable.",
                )
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    first_recall._revalidate_ready()
                with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                    second_observe._revalidate_ready()
                first_observe._revalidate_ready()
                second_recall._revalidate_ready()
            finally:
                for owner in (
                    first_recall,
                    first_observe,
                    second_recall,
                    second_observe,
                ):
                    if owner is not None:
                        with suppress(BaseException):
                            owner._revoke()
                asyncio.run(first.fixture.mounted_runtime.stop())
                asyncio.run(second.fixture.mounted_runtime.stop())

    def test_pair_seal_is_opaque_noncopyable_and_nonserializable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            recall = observe = None
            try:
                recall, observe = _prepare_joined(joined)
                seal = _seal_memory_profile_coordination_pair_currentness(
                    recall=recall,
                    observe=observe,
                )
                self.assertIs(type(seal), _MemoryProfileCoordinationPairCurrentnessSeal)
                self.assertNotIn(str(joined.fixture.memory.app_home), repr(seal))
                for operation in (
                    lambda: copy.copy(seal),
                    lambda: copy.deepcopy(seal),
                    lambda: pickle.dumps(seal),
                    lambda: json.dumps(seal),
                ):
                    with self.assertRaises(TypeError):
                        operation()
            finally:
                for owner in (recall, observe):
                    if owner is not None:
                        with suppress(BaseException):
                            owner._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())


def _inspect_pair(
    seal: _MemoryProfileCoordinationPairCurrentnessSeal,
    joined: object,
    *,
    recall_phase: _MemoryProfileCoordinationCurrentnessPhase,
    observe_phase: _MemoryProfileCoordinationCurrentnessPhase,
) -> _MemoryOperationAuthorityInspectionState:
    return seal._inspect_agent_execution_pair_currentness(
        app_home=joined.fixture.memory.app_home,  # type: ignore[attr-defined]
        source_roots=(joined.fixture.memory.source_root.resolve(),),  # type: ignore[attr-defined]
        mounted_runtime=joined.fixture.mounted_runtime,  # type: ignore[attr-defined]
        recall_phase=recall_phase,
        observe_phase=observe_phase,
    )


if __name__ == "__main__":
    unittest.main()
