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

from branespace.app.runtime.computer.supervisor import (
    ComputerProviderSupervisorManager,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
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
