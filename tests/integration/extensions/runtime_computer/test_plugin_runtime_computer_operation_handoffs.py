from __future__ import annotations

import unittest
from contextlib import ExitStack, contextmanager
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
)
from tests.support.computer.resources.mounts import (
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _inspect,
    _mount,
    _patched_supervisor,
    _prepare,
    _valid_resolver,
)


@contextmanager
def _prepared_provider():
    catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
    try:
        (record,) = _inspect(catalog)
        yield catalog, _prepare(catalog, record)
    finally:
        catalog.stop()


class MountedComputerResourceCatalogTests(unittest.TestCase):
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
