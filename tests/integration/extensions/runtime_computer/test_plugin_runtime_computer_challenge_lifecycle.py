from __future__ import annotations

import copy
import pickle
import unittest
from dataclasses import replace
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
    ComputerResourceOperationHandoff,
    MountedComputerResourceCatalog,
    MountedComputerResourceIdentityDrift,
    MountedComputerResourceIdentityDriftCode,
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from tests.support.computer.resources.mounts import (
    HOST_GENERATION_TWO,
    PLUGIN_ID,
    PROVIDER_ID,
    RESOURCE_REFERENCE_ONE,
    _declaration,
    _facet,
    _FakeSupervisorManager,
    _freeze_resource,
    _identity,
    _inspect,
    _mount,
    _patched_host_facts,
    _synthetic_identity,
    _valid_resolver,
)


class MountedComputerResourceCatalogTests(unittest.TestCase):
    def test_challenge_prepare_registration_is_compatible_with_exact_execution(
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
            challenge_preparation = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            profile = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
                profile_only=True,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(catalog, preparation=profile, operation_id=RESOURCE_REFERENCE_ONE)
            execution_preparation = catalog.prepare_resource(
                resource_reference=record.descriptor.resource_reference,
                identity=_identity(
                    catalog,
                    record.descriptor.resource_reference,
                ),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            self.assertEqual(
                object.__getattribute__(challenge_preparation, "_state"),
                "ready",
            )
            handoff = _freeze_resource(
                catalog,
                preparation=execution_preparation,
                operation_id="00000000-0000-4000-8000-000000000129",
            )
            self.assertEqual(
                object.__getattribute__(challenge_preparation, "_state"),
                "invalidated",
            )
            with catalog._lock:
                self.assertIs(
                    catalog._require_live_preparation_locked(profile).binding, profile.binding
                )
            self.assertIsNone(profile._proxy)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _freeze_resource(catalog, preparation=profile, operation_id=RESOURCE_REFERENCE_ONE)
            catalog.retain_process_local_quarantine(profile)
            with catalog._lock, self.assertRaises(MountedComputerResourcesUnavailable):
                catalog._require_live_preparation_locked(profile)
            catalog.revoke_prepared_resource_for_challenge(profile)

        self.assertIsInstance(handoff, ComputerResourceOperationHandoff)
        self.assertEqual(len(manager.leases), 1)
        self.assertEqual(manager.leases[-1].invocation_count, 0)

    def test_repeated_challenge_prepare_coexists_until_exact_loser_is_revoked(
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
            first = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            second = catalog.prepare_resource_for_challenge(
                resource_reference=record.descriptor.resource_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            )
            self.assertEqual(object.__getattribute__(first, "_state"), "ready")
            self.assertEqual(object.__getattribute__(second, "_state"), "ready")
            catalog.revoke_prepared_resource_for_challenge(first)
            handoff = _freeze_resource(
                catalog,
                preparation=second,
                operation_id="00000000-0000-4000-8000-000000000132",
            )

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

            def prepare() -> None:
                try:
                    prepared.append(
                        catalog.prepare_resource_for_challenge(
                            resource_reference=(record.descriptor.resource_reference),
                            durable_quarantined_physical_resource_lock_ids=(),
                        )
                    )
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
                prepare_thread.start()
                self.assertTrue(restart_started.wait(timeout=2))
                stop_thread = Thread(target=stop)
                stop_thread.start()
                self.assertTrue(stop_started.wait(timeout=2))
                release_restart.set()
                prepare_thread.join(timeout=2)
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

    def test_challenge_prepare_base_exception_after_registration_fences_publication(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()
        original_replace = MountedComputerResourceCatalog._replace_preparation_locked

        def replace_then_interrupt(
            catalog: MountedComputerResourceCatalog,
            preparation,
        ) -> None:
            original_replace(catalog, preparation)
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
            with (
                patch.object(
                    MountedComputerResourceCatalog,
                    "_replace_preparation_locked",
                    new=replace_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable) as interrupted,
            ):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(interrupted.exception),
                MountedComputerResourcesUnavailable,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertGreaterEqual(manager.close_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertEqual(manager.leases, [])

    def test_challenge_prepare_scope_base_exception_after_work_fences_publication(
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
            with (
                patch.object(
                    PluginRuntimeOperationScope,
                    "_run_while_active",
                    new=run_then_interrupt,
                ),
                self.assertRaises(MountedComputerResourcesUnavailable) as interrupted,
            ):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            self.assertIs(
                type(interrupted.exception),
                MountedComputerResourcesUnavailable,
            )
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource_for_challenge(
                    resource_reference=record.descriptor.resource_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertGreaterEqual(manager.close_count, 1)
        self.assertTrue(all(proxy.state == "closed" for proxy in manager.proxies))
        self.assertEqual(manager.leases, [])

    def test_preparation_identity_drift_is_classified_in_normative_order(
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
            baseline = _identity(catalog, record.descriptor.resource_reference)
            cases = (
                (
                    replace(
                        baseline,
                        host_generation_id=str(HOST_GENERATION_TWO),
                        binding_digest="sha256:" + "4" * 64,
                        policy_digest="sha256:" + "5" * 64,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.GENERATION_CHANGED,
                ),
                (
                    replace(
                        baseline,
                        binding_digest="sha256:" + "4" * 64,
                        policy_digest="sha256:" + "5" * 64,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.BINDING_CHANGED,
                ),
                (
                    replace(
                        baseline,
                        policy_digest="sha256:" + "5" * 64,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.POLICY_CHANGED,
                ),
                (
                    replace(
                        baseline,
                        limits_digest="sha256:" + "6" * 64,
                    ),
                    MountedComputerResourceIdentityDriftCode.LIMITS_CHANGED,
                ),
            )
            for identity, expected_code in cases:
                with (
                    self.subTest(expected_code=expected_code),
                    self.assertRaises(MountedComputerResourceIdentityDrift) as raised,
                ):
                    catalog.prepare_resource(
                        resource_reference=record.descriptor.resource_reference,
                        identity=identity,
                        durable_quarantined_physical_resource_lock_ids=(),
                    )
                self.assertIs(raised.exception.code, expected_code)
                self.assertEqual(
                    str(raised.exception),
                    MOUNTED_COMPUTER_RESOURCES_UNAVAILABLE_REASON,
                )
                self.assertEqual(
                    repr(raised.exception),
                    "<mounted computer resource identity drift>",
                )
                with self.assertRaises(AttributeError):
                    raised.exception.code = expected_code  # type: ignore[misc]

        self.assertEqual(manager.launch_count, 1)
        self.assertEqual(manager.restart_count, 0)

    def test_stop_is_idempotent_and_prevents_listing_and_prepare(self) -> None:
        calls = 0

        def resolver() -> ComputerResourceDescriptorDeclaration:
            nonlocal calls
            calls += 1
            return _declaration()

        catalog = _mount((_facet(resolver=resolver),))
        catalog.stop()
        catalog.stop()

        with patch(
            "branespace.app.services.extensions.runtime.computer.computer_mount_state."
            "resolve_local_computer_host_facts"
        ) as host_facts:
            with self.assertRaises(MountedComputerResourcesUnavailable):
                _inspect(catalog)
            with self.assertRaises(MountedComputerResourcesUnavailable):
                catalog.prepare_resource(
                    resource_reference=str(RESOURCE_REFERENCE_ONE),
                    identity=_synthetic_identity(catalog),
                    durable_quarantined_physical_resource_lock_ids=(),
                )

        self.assertEqual(calls, 0)
        host_facts.assert_not_called()

    def test_stop_interruption_still_detaches_and_closes_then_later_retries(
        self,
    ) -> None:
        manager = _FakeSupervisorManager()

        def interrupt_preparation_invalidation(_catalog) -> None:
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
            catalog.stop()

        self.assertEqual(manager.close_count, 2)
        self.assertEqual(manager.proxies[0].state, "closed")

    def test_catalog_representation_copy_and_pickle_do_not_expose_private_state(self) -> None:
        catalog = _mount((_facet(resolver=_valid_resolver, with_handler=True),))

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
