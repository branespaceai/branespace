from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from threading import Barrier, Thread

from branespace.app.services.plugin_runtime import (
    PLUGIN_RUNTIME_OPERATION_SCOPE_UNAVAILABLE_REASON,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScopeUnavailable,
    mount_plugin_runtime,
)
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
