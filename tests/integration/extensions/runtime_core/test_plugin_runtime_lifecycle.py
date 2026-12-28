from __future__ import annotations

import asyncio
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult


def _ready_runtime(*hooks: tuple[str, str, Callable | None]) -> PluginRuntimeLoadingResult:
    from branespace.app.services.extensions.runtime import (
        APP_LIFECYCLE_READY_SIGNAL,
        AppLifecycleHookDescriptor,
        AppLifecycleHookHandlerReference,
        PluginRuntimeLoadingResult,
    )
    from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

    return PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=ActiveCapabilityRegistry(),
        app_lifecycle_hooks=tuple(
            AppLifecycleHookDescriptor(
                hook_id=hook_id,
                hook_plugin_id=plugin_id,
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
            )
            for plugin_id, hook_id, _ in hooks
        ),
        app_lifecycle_hook_handlers=tuple(
            AppLifecycleHookHandlerReference(
                hook_id=hook_id,
                hook_plugin_id=plugin_id,
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
                handler=handler,
            )
            for plugin_id, hook_id, handler in hooks
            if handler is not None
        ),
    )


class PluginRuntimeLoadingTests(unittest.TestCase):
    def _mount_startup(self, plugin_id, handler, *, source_roots=(), **options):
        from branespace.app.services.extensions.runtime import mount_plugin_runtime

        mounted = mount_plugin_runtime(
            home=Path("/fixture/.branespace"),
            loading_result=_ready_runtime((plugin_id, "startup", handler)),
            source_roots=source_roots,
            **options,
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        return mounted

    def test_mounted_plugin_runtime_concurrent_start_delivers_once(self) -> None:
        calls: list[str] = []

        async def on_ready(context) -> None:
            await asyncio.sleep(0)
            calls.append(context.hook_id)

        mounted = self._mount_startup("ai.branespace.fixture.startup", on_ready)

        async def start_concurrently():
            return await asyncio.gather(mounted.start(), mounted.start(), mounted.start())

        deliveries = asyncio.run(start_concurrently())

        self.assertTrue(all(delivery is deliveries[0] for delivery in deliveries))
        self.assertEqual(calls, ["startup"])
