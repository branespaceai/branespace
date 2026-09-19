from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from threading import Barrier, Event, Thread
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScopeUnavailable,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.computer import computer_mount_state
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry


class MountedPluginRuntimeScopeTests(unittest.TestCase):
    def test_operation_scope_context_is_active_only_inside_host_lifetime(self) -> None:
        mounted = mounted_runtime()

        with mounted.open_operation_scope() as scope:
            self.assertTrue(scope.active)
            scope.ensure_active()

        self.assertFalse(scope.active)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable) as raised:
            scope.ensure_active()
        self.assertEqual(str(raised.exception), PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON)

        replacement = mounted.open_operation_scope()
        self.assertTrue(replacement.active)
        replacement.revoke()
        replacement.revoke()
        self.assertFalse(replacement.active)

    def test_stop_is_idempotent_revokes_active_scopes_and_prevents_new_scopes(
        self,
    ) -> None:
        mounted = mounted_runtime()
        first = mounted.open_operation_scope()
        second = mounted.open_operation_scope()

        asyncio.run(mounted.stop())
        asyncio.run(mounted.stop())

        self.assertFalse(first.active)
        self.assertFalse(second.active)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable) as raised:
            mounted.open_operation_scope()
        self.assertEqual(str(raised.exception), PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON)

    def test_stop_fences_operation_admission_before_computer_catalog_teardown(self) -> None:
        mounted = mounted_runtime()
        catalog_type = type(mounted.computer_resources)
        registry_type = type(mounted._operation_scope_registry)
        original_catalog_stop = catalog_type.stop
        original_registry_stop = registry_type.stop
        order: list[str] = []

        def stop_catalog(catalog) -> None:
            order.append("catalog_enter")
            original_catalog_stop(catalog)
            order.append("catalog_exit")

        def stop_registry(registry) -> None:
            order.append("registry_enter")
            original_registry_stop(registry)
            order.append("registry_exit")

        with (
            patch.object(catalog_type, "stop", new=stop_catalog),
            patch.object(registry_type, "stop", new=stop_registry),
        ):
            asyncio.run(mounted.stop())

        self.assertEqual(
            order,
            ["registry_enter", "registry_exit", "catalog_enter", "catalog_exit"],
        )

    def test_stop_transition_rejects_work_before_each_scope_is_revoked(self) -> None:
        mounted = mounted_runtime()
        scope = mounted.open_operation_scope()
        scope_type = type(scope)
        original_revoke = scope_type.revoke
        revoke_entered = Event()
        allow_revoke = Event()
        stopped = Event()
        calls: list[str] = []
        errors: list[BaseException] = []

        def delayed_revoke(candidate) -> None:
            revoke_entered.set()
            if not allow_revoke.wait(2):
                raise RuntimeError("test scope revoke timed out")
            original_revoke(candidate)

        def stop_runtime() -> None:
            try:
                asyncio.run(mounted.stop())
                stopped.set()
            except BaseException as exc:
                errors.append(exc)

        try:
            with patch.object(scope_type, "revoke", new=delayed_revoke):
                stopper = Thread(target=stop_runtime)
                stopper.start()
                self.assertTrue(revoke_entered.wait(1))
                with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                    scope._run_while_active(lambda: calls.append("called"))
                self.assertEqual(calls, [])
                self.assertFalse(stopped.is_set())
                allow_revoke.set()
                stopper.join(2)
        finally:
            allow_revoke.set()

        self.assertFalse(stopper.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(stopped.is_set())
        self.assertFalse(scope.active)

    def test_host_work_runs_only_while_the_scope_is_active(self) -> None:
        mounted = mounted_runtime()
        scope = mounted.open_operation_scope()
        calls: list[str] = []

        result = scope._run_while_active(lambda: calls.append("called") or "result")

        self.assertEqual(result, "result")
        self.assertEqual(calls, ["called"])
        scope.revoke()
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            scope._run_while_active(lambda: calls.append("called again"))
        self.assertEqual(calls, ["called"])

    def test_concurrent_scope_open_and_stop_cannot_leave_an_active_scope(self) -> None:
        mounted = mounted_runtime()
        barrier = Barrier(2)
        opened = []
        unavailable = []

        def open_scope() -> None:
            barrier.wait()
            try:
                opened.append(mounted.open_operation_scope())
            except PluginRuntimeOperationScopeUnavailable as error:
                unavailable.append(error)

        worker = Thread(target=open_scope)
        worker.start()
        barrier.wait()
        asyncio.run(mounted.stop())
        worker.join()

        self.assertEqual(len(opened) + len(unavailable), 1)
        self.assertTrue(all(not scope.active for scope in opened))
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            mounted.open_operation_scope()

    def test_computer_catalog_is_fenced_by_the_same_runtime_stop(self) -> None:
        mounted = mounted_runtime()

        self.assertEqual(
            mounted.computer_resources.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            ),
            (),
        )
        asyncio.run(mounted.stop())

        with self.assertRaises(PluginRuntimeOperationScopeUnavailable) as raised:
            mounted.computer_resources.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            )
        self.assertEqual(str(raised.exception), PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON)

    def test_stop_waits_for_active_host_work_before_computer_catalog_teardown(self) -> None:
        mounted = mounted_runtime()
        scope = mounted.open_operation_scope()
        catalog_type = type(mounted.computer_resources)
        original_catalog_stop = catalog_type.stop
        entered = Event()
        release = Event()
        catalog_entered = Event()
        stopped = Event()
        errors: list[BaseException] = []

        def stop_catalog(catalog) -> None:
            catalog_entered.set()
            original_catalog_stop(catalog)

        def guarded_work() -> None:
            try:
                scope._run_while_active(lambda: entered.set() or release.wait(5) or None)
            except BaseException as exc:
                errors.append(exc)

        def stop_runtime() -> None:
            try:
                asyncio.run(mounted.stop())
                stopped.set()
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=guarded_work)
        worker.start()
        self.assertTrue(entered.wait(2))
        stopper = Thread(target=stop_runtime)
        try:
            with patch.object(catalog_type, "stop", new=stop_catalog):
                stopper.start()
                self.assertFalse(stopped.wait(0.05))
                self.assertFalse(catalog_entered.is_set())
                with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
                    mounted.open_operation_scope()
                release.set()
                worker.join(2)
                stopper.join(2)
        finally:
            release.set()

        self.assertFalse(worker.is_alive())
        self.assertFalse(stopper.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(stopped.is_set())
        self.assertTrue(catalog_entered.is_set())
        self.assertFalse(scope.active)
        with self.assertRaises(PluginRuntimeOperationScopeUnavailable):
            mounted.computer_resources.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            )

    def test_concurrent_first_computer_inspection_materializes_once(self) -> None:
        mounted = mounted_runtime()
        barrier = Barrier(9)
        entered = Event()
        release = Event()
        calls: list[str] = []
        results: list[tuple[object, ...]] = []
        errors: list[BaseException] = []

        def materialize(**_kwargs: object) -> dict[str, object]:
            calls.append("called")
            entered.set()
            release.wait(5)
            return {}

        def inspect_catalog() -> None:
            barrier.wait()
            try:
                results.append(
                    mounted.computer_resources.inspection_records(
                        durable_quarantined_physical_resource_lock_ids=()
                    )
                )
            except BaseException as exc:
                errors.append(exc)

        workers = tuple(Thread(target=inspect_catalog) for _ in range(8))
        with patch.object(
            computer_mount_state,
            "_materialize_initial_resources",
            side_effect=materialize,
        ):
            for worker in workers:
                worker.start()
            barrier.wait()
            self.assertTrue(entered.wait(2))
            release.set()
            for worker in workers:
                worker.join(2)

        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(errors, [])
        self.assertEqual(calls, ["called"])
        self.assertEqual(results, [()] * 8)


def mounted_runtime():
    return mount_plugin_runtime(
        home=Path("/fixture/.branespace"),
        loading_result=PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
        ),
        source_roots=(),
    )


if __name__ == "__main__":
    unittest.main()
