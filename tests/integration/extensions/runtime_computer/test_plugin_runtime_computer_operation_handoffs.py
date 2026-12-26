from __future__ import annotations

import copy
import pickle
import unittest
from contextlib import ExitStack, contextmanager
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorOutcomeUnknownError,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    ComputerResourceOperationOutcomeUnknown,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
)
from tests.support.computer.resources.mounts import (
    _facet,
    _FakeSupervisorManager,
    _FakeSupervisorProxy,
    _freeze_resource,
    _identity,
    _inspect,
    _mount,
    _patched_host_facts,
    _patched_supervisor,
    _valid_resolver,
)


def _prepare(catalog, record):
    return catalog.prepare_resource(
        resource_reference=record.descriptor.resource_reference,
        identity=_identity(catalog, record.descriptor.resource_reference),
        durable_quarantined_physical_resource_lock_ids=(),
    )


@contextmanager
def _prepared_provider():
    catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
    try:
        (record,) = _inspect(catalog)
        yield catalog, _prepare(catalog, record)
    finally:
        catalog.stop()


def _invoke(handoff, preparation):
    return handoff.invoke(
        request=object(),
        deadline_monotonic_ns=1,
        limits=preparation.mounted_resource.descriptor.limits,
    )


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_preparation_is_linear_and_freezes_only_the_current_exact_proxy(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        operation_id = "00000000-0000-4000-8000-000000000101"
        with _patched_supervisor(manager):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            self.addCleanup(catalog.stop)
            (record,) = _inspect(catalog)
            first = _prepare(catalog, record)
            second = _prepare(catalog, record)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(catalog, preparation=first, operation_id=operation_id)
            self.assertEqual(manager.proxies[-1].state, "ready")
            observation = catalog.inspect_bound_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(catalog, record.descriptor.resource_reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(catalog, preparation=observation, operation_id=operation_id)
            catalog.revoke_prepared_resource(observation)
            handoff = _freeze_resource(
                catalog,
                preparation=second,
                operation_id=operation_id,
            )
            self.addCleanup(handoff.close_proven_pre_t1)

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertIsNotNone(manager.leases[-1])
        self.assertEqual(manager.proxies[-1].state, "frozen")
        self.assertEqual(manager.restart_count, 0)

    def test_freeze_publishes_only_into_one_claimed_caller_owned_handoff(self) -> None:
        with (
            _patched_supervisor() as manager,
            _prepared_provider() as (catalog, preparation),
            ExitStack() as pre_claim,
        ):
            handoff = ComputerResourceOperationHandoff()
            pre_claim.callback(handoff.close_proven_pre_t1)
            returned = catalog.freeze_prepared_resource(
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000114",
                durable_quarantined_physical_resource_lock_ids=(),
                handoff=handoff,
            )

            self.assertIsNone(returned)
            pre_claim.pop_all()
            self.assertIsNone(handoff.claim())
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.claim()
            self.assertIsNotNone(_invoke(handoff, preparation))
            with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
                _invoke(handoff, preparation)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.close_proven_pre_t1()

        self.assertEqual(manager.leases[-1].close_count, 0)
        self.assertEqual(manager.leases[-1].proxy.state, "closed")
        self.assertEqual(manager.leases[-1].invocation_count, 1)
        self.assertEqual(
            repr(handoff),
            "<computer resource operation handoff redacted>",
        )
        self.assertFalse(hasattr(handoff, "lease"))
        self.assertFalse(hasattr(handoff, "payload"))
        self.assertFalse(hasattr(handoff, "close"))
        self.assertFalse(hasattr(handoff, "__dict__"))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(handoff)

    def test_caller_boundary_interruption_can_close_previously_stored_handoff(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_freeze = MountedComputerResourceCatalog.freeze_prepared_resource

        def freeze_then_interrupt(
            catalog: MountedComputerResourceCatalog,
            *,
            preparation,
            operation_id: str,
            durable_quarantined_physical_resource_lock_ids,
            handoff: ComputerResourceOperationHandoff,
        ) -> None:
            original_freeze(
                catalog,
                preparation=preparation,
                operation_id=operation_id,
                durable_quarantined_physical_resource_lock_ids=(
                    durable_quarantined_physical_resource_lock_ids
                ),
                handoff=handoff,
            )
            raise KeyboardInterrupt("injected after publication before caller store")

        with _patched_supervisor(manager):
            catalog, preparation = self.enterContext(_prepared_provider())
            handoff = ComputerResourceOperationHandoff()
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "freeze_prepared_resource",
                    new=freeze_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                try:
                    catalog.freeze_prepared_resource(
                        preparation=preparation,
                        operation_id="00000000-0000-4000-8000-000000000115",
                        durable_quarantined_physical_resource_lock_ids=(),
                        handoff=handoff,
                    )
                finally:
                    handoff.close_proven_pre_t1()
            handoff.close_proven_pre_t1()

        self.assertTrue(manager.leases[-1].closed)
        self.assertEqual(manager.leases[-1].close_count, 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_handoff_does_not_swallow_base_exception_after_invocation_claim(
        self,
    ) -> None:
        with _patched_supervisor() as manager:
            catalog, preparation = self.enterContext(_prepared_provider())
            handoff = _freeze_resource(
                catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000123",
            )
            handoff.claim()
            manager.leases[-1].interrupt_invoke_once = True
            with self.assertRaises(KeyboardInterrupt):
                _invoke(handoff, preparation)
            with self.assertRaises(ComputerResourceOperationOutcomeUnknown):
                _invoke(handoff, preparation)
            catalog.retain_process_local_quarantine(preparation)

        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertEqual(manager.proxies[-1].state, "closed")

    def test_handoff_is_one_freeze_only_and_cannot_cross_catalogs(self) -> None:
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
            self.addCleanup(first_catalog.stop)
            second_catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            self.addCleanup(second_catalog.stop)
            (first_record,) = _inspect(first_catalog)
            (second_record,) = _inspect(second_catalog)
            first_preparation = _prepare(first_catalog, first_record)
            second_preparation = _prepare(second_catalog, second_record)
            handoff = ComputerResourceOperationHandoff()
            first_catalog.freeze_prepared_resource(
                preparation=first_preparation,
                operation_id="00000000-0000-4000-8000-000000000119",
                durable_quarantined_physical_resource_lock_ids=(),
                handoff=handoff,
            )
            try:
                with self.assertRaises(MountedComputerResourcesUnavailable):
                    second_catalog.freeze_prepared_resource(
                        preparation=second_preparation,
                        operation_id="00000000-0000-4000-8000-000000000120",
                        durable_quarantined_physical_resource_lock_ids=(),
                        handoff=handoff,
                    )
                self.assertEqual(second_manager.proxies[-1].state, "ready")
                self.assertEqual(second_manager.leases, [])
            finally:
                handoff.close_proven_pre_t1()

        self.assertTrue(first_manager.leases[-1].closed)
        self.assertEqual(first_manager.leases[-1].close_count, 1)
        self.assertEqual(first_manager.leases[-1].invocation_count, 0)
        self.assertEqual(second_manager.close_count, 0)

    def test_handoff_is_not_claimable_until_operation_scope_revocation_finishes(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        revoke_entered = Event()
        allow_revoke = Event()
        original_revoke = PluginRuntimeOperationScope.revoke

        def blocking_revoke(scope: PluginRuntimeOperationScope) -> None:
            revoke_entered.set()
            if not allow_revoke.wait(2):
                raise RuntimeError("test did not release scope revocation")
            original_revoke(scope)

        with (
            _patched_supervisor(manager),
            _prepared_provider() as (catalog, preparation),
            ExitStack() as pre_claim,
        ):
            handoff = ComputerResourceOperationHandoff()
            pre_claim.callback(handoff.close_proven_pre_t1)
            failures: list[BaseException] = []

            def freeze() -> None:
                try:
                    catalog.freeze_prepared_resource(
                        preparation=preparation,
                        operation_id="00000000-0000-4000-8000-000000000122",
                        durable_quarantined_physical_resource_lock_ids=(),
                        handoff=handoff,
                    )
                except BaseException as exception:
                    failures.append(exception)

            with patch.object(
                PluginRuntimeOperationScope,
                "revoke",
                new=blocking_revoke,
            ):
                thread = Thread(target=freeze)
                thread.start()
                try:
                    self.assertTrue(revoke_entered.wait(2))
                    with self.assertRaises(MountedComputerResourcesUnavailable):
                        handoff.claim()
                finally:
                    allow_revoke.set()
                    thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(failures, [])
            pre_claim.pop_all()
            self.assertIsNone(handoff.claim())
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.close_proven_pre_t1()

        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertEqual(manager.proxies[-1].state, "closed")

    def test_handoff_publication_interruption_fences_and_never_claims_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_publish = ComputerResourceOperationHandoff._deposit_catalog_lease

        def publish_then_interrupt(
            handoff: ComputerResourceOperationHandoff,
            **arguments,
        ) -> None:
            original_publish(handoff, **arguments)
            raise KeyboardInterrupt("injected immediately after handoff publication")

        with _patched_supervisor(manager):
            catalog, preparation = self.enterContext(_prepared_provider())
            handoff = ComputerResourceOperationHandoff()
            with (
                patch.object(
                    ComputerResourceOperationHandoff,
                    "_deposit_catalog_lease",
                    new=publish_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000116",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=handoff,
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.claim()

        self.assertTrue(manager.leases[-1].closed)
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertGreaterEqual(manager.close_count, 1)

    def test_ordinary_exception_after_supervisor_freeze_return_fences_lost_lease(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_freeze = _FakeSupervisorProxy.freeze_for_operation

        def freeze_then_raise(
            proxy: _FakeSupervisorProxy,
            operation_id: str,
        ) -> None:
            original_freeze(proxy, operation_id)
            raise RuntimeError("injected after effectful freeze return")

        with _patched_supervisor(manager):
            catalog, preparation = self.enterContext(_prepared_provider())
            handoff = ComputerResourceOperationHandoff()
            with (
                patch.object(
                    _FakeSupervisorProxy,
                    "freeze_for_operation",
                    new=freeze_then_raise,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable),
            ):
                catalog.freeze_prepared_resource(
                    preparation=preparation,
                    operation_id="00000000-0000-4000-8000-000000000121",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=handoff,
                )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                handoff.claim()

        self.assertEqual(len(manager.leases), 1)
        self.assertEqual(manager.proxies[-1].state, "closed")
        with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
            manager.leases[-1].invoke()
        self.assertEqual(manager.leases[-1].invocation_count, 0)
        self.assertGreaterEqual(manager.fence_count, 1)

    def test_handoff_close_failure_fences_the_catalog(self) -> None:
        with _patched_supervisor() as manager:
            catalog, preparation = self.enterContext(_prepared_provider())
            handoff = _freeze_resource(
                catalog,
                preparation=preparation,
                operation_id="00000000-0000-4000-8000-000000000117",
            )
            manager.leases[-1].interrupt_close_once = True
            manager.interrupt_fence_once = True
            try:
                with self.assertRaises(MountedComputerResourcesUnavailable):
                    handoff.close_proven_pre_t1()
                self.assertEqual(manager.proxies[-1].state, "frozen")
            finally:
                handoff.close_proven_pre_t1()
            handoff.close_proven_pre_t1()

        self.assertEqual(manager.fence_count, 0)
        self.assertEqual(manager.close_count, 0)
        self.assertEqual(manager.proxies[-1].state, "closed")
        self.assertEqual(manager.leases[-1].close_count, 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)


if __name__ == "__main__":
    unittest.main()
