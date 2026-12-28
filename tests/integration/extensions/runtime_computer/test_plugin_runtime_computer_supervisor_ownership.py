from __future__ import annotations

import unittest
from contextlib import ExitStack
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceIdentityDrift,
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from tests.support.computer.resources.mounts import (
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _host_facts,
    _inspect,
    _mount,
    _patched_supervisor,
    _prepare,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def _mount_provider(self, resolver):
        catalog = _mount((_facet(resolver=resolver, with_handler=True),))
        self.addCleanup(catalog.stop)
        return catalog

    def test_linux_principal_drift_fences_supervisor_before_command_preparation(self) -> None:
        manager = _FakeSupervisorManager()
        current = _host_facts(platform_family="linux")
        with _patched_supervisor(manager, host_facts=lambda: current):
            catalog = self._mount_provider(lambda: _declaration(platform_family="linux"))
            (record,) = _inspect(catalog)
            self.assertTrue(record.execution_ready)
            current = _host_facts(
                platform_family="linux", host_principal_revision="sha256:" + "d" * 64
            )
            with self.assertRaises(MountedComputerResourceIdentityDrift):
                _prepare(catalog, record)
        self.assertGreaterEqual(manager.close_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))

    def test_interruption_after_manager_launch_before_slot_store_fences_relaunch(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()

        def interrupt_ready_proxy_store(resource, name: str, value: object) -> None:
            if name == "ready_proxy" and value is not None:
                raise KeyboardInterrupt
            object.__setattr__(resource, name, value)

        with _patched_supervisor(manager):
            catalog = self._mount_provider(_valid_resolver)
            (record,) = _inspect(catalog)
            first = _prepare(catalog, record)
            handoff = _freeze_resource(
                catalog,
                preparation=first,
                operation_id="00000000-0000-4000-8000-000000000105",
            )
            self.addCleanup(handoff.close_proven_pre_t1)
            with (
                patch(
                    "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                    "_MountedComputerResource.__setattr__",
                    new=interrupt_ready_proxy_store,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                _prepare(catalog, record)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _prepare(catalog, record)

        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(len(manager.proxies), 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertGreaterEqual(manager.close_count, 2)

    def test_inspection_recovers_initial_launch_failure_without_preparing_an_operation(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        manager.launch_unavailable = True
        with _patched_supervisor(manager):
            catalog = self._mount_provider(_valid_resolver)
            (unavailable,) = _inspect(catalog)
            manager.launch_unavailable = False
            (recovered,) = _inspect(catalog)

        self.assertFalse(unavailable.execution_ready)
        self.assertTrue(recovered.execution_ready)
        self.assertEqual(recovered.descriptor, unavailable.descriptor)
        self.assertEqual(len(manager.proxies), 1)
        self.assertEqual(manager.leases, [])
        self.assertEqual(catalog._preparations, {})

    def test_false_final_ready_recognition_retains_proxy_for_exact_restart(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with _patched_supervisor(manager):
            catalog = self._mount_provider(_valid_resolver)
            (record,) = _inspect(catalog)
            first = _prepare(catalog, record)
            handoff = _freeze_resource(
                catalog,
                preparation=first,
                operation_id="00000000-0000-4000-8000-000000000109",
            )
            self.addCleanup(handoff.close_proven_pre_t1)
            manager.reject_ready_recognition_once = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _prepare(catalog, record)
            manager.proxies[-1].alive = False
            recovered = _prepare(catalog, record)

        self.assertEqual(
            recovered.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(manager.restart_count, 1)

    def test_inspection_readiness_recovery_revalidates_fresh_declaration_before_launch(
        self,
    ) -> None:
        def mutable_resolver(state):
            def resolve():
                return state[0]

            return resolve

        for changed in (object(), _declaration(display_label="Changed descriptor")):
            with self.subTest(malformed=type(changed) is object), ExitStack() as cleanup:
                manager = _FakeSupervisorManager()
                manager.launch_unavailable = True
                current = [_declaration()]
                with _patched_supervisor(manager):
                    catalog = _mount(
                        (_facet(resolver=mutable_resolver(current), with_handler=True),)
                    )
                    cleanup.callback(catalog.stop)
                    _inspect(catalog)
                    prior_launches = manager.launch_count
                    manager.launch_unavailable = False
                    current[0] = changed
                    (rejected,) = _inspect(catalog)
                    current[0] = _declaration()
                    (latched,) = _inspect(catalog)
                self.assertFalse(rejected.execution_ready)
                self.assertFalse(latched.execution_ready)
                self.assertEqual(manager.launch_count, prior_launches)
                self.assertEqual(manager.proxies, [])

    def test_inspection_recovery_rechecks_runtime_identity_after_resolver(self) -> None:
        manager = _FakeSupervisorManager()
        manager.launch_unavailable = True
        mutate_identity = False

        def resolver() -> ComputerResourceDescriptorDeclaration:
            if mutate_identity:
                object.__setattr__(facet, "_runtime_artifact_revision", "sha256:" + "d" * 64)
            return _declaration()

        facet = _facet(resolver=resolver, with_handler=True)
        with _patched_supervisor(manager):
            catalog = _mount((facet,))
            self.addCleanup(catalog.stop)
            _inspect(catalog)
            prior_launches = manager.launch_count
            manager.launch_unavailable = False
            mutate_identity = True
            (blocked,) = _inspect(catalog)
        self.assertFalse(blocked.execution_ready)
        self.assertEqual(manager.launch_count, prior_launches)
        self.assertEqual(manager.proxies, [])

    def test_inspection_recovers_one_dead_ready_worker_before_preparation(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with _patched_supervisor(manager):
            catalog = self._mount_provider(_valid_resolver)
            (ready,) = _inspect(catalog)
            manager.proxies[-1].alive = False
            (recovered,) = _inspect(catalog)
            restart_count_before_prepare = manager.restart_count
            preparation = _prepare(catalog, ready)

        self.assertTrue(ready.execution_ready)
        self.assertTrue(recovered.execution_ready)
        self.assertIsNone(recovered.unavailable_code)
        self.assertEqual(restart_count_before_prepare, 1)
        self.assertEqual(manager.restart_count, 1)
        self.assertEqual(preparation.resource_reference, ready.descriptor.resource_reference)

    def test_failed_dead_worker_restart_falls_back_to_manager_fenced_launch(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with _patched_supervisor(manager):
            catalog = self._mount_provider(_valid_resolver)
            (record,) = _inspect(catalog)
            manager.proxies[-1].alive = False
            manager.restart_unavailable = True
            preparation = _prepare(catalog, record)

        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(manager.restart_count, 1)
        self.assertEqual(manager.close_count, 0)


if __name__ == "__main__":
    unittest.main()
