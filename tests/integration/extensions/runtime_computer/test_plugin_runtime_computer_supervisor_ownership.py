from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.computer.host import (
    ComputerHostFacts,
    ComputerHostFactsUnavailable,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    MountedComputerResourceIdentityDrift,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
)
from tests.support.computer.resources.mounts import (
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _host_facts,
    _identity,
    _inspect,
    _mount,
    _patched_host_facts,
    _provider_id,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_catalog_constructs_exactly_one_owned_supervisor_manager(self) -> None:
        manager = _FakeSupervisorManager()
        with patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "ComputerProviderSupervisorManager",
            return_value=manager,
        ) as constructor:
            catalog = _mount(())

        constructor.assert_called_once_with(app_home=Path("/fixture/.branespace"))
        catalog.stop()
        catalog.stop()
        self.assertEqual(manager.close_count, 2)

    def test_owned_supervisor_readiness_is_observed_without_relaunch(self) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (first,) = _inspect(catalog)
            (second,) = _inspect(catalog)

        self.assertTrue(first.execution_ready)
        self.assertTrue(second.execution_ready)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)

    def test_launch_failure_preserves_descriptor_and_allows_manager_fenced_retry(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        manager.launch_unavailable = True
        resolver_calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal resolver_calls
            resolver_calls += 1
            return _declaration()

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            manager.launch_unavailable = False
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertFalse(record.execution_ready)
        self.assertEqual(
            record.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(resolver_calls, 2)

    def test_interruption_after_manager_launch_before_slot_store_fences_relaunch(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()

        def interrupt_ready_proxy_store(resource, name: str, value: object) -> None:
            if name == "ready_proxy" and value is not None:
                raise KeyboardInterrupt
            object.__setattr__(resource, name, value)

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            _freeze_resource(
                catalog,
                preparation=first,
                operation_id="00000000-0000-4000-8000-000000000105",
            )
            with (
                patch(
                    "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                    "_MountedComputerResource.__setattr__",
                    new=interrupt_ready_proxy_store,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(len(manager.proxies), 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertGreaterEqual(manager.close_count, 2)

    def test_false_final_ready_recognition_retains_proxy_for_exact_restart(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            _freeze_resource(
                catalog,
                preparation=first,
                operation_id="00000000-0000-4000-8000-000000000109",
            )
            manager.reject_ready_recognition_once = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            manager.proxies[-1].alive = False
            recovered = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertEqual(
            recovered.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(manager.restart_count, 1)

    def test_only_prepare_restarts_one_dead_ready_worker_after_fresh_validation(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (ready,) = _inspect(catalog)
            manager.proxies[-1].alive = False
            (dead,) = _inspect(catalog)
            restart_count_before_prepare = manager.restart_count
            preparation = catalog.prepare_resource(
                resource_reference=ready.descriptor.resource_reference,
                identity=_identity(catalog, ready.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertTrue(ready.execution_ready)
        self.assertFalse(dead.execution_ready)
        self.assertEqual(
            dead.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertEqual(restart_count_before_prepare, 0)
        self.assertEqual(manager.restart_count, 1)
        self.assertEqual(preparation.resource_reference, ready.descriptor.resource_reference)

    def test_failed_dead_worker_restart_falls_back_to_manager_fenced_launch(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            manager.proxies[-1].alive = False
            manager.restart_unavailable = True
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.launch_count, 2)
        self.assertEqual(manager.restart_count, 1)
        self.assertEqual(manager.close_count, 0)

    def test_fresh_resolver_failure_is_untyped_operational_and_retryable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        resolver_fails = False

        def resolver() -> ComputerResourceDescriptorDeclaration:
            if resolver_fails:
                raise RuntimeError("private provider failure")
            return _declaration()

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            resolver_fails = True
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(raised.exception), MountedComputerResourcesUnavailable)
            resolver_fails = False
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )

        self.assertEqual(
            preparation.resource_reference,
            record.descriptor.resource_reference,
        )
        self.assertEqual(manager.close_count, 0)

    def test_fresh_host_probe_failure_is_untyped_and_fences_supervisor(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        host_unavailable = False

        def host_facts() -> ComputerHostFacts:
            if host_unavailable:
                raise ComputerHostFactsUnavailable
            return _host_facts()

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "resolve_local_macos_computer_host_facts",
                side_effect=host_facts,
            ),
        ):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            host_unavailable = True
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(raised.exception), MountedComputerResourcesUnavailable)
            host_unavailable = False
            with self.assertRaises(MountedComputerResourcesUnavailable) as fenced:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(fenced.exception), MountedComputerResourcesUnavailable)

        self.assertGreaterEqual(manager.close_count, 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))

    def test_malformed_fresh_declaration_latches_only_its_contribution_unavailable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current: object = _declaration()
        resolver_calls = 0

        def resolver() -> object:
            nonlocal resolver_calls
            resolver_calls += 1
            return current

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            current = object()
            with self.assertRaises(MountedComputerResourcesUnavailable) as raised:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(raised.exception), MountedComputerResourcesUnavailable)
            calls_after_malformed = resolver_calls
            current = _declaration()
            with self.assertRaises(MountedComputerResourcesUnavailable) as latched:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(type(latched.exception), MountedComputerResourcesUnavailable)
            (inspection,) = _inspect(catalog)

        self.assertEqual(resolver_calls, calls_after_malformed)
        self.assertFalse(inspection.execution_ready)
        self.assertEqual(
            inspection.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )
        self.assertEqual(manager.close_count, 0)

    def test_same_generation_declaration_drift_latches_resource_unavailable(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current = _declaration()
        resolver_calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal resolver_calls
            resolver_calls += 1
            return current

        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount((_facet(resolver=resolver, with_handler=True),))
            (record,) = _inspect(catalog)
            stale_preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            current = _declaration(display_label="Drifted computer")
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            calls_after_drift = resolver_calls
            current = _declaration()
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=stale_preparation,
                    operation_id="00000000-0000-4000-8000-000000000104",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            (latched,) = _inspect(catalog)

        self.assertEqual(resolver_calls, calls_after_drift)
        self.assertEqual(manager.restart_count, 0)
        self.assertFalse(latched.execution_ready)
        self.assertEqual(
            latched.unavailable_code,
            COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
        )

    def test_provider_declaration_drift_does_not_disable_an_unrelated_provider(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current_first = _declaration(display_label="Alias A")

        def first_resolver() -> ComputerResourceDescriptorDeclaration:
            return current_first

        def second_resolver() -> ComputerResourceDescriptorDeclaration:
            return _declaration(display_label="Alias B")

        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=first_resolver,
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=second_resolver,
                with_handler=True,
            ),
        )
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            _patched_host_facts(),
        ):
            catalog = _mount(facets)
            records = {record.descriptor.display_label: record for record in _inspect(catalog)}
            second_preparation = catalog.prepare_resource(
                resource_reference=records["Alias B"].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records["Alias B"].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            current_first = _declaration(display_label="Alias A drifted")
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=records["Alias A"].descriptor.resource_reference,
                    identity=_identity(
                        catalog,
                        records["Alias A"].descriptor.resource_reference,
                    ),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            handoff = _freeze_resource(
                catalog,
                preparation=second_preparation,
                operation_id="00000000-0000-4000-8000-000000000106",
            )

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertIsNotNone(manager.leases[-1])
        self.assertEqual(manager.close_count, 0)

    def test_host_principal_drift_fences_prepared_alias_before_provider_drift(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        current_first = _declaration(display_label="Alias A")
        current_host = _host_facts()

        def first_resolver() -> ComputerResourceDescriptorDeclaration:
            return current_first

        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=first_resolver,
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=lambda: _declaration(display_label="Alias B"),
                with_handler=True,
            ),
        )
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                return_value=manager,
            ),
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "resolve_local_macos_computer_host_facts",
                side_effect=lambda: current_host,
            ),
        ):
            catalog = _mount(facets)
            records = {record.descriptor.display_label: record for record in _inspect(catalog)}
            second_preparation = catalog.prepare_resource(
                resource_reference=records["Alias B"].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records["Alias B"].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            current_first = _declaration(display_label="Alias A drifted")
            current_host = _host_facts(
                host_principal_revision="sha256:" + "d" * 64,
            )
            with self.assertRaises(MountedComputerResourceIdentityDrift) as drift:
                catalog.prepare_resource(
                    resource_reference=records["Alias A"].descriptor.resource_reference,
                    identity=_identity(
                        catalog,
                        records["Alias A"].descriptor.resource_reference,
                    ),
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                drift.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )
            with self.assertRaises(MountedComputerResourceIdentityDrift) as stale:
                catalog.freeze_prepared_resource(
                    preparation=second_preparation,
                    operation_id="00000000-0000-4000-8000-000000000107",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            self.assertIs(
                stale.exception.code,
                MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
            )

        self.assertGreaterEqual(manager.close_count, 2)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))


if __name__ == "__main__":
    unittest.main()
