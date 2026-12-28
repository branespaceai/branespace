"""Memory pair inspection authenticates custody and refreshes after grant reads."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_coordination.profiles import (
    pair_currentness as profile_pair_currentness,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
    _MemoryProfileCoordinationCurrentnessPhase,
)

from .pair_fixture import bound_memory_fixture

_OWNER = "_PreparedMemoryProfileCoordination"


def _pair_storage_type(proof):
    return type(proof._mounted_runtime.loading_result._publication_metadata.storage_provider)


class MemoryPairCurrentnessSnapshotTests(unittest.TestCase):
    @contextmanager
    def arranged(self):
        with bound_memory_fixture(self) as fixture:
            yield fixture.memory_owners.currentness

    @staticmethod
    def inspect(proof):
        return proof._pair_seal._inspect_agent_execution_pair_currentness(
            app_home=proof._app_home,
            source_roots=proof._source_roots,
            mounted_runtime=proof._mounted_runtime,
            recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
        )

    def test_restoring_corrupt_capsule_does_not_restore_live_authority(self):
        with self.arranged() as proof:
            capsule = getattr(proof._recall_owner, _OWNER + "__capsule")
            field = "_VolatileMemoryProfilePlanCoordinationCapsule__runtime"
            before = getattr(capsule, field)
            setattr(capsule, field, object())
            try:
                with (
                    patch.object(_pair_storage_type(proof), "memory_pair_authority_facts") as read,
                    self.assertLogs(profile_pair_currentness.logger, level="ERROR"),
                ):
                    self.assertIs(
                        self.inspect(proof), _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                    )
                    read.assert_not_called()
            finally:
                setattr(capsule, field, before)
            self.assertEqual(
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__state,
                "revoked",
            )
            with self.assertLogs(profile_pair_currentness.logger, level="ERROR"):
                self.assertIs(
                    self.inspect(proof), _MemoryOperationAuthorityInspectionState.UNAVAILABLE
                )

    def test_replaced_owner_plan_fails_before_runtime_refresh(self):
        for lane in ("_recall_owner", "_observe_owner"):
            with self.subTest(lane=lane), self.arranged() as proof:
                owner = getattr(proof, lane)
                capsule = getattr(owner, _OWNER + "__capsule")
                name = _OWNER + "__plan"
                original = getattr(owner, name)
                try:
                    setattr(owner, name, replace(original))
                    with patch.object(type(capsule), "_validate_runtime_currentness") as refresh:
                        with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                            owner._revalidate_ready()
                        refresh.assert_not_called()
                    self.assertEqual(getattr(owner, _OWNER + "__state"), "revoked")
                finally:
                    setattr(owner, name, original)
