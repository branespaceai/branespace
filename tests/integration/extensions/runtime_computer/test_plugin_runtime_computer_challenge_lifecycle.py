from __future__ import annotations

import copy
import pickle
import unittest
from contextlib import ExitStack
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourceOperationHandoff,
    MountedComputerResourceCatalog,
    MountedComputerResourcesUnavailable,
)
from tests.support.computer.resources.mounts import (
    PLUGIN_ID,
    PROVIDER_ID,
    _challenge,
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _inspect,
    _mount,
    _patched_supervisor,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def _inspected_provider(self):
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        self.addCleanup(catalog.stop)
        (record,) = _inspect(catalog)
        return catalog, record

    def test_repeated_challenge_prepare_coexists_until_exact_loser_is_revoked(
        self,
    ) -> None:
        with _patched_supervisor() as manager:
            catalog, record = self._inspected_provider()
            first = _challenge(catalog, record)
            second = _challenge(catalog, record)
            self.assertEqual(object.__getattribute__(first, "_state"), "ready")
            self.assertEqual(object.__getattribute__(second, "_state"), "ready")
            catalog.revoke_prepared_resource_for_challenge(first)
            handoff = _freeze_resource(
                catalog,
                preparation=second,
                operation_id="00000000-0000-4000-8000-000000000132",
            )
            self.addCleanup(handoff.close_proven_pre_t1)

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)
        self.assertEqual(len(manager.leases), 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_challenge_prepare_concurrent_stop_during_worker_rebuild_fences_result(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        restart_started = Event()
        release_restart = Event()
        stop_started = Event()
        original_restart = manager.restart_readiness

        def blocking_restart(proxy):
            restart_started.set()
            if not release_restart.wait(timeout=2):
                raise AssertionError("test did not release supervisor rebuild")
            return original_restart(proxy)

        prepared: list[object] = []
        failures: list[BaseException] = []

        with _patched_supervisor(manager), ExitStack() as owner:
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            owner.callback(catalog.stop)
            (record,) = _inspect(catalog)
            manager.proxies[-1].alive = False

            def prepare() -> None:
                try:
                    prepared.append(_challenge(catalog, record))
                except BaseException as exception:
                    failures.append(exception)

            def stop() -> None:
                stop_started.set()
                catalog.stop()

            with patch.object(
                manager,
                "restart_readiness",
                side_effect=blocking_restart,
            ):
                prepare_thread = Thread(target=prepare)
                stop_thread = Thread(target=stop)
                prepare_thread.start()
                try:
                    self.assertTrue(restart_started.wait(timeout=2))
                    stop_thread.start()
                    owner.pop_all()
                    self.assertTrue(stop_started.wait(timeout=2))
                finally:
                    release_restart.set()
                    prepare_thread.join(timeout=2)
                    if stop_thread.ident is not None:
                        stop_thread.join(timeout=2)

            self.assertFalse(prepare_thread.is_alive())
            self.assertFalse(stop_thread.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(prepared), 1)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.freeze_prepared_resource(
                    preparation=prepared[0],  # type: ignore[arg-type]
                    operation_id="00000000-0000-4000-8000-000000000130",
                    durable_quarantined_physical_resource_lock_ids=(),
                    handoff=ComputerResourceOperationHandoff(),
                )

        self.assertEqual(manager.restart_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertEqual(manager.leases, [])

    def test_stop_interruption_still_detaches_and_closes_then_later_retries(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()

        def interrupt_preparation_invalidation(_catalog) -> None:
            raise KeyboardInterrupt

        with _patched_supervisor(manager):
            catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
            try:
                (record,) = _inspect(catalog)
                self.assertTrue(record.execution_ready)
                with (
                    patch.object(
                        MountedComputerResourceCatalog,
                        "_invalidate_all_preparations_locked",
                        new=interrupt_preparation_invalidation,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    catalog.stop()
                with self.assertRaises(MountedComputerResourcesUnavailable):
                    _inspect(catalog)
            finally:
                catalog.stop()

        self.assertEqual(manager.close_count, 2)
        self.assertEqual(manager.proxies[0].state, "closed")

    def test_catalog_representation_copy_and_pickle_do_not_expose_private_state(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))
        self.addCleanup(catalog.stop)

        self.assertEqual(repr(catalog), "<mounted computer resource catalog>")
        self.assertNotIn(PROVIDER_ID, repr(catalog))
        self.assertNotIn(PLUGIN_ID, repr(catalog))
        self.assertNotIn(catalog.host_generation_id, repr(catalog))
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with (
                self.subTest(operation=operation.__name__),
                self.assertRaises(TypeError),
            ):
                operation(catalog)


if __name__ == "__main__":
    unittest.main()
