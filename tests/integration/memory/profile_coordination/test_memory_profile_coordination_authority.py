from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path

from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from tests.support.memory.profiles.profile_coordination import _prepare_joined
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
)


class MemoryProfileCoordinationAuthorityTests(unittest.TestCase):
    def test_zero_lane_profile_is_ready_without_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
            )
            recall = observe = None
            try:
                recall, observe = _prepare_joined(joined)
                for coordination in (recall, observe):
                    self.assertIs(
                        coordination._inspect_current_plan_authority(
                            app_home=joined.fixture.memory.app_home
                        ),
                        _MemoryOperationAuthorityInspectionState.READY,
                    )
            finally:
                for coordination in (recall, observe):
                    if coordination is not None:
                        with suppress(BaseException):
                            coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_all_exact_lane_grants_are_required_before_lifecycle_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall = observe = None
            try:
                recall, observe = _prepare_joined(joined)
                for coordination in (recall, observe):
                    self.assertIs(
                        coordination._inspect_current_plan_authority(
                            app_home=joined.fixture.memory.app_home
                        ),
                        _MemoryOperationAuthorityInspectionState.DENIED,
                    )

                _grant_plan_authorities(joined)

                for coordination in (recall, observe):
                    self.assertIs(
                        coordination._inspect_current_plan_authority(
                            app_home=joined.fixture.memory.app_home
                        ),
                        _MemoryOperationAuthorityInspectionState.READY,
                    )
            finally:
                for coordination in (recall, observe):
                    if coordination is not None:
                        with suppress(BaseException):
                            coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())


if __name__ == "__main__":
    unittest.main()
