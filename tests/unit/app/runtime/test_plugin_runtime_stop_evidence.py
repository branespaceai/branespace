from __future__ import annotations

import asyncio
import copy
import pickle
import tempfile
import threading
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.computer.close_evidence import (
    _ComputerProviderSupervisorManagerCloseEvidence,
)
from branespace.app.runtime.computer.proxy import (
    ComputerProviderSupervisorUnavailableError,
)
from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorManager,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    _require_mounted_plugin_runtime_stop_evidence,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
    PluginRuntimeOperationScopeUnavailable,
)

PRIVATE_PATH_CANARY = "PRIVATE_PLUGIN_RUNTIME_STOP_EVIDENCE_CANARY"


class _InterruptValuesOnce(dict[int, object]):
    def __init__(self) -> None:
        super().__init__()
        self.interrupted = False

    def values(self):
        if not self.interrupted:
            self.interrupted = True
            raise KeyboardInterrupt("injected supervisor close snapshot interruption")
        return super().values()


class PluginRuntimeStopEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def test_supervisor_snapshot_interruption_withholds_proof_then_retry_completes(
        self,
    ) -> None:
        manager = self._manager("supervisor-snapshot")
        controls = _InterruptValuesOnce()
        object.__setattr__(manager, "_inflight_launches", controls)

        self.assertIsNone(manager._close_with_evidence())

        self.assertTrue(controls.interrupted)
        self.assertIs(object.__getattribute__(manager, "_close_in_progress"), False)
        self.assertIsNone(object.__getattribute__(manager, "_close_owner_thread"))
        self.assertTrue(object.__getattribute__(manager, "_close_cycle_complete").is_set())
        self.assertIsNone(manager._claim_close_evidence())

        evidence = manager._close_with_evidence()

        self.assertIsNotNone(evidence)
        self.assertIs(manager._close_with_evidence(), evidence)
        manager._require_close_evidence(evidence)

    def test_supervisor_proof_rejects_wrong_manager_and_exact_type_forgery(
        self,
    ) -> None:
        first = self._manager("supervisor-first")
        second = self._manager("supervisor-second")
        first_evidence = first._close_with_evidence()
        second_evidence = second._close_with_evidence()
        self.assertIsNotNone(first_evidence)
        self.assertIsNotNone(second_evidence)

        with self.assertRaises(ComputerProviderSupervisorUnavailableError):
            second._require_close_evidence(first_evidence)

        forged = object.__new__(_ComputerProviderSupervisorManagerCloseEvidence)
        object.__setattr__(
            forged,
            "_manager_seal",
            object.__getattribute__(first, "_close_seal"),
        )
        with self.assertRaises(ComputerProviderSupervisorUnavailableError):
            first._require_close_evidence(forged)

    def test_supervisor_return_loss_replays_alias_without_second_close_cycle(
        self,
    ) -> None:
        manager = self._manager("supervisor-return-loss")
        exact_run_close_cycle = ComputerProviderSupervisorManager._run_close_cycle
        close_cycle_calls = 0
        lost: list[object] = []

        def counted_close_cycle(
            candidate: ComputerProviderSupervisorManager,
            *,
            controls: tuple[object, ...],
            proxies: tuple[object, ...],
            aggregate_deadline: float,
        ) -> bool:
            nonlocal close_cycle_calls
            close_cycle_calls += 1
            return exact_run_close_cycle(
                candidate,
                controls=controls,
                proxies=proxies,
                aggregate_deadline=aggregate_deadline,
            )

        def lose_return() -> None:
            lost.append(manager._close_with_evidence())
            raise KeyboardInterrupt("injected close-evidence return loss")

        with patch.object(
            ComputerProviderSupervisorManager,
            "_run_close_cycle",
            new=counted_close_cycle,
        ):
            with self.assertRaises(KeyboardInterrupt):
                lose_return()
            replayed = manager._close_with_evidence()

        self.assertEqual(len(lost), 1)
        self.assertIsNotNone(lost[0])
        self.assertIs(replayed, lost[0])
        self.assertEqual(close_cycle_calls, 1)
        manager._require_close_evidence(replayed)

    def test_supervisor_public_close_remains_none_and_idempotent(self) -> None:
        manager = self._manager("supervisor-public-close")

        self.assertIsNone(manager.close())
        evidence = manager._claim_close_evidence()
        self.assertIsNotNone(evidence)
        self.assertIsNone(manager.close())
        self.assertIs(manager._claim_close_evidence(), evidence)

    def test_supervisor_partial_finalization_is_rearmed_before_completion_replay(
        self,
    ) -> None:
        for in_progress in (True, False):
            with self.subTest(in_progress=in_progress):
                manager = self._manager(f"supervisor-finalize-{in_progress}")
                object.__setattr__(manager, "_closed", True)
                object.__getattribute__(manager, "_close_complete").set()
                object.__getattribute__(manager, "_close_cycle_complete").clear()
                object.__setattr__(manager, "_close_in_progress", in_progress)
                object.__setattr__(manager, "_close_owner_thread", threading.current_thread())

                evidence = manager._close_with_evidence()

                self.assertIsNotNone(evidence)
                manager._require_close_evidence(evidence)
                self.assertFalse(object.__getattribute__(manager, "_close_in_progress"))
                self.assertIsNone(object.__getattribute__(manager, "_close_owner_thread"))
                self.assertTrue(object.__getattribute__(manager, "_close_cycle_complete").is_set())

    def test_registry_extra_scope_release_return_gap_is_retried_before_proof(
        self,
    ) -> None:
        exact_release = PluginRuntimeOperationScopeRegistry._release
        extra: PluginRuntimeOperationScope | None = None
        extra_release_calls = 0

        def release_then_interrupt(
            registry: PluginRuntimeOperationScopeRegistry,
            scope: PluginRuntimeOperationScope,
        ) -> None:
            nonlocal extra_release_calls
            exact_release(registry, scope)
            if scope is extra:
                extra_release_calls += 1
                if extra_release_calls == 1:
                    raise KeyboardInterrupt("injected scope-release return gap")

        with patch.object(
            PluginRuntimeOperationScopeRegistry,
            "_release",
            new=release_then_interrupt,
        ):
            registry = PluginRuntimeOperationScopeRegistry()
            expected = registry.open_scope()
            extra = registry.open_scope()

            with self.assertRaises(KeyboardInterrupt):
                registry._stop_with_evidence(
                    expected_inactive_scope=expected,
                )

            self.assertFalse(extra.active)
            self.assertIsNotNone(object.__getattribute__(extra, "_release"))
            self.assertFalse(object.__getattribute__(registry, "_stopped").is_set())
            self.assertIsNone(object.__getattribute__(registry, "_stop_evidence"))

            evidence = registry._stop_with_evidence(
                expected_inactive_scope=expected,
            )

            self.assertIsNone(object.__getattribute__(extra, "_release"))
            self.assertEqual(extra_release_calls, 2)
            self.assertIs(
                registry._stop_with_evidence(
                    expected_inactive_scope=expected,
                ),
                evidence,
            )
            registry._require_stop_evidence(
                evidence,
                expected_inactive_scope=expected,
            )

    def test_registry_stop_waits_for_concurrent_extra_scope_work(self) -> None:
        registry = PluginRuntimeOperationScopeRegistry()
        expected = registry.open_scope()
        extra = registry.open_scope()
        work_entered = threading.Event()
        release_work = threading.Event()
        extra_revoke_entered = threading.Event()
        work_done = threading.Event()
        stop_done = threading.Event()
        errors: list[BaseException] = []
        evidence: list[object] = []
        exact_revoke = PluginRuntimeOperationScope.revoke

        def observed_revoke(scope: PluginRuntimeOperationScope) -> None:
            if scope is extra:
                extra_revoke_entered.set()
            exact_revoke(scope)

        def run_work() -> None:
            try:
                extra._run_while_active(lambda: work_entered.set() or release_work.wait(2))
            except BaseException as exception:
                errors.append(exception)
            finally:
                work_done.set()

        def stop_registry() -> None:
            try:
                evidence.append(
                    registry._stop_with_evidence(
                        expected_inactive_scope=expected,
                    )
                )
            except BaseException as exception:
                errors.append(exception)
            finally:
                stop_done.set()

        worker = threading.Thread(target=run_work, daemon=True)
        stopper = threading.Thread(target=stop_registry, daemon=True)
        try:
            with patch.object(
                PluginRuntimeOperationScope,
                "revoke",
                new=observed_revoke,
            ):
                worker.start()
                self.assertTrue(work_entered.wait(1))
                stopper.start()
                self.assertTrue(extra_revoke_entered.wait(1))
                self.assertFalse(stop_done.is_set())
                with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                    registry.open_scope()
                release_work.set()
                self.assertTrue(work_done.wait(2))
                self.assertTrue(stop_done.wait(2))
        finally:
            release_work.set()
            worker.join(2)
            stopper.join(2)

        self.assertFalse(worker.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(evidence), 1)
        self.assertFalse(extra.active)
        registry._require_stop_evidence(
            evidence[0],
            expected_inactive_scope=expected,
        )

    def test_registry_concurrent_stop_replays_one_exact_proof_alias(self) -> None:
        registry = PluginRuntimeOperationScopeRegistry()
        expected = registry.open_scope()
        exact_stop = PluginRuntimeOperationScopeRegistry.stop
        stop_barrier = threading.Barrier(2)
        start_barrier = threading.Barrier(3)
        outcomes: list[object] = []
        errors: list[BaseException] = []

        def synchronized_stop(candidate: PluginRuntimeOperationScopeRegistry) -> None:
            exact_stop(candidate)
            if candidate is registry:
                stop_barrier.wait(2)

        def stop_registry() -> None:
            try:
                start_barrier.wait(2)
                outcomes.append(
                    registry._stop_with_evidence(
                        expected_inactive_scope=expected,
                    )
                )
            except BaseException as exception:
                errors.append(exception)

        workers = tuple(threading.Thread(target=stop_registry, daemon=True) for _ in range(2))
        try:
            with patch.object(
                PluginRuntimeOperationScopeRegistry,
                "stop",
                new=synchronized_stop,
            ):
                for worker in workers:
                    worker.start()
                start_barrier.wait(2)
                for worker in workers:
                    worker.join(2)
        finally:
            for worker in workers:
                worker.join(2)

        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(errors, [])
        self.assertEqual(len(outcomes), 2)
        self.assertIs(outcomes[0], outcomes[1])
        registry._require_stop_evidence(
            outcomes[0],
            expected_inactive_scope=expected,
        )

    def test_registry_proof_is_withheld_from_reentrant_scope_callback(self) -> None:
        registry = PluginRuntimeOperationScopeRegistry()
        expected = registry.open_scope()
        callback_events: list[str] = []

        def attempt_reentrant_stop() -> None:
            callback_events.append("before")
            with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                registry._stop_with_evidence(
                    expected_inactive_scope=expected,
                )
            self.assertTrue(expected.active)
            self.assertIsNone(object.__getattribute__(registry, "_stop_evidence"))
            callback_events.append("after")

        expected._run_while_active(attempt_reentrant_stop)

        self.assertEqual(callback_events, ["before", "after"])
        self.assertEqual(object.__getattribute__(expected, "_callback_depth"), 0)
        self.assertIsNone(object.__getattribute__(expected, "_callback_owner_thread"))
        evidence = registry._stop_with_evidence(
            expected_inactive_scope=expected,
        )
        registry._require_stop_evidence(
            evidence,
            expected_inactive_scope=expected,
        )

    def test_mounted_runtime_stops_bound_original_registry_after_field_swap(
        self,
    ) -> None:
        runtime = self._runtime("runtime-registry-swap")
        binding = runtime._open_stop_binding()
        original_registry = object.__getattribute__(
            binding,
            "_operation_scope_registry",
        )
        replacement_registry = PluginRuntimeOperationScopeRegistry()
        object.__setattr__(
            runtime,
            "_operation_scope_registry",
            replacement_registry,
        )

        evidence = asyncio.run(runtime._stop_with_evidence(binding=binding))

        self.assertIsNotNone(evidence)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            original_registry.open_scope()
        replacement_scope = replacement_registry.open_scope()
        self.assertTrue(replacement_scope.active)
        replacement_scope.revoke()
        _require_mounted_plugin_runtime_stop_evidence(
            mounted_runtime=runtime,
            binding=binding,
            evidence=evidence,
        )

    def test_mounted_runtime_public_stop_remains_none_and_idempotent(self) -> None:
        runtime = self._runtime("runtime-public-stop")
        scope = runtime.open_operation_scope()

        self.assertIsNone(asyncio.run(runtime.stop()))
        self.assertFalse(scope.active)
        self.assertIsNone(asyncio.run(runtime.stop()))

    def test_catalog_incomplete_manager_close_withholds_proof_until_retry(
        self,
    ) -> None:
        runtime = self._runtime("catalog-incomplete-manager")
        binding = runtime._open_stop_binding()
        catalog = object.__getattribute__(binding, "_catalog")
        stop_owner = object.__getattribute__(binding, "_catalog_stop_owner")
        manager = object.__getattribute__(stop_owner, "_supervisor_manager")

        with patch.object(
            ComputerProviderSupervisorManager,
            "_run_close_cycle",
            autospec=True,
            side_effect=(False, True),
        ) as close_cycle:
            self.assertIsNone(catalog._stop_with_evidence(stop_owner=stop_owner))
            self.assertIsNone(object.__getattribute__(stop_owner, "_evidence"))
            self.assertIsNone(manager._claim_close_evidence())

            evidence = catalog._stop_with_evidence(stop_owner=stop_owner)

            self.assertIsNotNone(evidence)
            self.assertIs(
                catalog._stop_with_evidence(stop_owner=stop_owner),
                evidence,
            )
            self.assertEqual(close_cycle.call_count, 2)

        catalog._require_stop_evidence(
            stop_owner=stop_owner,
            evidence=evidence,
        )

    def test_catalog_concurrent_stop_replays_one_exact_proof_alias(self) -> None:
        runtime = self._runtime("catalog-concurrent-stop")
        binding = runtime._open_stop_binding()
        catalog = object.__getattribute__(binding, "_catalog")
        stop_owner = object.__getattribute__(binding, "_catalog_stop_owner")
        manager = object.__getattribute__(stop_owner, "_supervisor_manager")
        exact_claim = ComputerProviderSupervisorManager._claim_close_evidence
        claim_barrier = threading.Barrier(2)
        start_barrier = threading.Barrier(3)
        outcomes: list[object] = []
        errors: list[BaseException] = []

        def synchronized_claim(
            candidate: ComputerProviderSupervisorManager,
        ) -> object:
            if candidate is manager:
                claim_barrier.wait(2)
            return exact_claim(candidate)

        def stop_catalog() -> None:
            try:
                start_barrier.wait(2)
                outcomes.append(catalog._stop_with_evidence(stop_owner=stop_owner))
            except BaseException as exception:
                errors.append(exception)

        workers = tuple(threading.Thread(target=stop_catalog, daemon=True) for _ in range(2))
        try:
            with patch.object(
                ComputerProviderSupervisorManager,
                "_claim_close_evidence",
                new=synchronized_claim,
            ):
                for worker in workers:
                    worker.start()
                start_barrier.wait(2)
                for worker in workers:
                    worker.join(2)
        finally:
            for worker in workers:
                worker.join(2)

        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(errors, [])
        self.assertEqual(len(outcomes), 2)
        self.assertIsNotNone(outcomes[0])
        self.assertIs(outcomes[0], outcomes[1])
        catalog._require_stop_evidence(
            stop_owner=stop_owner,
            evidence=outcomes[0],
        )

    def test_lower_completion_proofs_are_noncopyable_and_redacted(self) -> None:
        runtime = self._runtime(PRIVATE_PATH_CANARY)
        binding = runtime._open_stop_binding()
        runtime_evidence = asyncio.run(runtime._stop_with_evidence(binding=binding))
        self.assertIsNotNone(runtime_evidence)
        receipt = object.__getattribute__(runtime, "_stop_receipt")
        self.assertIsNotNone(receipt)
        stop_owner = object.__getattribute__(binding, "_catalog_stop_owner")
        manager_evidence = object.__getattribute__(stop_owner, "_manager_evidence")
        self.assertIsNotNone(manager_evidence)
        values = (
            binding,
            stop_owner,
            manager_evidence,
            receipt[1],
            receipt[2],
            runtime_evidence,
        )

        for value in values:
            with self.subTest(value=type(value).__name__):
                rendered = repr(value)
                self.assertNotIn(PRIVATE_PATH_CANARY, rendered)
                self.assertNotIn(str(self.root), rendered)
                with self.assertRaises(TypeError):
                    copy.copy(value)
                with self.assertRaises(TypeError):
                    copy.deepcopy(value)
                with self.assertRaises(TypeError):
                    pickle.dumps(value)

    def _manager(self, name: str) -> ComputerProviderSupervisorManager:
        app_home = (self.root / name).resolve()
        app_home.mkdir(parents=True, exist_ok=True)
        manager = ComputerProviderSupervisorManager(app_home=app_home)
        self.addCleanup(manager.close)
        return manager

    def _runtime(self, name: str) -> MountedPluginRuntime:
        app_home = (self.root / name).resolve()
        app_home.mkdir(parents=True, exist_ok=True)
        runtime = mount_plugin_runtime(
            home=app_home,
            loading_result=PluginRuntimeLoadingResult.empty(),
            source_roots=(),
        )
        self.addCleanup(self._stop_runtime, runtime)
        return runtime

    @staticmethod
    def _stop_runtime(runtime: MountedPluginRuntime) -> None:
        with suppress(BaseException):
            asyncio.run(runtime.stop())


if __name__ == "__main__":
    unittest.main()
