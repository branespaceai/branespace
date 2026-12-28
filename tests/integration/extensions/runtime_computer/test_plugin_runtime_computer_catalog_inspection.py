from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
)
from tests.support.computer.resources.mounts import (
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _host_facts,
    _inspect,
    _mount,
    _patched_host_facts,
    _patched_supervisor,
    _provider_id,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_linux_host_mounts_only_matching_platform_and_posix_contract(self) -> None:
        catalog = _mount(
            (
                _facet(
                    provider_id=_provider_id("linux"),
                    resolver=lambda: _declaration(platform_family="linux"),
                ),
                _facet(provider_id=_provider_id("macos"), resolver=_valid_resolver),
                _facet(
                    provider_id=_provider_id("wrong_contract"),
                    resolver=lambda: _declaration(platform_family="linux"),
                    windows_contract=True,
                ),
            )
        )
        with patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts",
            return_value=_host_facts(platform_family="linux"),
        ):
            (record,) = _inspect(catalog)
        self.assertEqual(record.descriptor.platform_family, "linux")
        self.assertEqual(record.descriptor.argument_transport_id, "posix_argv")
        self.assertEqual(record.descriptor.platform_release, "6.12")

    def test_inspection_restarts_only_a_dead_unused_ready_worker(self) -> None:
        manager = _FakeSupervisorManager()
        with _patched_supervisor(manager):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (before,) = _inspect(catalog)
            manager.proxies[-1].alive = False

            (after,) = _inspect(catalog)

        self.assertTrue(before.execution_ready)
        self.assertTrue(after.execution_ready)
        self.assertEqual(before.descriptor, after.descriptor)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 1)

    def test_handler_identity_still_requires_the_unavailable_supervisor(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        with _patched_host_facts():
            (record,) = _inspect(catalog)

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )

    def _assert_unavailable(self, operation, *, quarantine=(), **selection) -> None:
        with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
            operation(durable_quarantined_physical_resource_lock_ids=quarantine, **selection)
        self.assertEqual(str(raised.exception), MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON)

    def test_noncanonical_resource_references_and_quarantine_ids_fail_closed(self) -> None:
        catalog = _mount(())
        invalid_references: tuple[object, ...] = (
            object(),
            b"00000000-0000-4000-8000-000000000011",
            "not-a-uuid",
            "00000000-0000-4000-8000-00000000001A",
            "{00000000-0000-4000-8000-000000000011}",
        )
        for value in invalid_references:
            with self.subTest(resource_reference=value):
                self._assert_unavailable(
                    catalog.prepare_resource, resource_reference=value, identity=object()
                )

        invalid_quarantine_values: tuple[object, ...] = (
            "sha256:" + "a" * 64,
            (b"sha256:" + b"a" * 64,),
            ("sha256:" + "A" * 64,),
            ("sha256:" + "a" * 63,),
            (object(),),
        )
        for values in invalid_quarantine_values:
            with self.subTest(quarantine_values=values):
                self._assert_unavailable(catalog.inspection_records, quarantine=values)


if __name__ == "__main__":
    unittest.main()
