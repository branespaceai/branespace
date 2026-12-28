from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    MountedComputerResourcesUnavailable,
)
from tests.support.computer.resources.mounts import (
    HOST_GENERATION_ONE,
    HOST_GENERATION_TWO,
    RESOURCE_REFERENCE_ONE,
    RESOURCE_REFERENCE_TWO,
    _challenge,
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _inspect,
    _mount,
    _patched_host_facts,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def _mount_provider(self, resolver):
        catalog = _mount((_facet(resolver=resolver, with_handler=True),))
        self.addCleanup(catalog.stop)
        return catalog

    def _assert_challenge_unavailable(self, catalog, record) -> None:
        with self.assertRaises(MountedComputerResourcesUnavailable) as denied:
            _challenge(catalog, record)
        self.assertIs(type(denied.exception), MountedComputerResourcesUnavailable)

    def test_challenge_prepare_rejects_stale_foreign_and_forked_use(self) -> None:
        first_manager = _FakeSupervisorManager()
        second_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state.uuid4",
                side_effect=(
                    HOST_GENERATION_ONE,
                    HOST_GENERATION_TWO,
                    RESOURCE_REFERENCE_ONE,
                    RESOURCE_REFERENCE_TWO,
                ),
            ),
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                side_effect=(first_manager, second_manager),
            ),
            _patched_host_facts(),
        ):
            first_catalog = self._mount_provider(_valid_resolver)
            second_catalog = self._mount_provider(_valid_resolver)
            (first_record,) = _inspect(first_catalog)
            (second_record,) = _inspect(second_catalog)
            self._assert_challenge_unavailable(first_catalog, second_record)
            preparation = _challenge(first_catalog, first_record)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(
                    second_catalog,
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000124",
                )
            fork_handoff = ComputerResourceOperationHandoff()
            with (
                patch(
                    "branespace.app.services.extensions.runtime.computer.computer_mounts._CURRENT_PROCESS_ID",
                    return_value=9_999_999,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                first_catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000125",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=fork_handoff,
                )
            handoff = _freeze_resource(
                first_catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000126",
            )
            self.addCleanup(handoff.close_proven_pre_t1)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(
                    first_catalog,
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000127",
                )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertEqual(len(first_manager.leases), 1)
        self.assertEqual(second_manager.leases, [])


if __name__ == "__main__":
    unittest.main()
