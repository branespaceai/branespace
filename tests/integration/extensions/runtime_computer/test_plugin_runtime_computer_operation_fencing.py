from __future__ import annotations

import copy
import inspect
import pickle
import unittest
from unittest.mock import patch

from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorOutcomeUnknownError,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    ComputerResourceOperationOutcomeUnknown,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
    mount_computer_resources,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    computer_resource_physical_lock_id,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
)
from tests.support.computer.resources.mounts import (
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _identity,
    _inspect,
    _mount,
    _patched_host_facts,
    _provider_id,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_handoff_rejects_forked_claim_without_touching_an_inherited_lock(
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
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = ComputerResourceOperationHandoff()
            catalog.freeze_prepared_resource(
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000118",
                durable_quarantined_physical_resource_lock_ids=(),
                handoff=handoff,
            )
            with (
                patch(
                    "branespace.app.services.extensions.runtime.computer.computer_mounts._CURRENT_PROCESS_ID",
                    return_value=9_999_999,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                handoff.claim()

        self.assertTrue(manager.leases[-1].closed)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_freeze_ready_recognition_interruption_fences_the_catalog(self) -> None:
        manager = _FakeSupervisorManager()
        operation_id = "00000000-0000-4000-8000-000000000103"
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
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            manager.interrupt_ready_recognition = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id=operation_id,
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            manager.interrupt_ready_recognition = False
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertEqual(manager.proxies[0].state, "closed")
        self.assertGreaterEqual(manager.close_count, 2)

    def test_scope_revocation_interruption_after_freeze_fences_unpublished_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_revoke = PluginRuntimeOperationScope.revoke

        def revoke_then_interrupt(scope: PluginRuntimeOperationScope) -> None:
            original_revoke(scope)
            raise KeyboardInterrupt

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
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with (
                patch.object(
                    PluginRuntimeOperationScope,
                    "revoke",
                    new=revoke_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000111",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertGreaterEqual(manager.close_count, 2)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_scope_runner_post_freeze_interruption_fences_unpublished_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_run = PluginRuntimeOperationScope._run_while_active

        def run_then_interrupt(
            scope: PluginRuntimeOperationScope,
            work,
        ) -> None:
            original_run(scope, work)
            raise KeyboardInterrupt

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
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with (
                patch.object(
                    PluginRuntimeOperationScope,
                    "_run_while_active",
                    new=run_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000112",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertGreaterEqual(manager.close_count, 2)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_catalog_runner_wrapper_post_freeze_interruption_is_outer_fenced(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_run = MountedComputerResourceCatalog._run_in_operation_scope

        def run_then_interrupt(
            catalog: MountedComputerResourceCatalog,
            work,
            *,
            publication=None,
        ) -> None:
            original_run(
                catalog,
                work,
                publication=publication,
            )
            raise KeyboardInterrupt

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
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "_run_in_operation_scope",
                    new=run_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000113",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=record.descriptor.resource_reference,
                    identity=_identity(catalog, record.descriptor.resource_reference),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertGreaterEqual(manager.close_count, 2)
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_quarantine_between_prepare_and_freeze_denies_and_local_union_is_alias_wide(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        operation_id = "00000000-0000-4000-8000-000000000102"
        facets = (
            _facet(
                provider_id=_provider_id("alias_a"),
                resolver=_valid_resolver,
                with_handler=True,
            ),
            _facet(
                provider_id=_provider_id("alias_b"),
                resolver=_valid_resolver,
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
            records = _inspect(catalog)
            first = catalog.prepare_resource(
                resource_reference=records[0].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records[0].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=first,
                    operation_id=operation_id,
                    durable_quarantined_physical_resource_lock_ids=(
                        computer_resource_physical_lock_id(),
                    ),
                    handoff=ComputerResourceOperationHandoff(),
                )
            quarantine_source = catalog.prepare_resource(
                resource_reference=records[0].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records[0].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            quarantine_handoff = _freeze_resource(
                catalog,
                preparation=quarantine_source,
                operation_id=operation_id,
            )
            pre_frozen_alias = catalog.prepare_resource(
                resource_reference=records[1].descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    records[1].descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            alias_handoff = _freeze_resource(
                catalog,
                preparation=pre_frozen_alias,
                operation_id="00000000-0000-4000-8000-000000000108",
            )
            catalog.retain_process_local_quarantine(quarantine_source)
            quarantined = _inspect(catalog)

        self.assertEqual(len(quarantined), 2)
        self.assertTrue(all(not record.execution_ready for record in quarantined))
        self.assertTrue(
            all(
                record.unavailable_code == COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED
                for record in quarantined
            )
        )
        with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
            alias_handoff.invoke(
                request=None,  # type: ignore[arg-type]
                deadline_monotonic_ns=1,
                limits=None,  # type: ignore[arg-type]
            )
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertIsInstance(quarantine_handoff, ComputerResourceOperationHandoff)
        self.assertGreaterEqual(manager.close_count, 2)

    def test_quarantine_close_interruption_cannot_report_success_and_retry_fences_lease(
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
            preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = _freeze_resource(
                catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000110",
            )
            manager.interrupt_close_once = True
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.retain_process_local_quarantine(preparation)
            self.assertEqual(manager.leases[-1].proxy.state, "frozen")
            catalog.retain_process_local_quarantine(preparation)

        with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
            handoff.invoke(
                request=None,  # type: ignore[arg-type]
                deadline_monotonic_ns=1,
                limits=None,  # type: ignore[arg-type]
            )
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertEqual(manager.close_count, 1)

    def test_preparation_is_redacted_nonserializable_and_not_cross_catalog(
        self,
    ) -> None:
        first_manager = _FakeSupervisorManager()
        second_manager = _FakeSupervisorManager()
        with (
            patch(
                "branespace.app.services.extensions.runtime.computer.computer_mount_state."
                "ComputerProviderSupervisorManager",
                side_effect=(first_manager, second_manager),
            ),
            _patched_host_facts(),
        ):
            first_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            second_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            (record,) = _inspect(first_catalog)
            preparation = first_catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(
                    first_catalog,
                    record.descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                second_catalog.retain_process_local_quarantine(preparation)

        self.assertEqual(repr(preparation), "<prepared computer resource redacted>")
        self.assertFalse(hasattr(preparation, "__dict__"))
        self.assertFalse(hasattr(preparation, "payload"))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(preparation)

    def test_mount_api_has_no_supervisor_readiness_injection_escape_hatch(self) -> None:
        factory_parameters = set(inspect.signature(mount_computer_resources).parameters)
        constructor_parameters = set(inspect.signature(MountedComputerResourceCatalog).parameters)
        prepare_parameters = inspect.signature(
            MountedComputerResourceCatalog.prepare_resource
        ).parameters

        self.assertEqual(
            factory_parameters,
            {"app_home", "facets", "operation_scope_registry"},
        )
        self.assertEqual(
            constructor_parameters,
            {"app_home", "facets", "operation_scope_registry"},
        )
        self.assertEqual(
            set(prepare_parameters),
            {
                "self",
                "resource_reference",
                "identity",
                "durable_quarantined_physical_resource_lock_ids",
            },
        )
        self.assertTrue(
            all(
                parameter.default is inspect.Parameter.empty
                for parameter in prepare_parameters.values()
            )
        )
        for callable_value in (
            mount_computer_resources,
            MountedComputerResourceCatalog,
        ):
            signature = inspect.signature(callable_value)
            self.assertTrue(
                all(
                    parameter.default is inspect.Parameter.empty
                    for parameter in signature.parameters.values()
                )
            )
        for name in (
            "mark_supervisor_ready",
            "set_supervisor_readiness",
            "_mark_supervisor_ready",
            "_set_supervisor_readiness",
        ):
            self.assertFalse(hasattr(MountedComputerResourceCatalog, name))


if __name__ == "__main__":
    unittest.main()
