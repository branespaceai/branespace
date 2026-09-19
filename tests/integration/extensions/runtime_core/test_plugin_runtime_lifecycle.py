from __future__ import annotations

import asyncio
import unittest
from pathlib import Path


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_mount_plugin_runtime_exposes_descriptor_only_inspection_and_preserves_handlers(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[tuple[str, str, str]] = []

        async def on_ready(context) -> None:
            calls.append((context.hook_plugin_id, context.hook_id, context.signal_name))

        loading_result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=on_ready,
                ),
            ),
        )

        mounted = mount_plugin_runtime(
            home=Path("/fixture/.branespace"),
            loading_result=loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        inspection = mounted.runtime_inspection
        self.assertEqual(calls, [])
        self.assertEqual(inspection.source_roots, (Path("/fixture/plugins"),))
        self.assertFalse(hasattr(mounted, "app_home"))
        self.assertFalse(hasattr(mounted, "source_roots"))
        self.assertNotIn("/fixture/.branespace", repr(mounted))
        self.assertEqual(inspection.app_lifecycle_hook_count, 1)
        self.assertEqual(
            inspection.app_lifecycle_hooks[0].hook_plugin_id,
            "ai.branespace.fixture.startup",
        )
        self.assertFalse(hasattr(inspection.app_lifecycle_hooks[0], "handler"))

        delivery = asyncio.run(mounted.start())

        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(
            calls,
            [("ai.branespace.fixture.startup", "startup", APP_LIFECYCLE_READY_SIGNAL)],
        )

    def test_mounted_runtime_passes_observation_recorder_to_lifecycle_handlers(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        class RecordingObservationRecorder:
            def __init__(self) -> None:
                self.calls = []

            def record_observation(
                self,
                *,
                plugin_id,
                hook_id,
                signal_name,
                kind,
                data,
            ):
                self.calls.append((plugin_id, hook_id, signal_name, kind, data))
                return "recorded"

        recorder = RecordingObservationRecorder()

        async def on_ready(context) -> None:
            self.assertEqual(
                context.record_observation(kind="ready"),
                "recorded",
            )

        mounted = mount_plugin_runtime(
            home=Path("/fixture/.branespace"),
            loading_result=PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=ActiveCapabilityRegistry(),
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.observer",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    ),
                ),
                app_lifecycle_hook_handlers=(
                    AppLifecycleHookHandlerReference(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.observer",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                        handler=on_ready,
                    ),
                ),
            ),
            source_roots=(),
            observation_recorder=recorder,
        )

        delivery = asyncio.run(mounted.start())

        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(
            recorder.calls,
            [
                (
                    "ai.branespace.fixture.observer",
                    "startup",
                    APP_LIFECYCLE_READY_SIGNAL,
                    "ready",
                    {},
                )
            ],
        )

    def test_mounted_plugin_runtime_start_is_idempotent(self) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        async def on_ready(context) -> None:
            calls.append(context.hook_id)

        mounted = mount_plugin_runtime(
            home=Path("/fixture/.branespace"),
            loading_result=PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=ActiveCapabilityRegistry(),
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.startup",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    ),
                ),
                app_lifecycle_hook_handlers=(
                    AppLifecycleHookHandlerReference(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.startup",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                        handler=on_ready,
                    ),
                ),
            ),
            source_roots=(),
        )

        async def start_twice():
            return await mounted.start(), await mounted.start()

        first_delivery, second_delivery = asyncio.run(start_twice())

        self.assertIs(first_delivery, second_delivery)
        self.assertTrue(mounted.started)
        self.assertEqual(calls, ["startup"])
        self.assertIs(mounted.app_lifecycle_ready_delivery, first_delivery)

    def test_mounted_plugin_runtime_concurrent_start_delivers_once(self) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        async def on_ready(context) -> None:
            await asyncio.sleep(0)
            calls.append(context.hook_id)

        mounted = mount_plugin_runtime(
            home=Path("/fixture/.branespace"),
            loading_result=PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=ActiveCapabilityRegistry(),
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.startup",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    ),
                ),
                app_lifecycle_hook_handlers=(
                    AppLifecycleHookHandlerReference(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.startup",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                        handler=on_ready,
                    ),
                ),
            ),
            source_roots=(),
        )

        async def start_concurrently():
            return await asyncio.gather(mounted.start(), mounted.start(), mounted.start())

        deliveries = asyncio.run(start_concurrently())

        self.assertTrue(all(delivery is deliveries[0] for delivery in deliveries))
        self.assertEqual(calls, ["startup"])

    def test_deliver_app_lifecycle_ready_sorts_hooks_and_reports_skipped_descriptors(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDeliveryState,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            deliver_app_lifecycle_ready,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[tuple[str, str, str]] = []

        async def second(context) -> None:
            calls.append((context.hook_plugin_id, context.hook_id, context.signal_name))

        async def first(context) -> None:
            calls.append((context.hook_plugin_id, context.hook_id, context.signal_name))

        result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="zeta",
                    hook_plugin_id="ai.branespace.fixture.z",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="beta",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="alpha",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="zeta",
                    hook_plugin_id="ai.branespace.fixture.z",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=second,
                ),
                AppLifecycleHookHandlerReference(
                    hook_id="alpha",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=first,
                ),
            ),
        )

        delivery = asyncio.run(deliver_app_lifecycle_ready(result))

        self.assertEqual(
            calls,
            [
                (
                    "ai.branespace.fixture.a",
                    "alpha",
                    "app.lifecycle.ready",
                ),
                (
                    "ai.branespace.fixture.z",
                    "zeta",
                    "app.lifecycle.ready",
                ),
            ],
        )
        self.assertEqual(delivery.delivered_count, 2)
        self.assertEqual(delivery.skipped_count, 1)
        self.assertEqual(delivery.failed_count, 0)
        self.assertEqual(
            [(item.hook_plugin_id, item.hook_id, item.state) for item in delivery.hook_results],
            [
                (
                    "ai.branespace.fixture.a",
                    "alpha",
                    AppLifecycleHookDeliveryState.DELIVERED,
                ),
                (
                    "ai.branespace.fixture.b",
                    "beta",
                    AppLifecycleHookDeliveryState.SKIPPED_NO_HANDLER,
                ),
                (
                    "ai.branespace.fixture.z",
                    "zeta",
                    AppLifecycleHookDeliveryState.DELIVERED,
                ),
            ],
        )

    def test_deliver_app_lifecycle_ready_isolates_handler_failures(self) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDeliveryState,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            deliver_app_lifecycle_ready,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        async def failing(context) -> None:
            calls.append(context.hook_id)
            raise RuntimeError("boom " + ("x" * 500))

        async def succeeding(context) -> None:
            calls.append(context.hook_id)

        result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="fails",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="succeeds",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="fails",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=failing,
                ),
                AppLifecycleHookHandlerReference(
                    hook_id="succeeds",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=succeeding,
                ),
            ),
        )

        delivery = asyncio.run(deliver_app_lifecycle_ready(result))

        self.assertEqual(calls, ["fails", "succeeds"])
        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(delivery.failed_count, 1)
        failed = delivery.hook_results[0]
        self.assertEqual(failed.state, AppLifecycleHookDeliveryState.FAILED)
        self.assertEqual(failed.detail, "app lifecycle hook failed.")
        self.assertNotIn("boom", repr(delivery))
        self.assertLessEqual(len(failed.detail), 240)
        self.assertEqual(
            delivery.hook_results[1].state,
            AppLifecycleHookDeliveryState.DELIVERED,
        )

    def test_deliver_app_lifecycle_ready_times_out_cooperative_handler_and_continues(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDeliveryState,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            deliver_app_lifecycle_ready,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        async def blocked(context) -> None:
            calls.append(context.hook_id)
            await asyncio.Event().wait()

        async def succeeding(context) -> None:
            calls.append(context.hook_id)

        result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="blocked",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="succeeds",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="blocked",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=blocked,
                ),
                AppLifecycleHookHandlerReference(
                    hook_id="succeeds",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=succeeding,
                ),
            ),
        )

        delivery = asyncio.run(
            deliver_app_lifecycle_ready(
                result,
                per_hook_timeout_seconds=0.01,
                total_timeout_seconds=0.1,
            )
        )

        self.assertEqual(calls, ["blocked", "succeeds"])
        self.assertEqual(delivery.failed_count, 1)
        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(
            delivery.hook_results[0].state,
            AppLifecycleHookDeliveryState.FAILED,
        )
        self.assertEqual(
            delivery.hook_results[0].detail,
            "app lifecycle hook timed out.",
        )

    def test_deliver_app_lifecycle_ready_enforces_aggregate_budget(self) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            deliver_app_lifecycle_ready,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        async def blocked(context) -> None:
            calls.append(context.hook_id)
            await asyncio.Event().wait()

        result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="first",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="second",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="first",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=blocked,
                ),
                AppLifecycleHookHandlerReference(
                    hook_id="second",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=blocked,
                ),
            ),
        )

        delivery = asyncio.run(
            deliver_app_lifecycle_ready(
                result,
                per_hook_timeout_seconds=1.0,
                total_timeout_seconds=0.01,
            )
        )

        self.assertEqual(calls, ["first"])
        self.assertEqual(delivery.failed_count, 2)
        self.assertEqual(delivery.hook_results[0].detail, "app lifecycle hook timed out.")
        self.assertEqual(
            delivery.hook_results[1].detail,
            "app lifecycle signal delivery budget exhausted.",
        )

    def test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            PluginRuntimeLoadingResult,
            PluginRuntimeLoadResult,
            PluginRuntimeLoadState,
            runtime_inspection_from_loading_result,
        )
        from branespace.kernel.services.capabilities.registry import (
            ActiveCapabilityProviderDescriptor,
            ActiveCapabilityRegistry,
            ActivePluginDescriptor,
        )

        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(plugin_id="ai.branespace.fixture.models"),
                ActivePluginDescriptor(plugin_id="ai.branespace.fixture.browser"),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="fixture.browser.default",
                    provider_plugin_id="ai.branespace.fixture.browser",
                    capability_name="browser.navigate",
                    risk_class="high",
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="fixture.chat.default",
                    provider_plugin_id="ai.branespace.fixture.models",
                    capability_name="model.chat.infer",
                    risk_class="medium",
                ),
            ),
        )
        loading_result = PluginRuntimeLoadingResult(
            plugin_results=(
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.models",
                    state=PluginRuntimeLoadState.LOADED,
                    detail="runtime loaded",
                    provider_ids=("fixture.chat.default",),
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.source_only",
                    state=PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    detail="plugin is not currently activated",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.web_only",
                    state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
                    detail="activated plugin has no python runtime entrypoint",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.import_error",
                    state=PluginRuntimeLoadState.FAILED_IMPORT,
                    detail="import failed",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.entrypoint_error",
                    state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                    detail="entrypoint failed",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.validation_error",
                    state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                    detail="provider invalid",
                ),
            ),
            active_capabilities=active_capabilities,
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.models",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            source_error_count=1,
            source_conflict_count=2,
            lifecycle_error="lifecycle unavailable",
            activation_error="activation unavailable",
        )

        inspection = runtime_inspection_from_loading_result(
            loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        self.assertEqual(inspection.source_roots, (Path("/fixture/plugins"),))
        self.assertEqual(inspection.source_error_count, 1)
        self.assertEqual(inspection.source_conflict_count, 2)
        self.assertEqual(inspection.lifecycle_error, "lifecycle unavailable")
        self.assertEqual(inspection.activation_error, "activation unavailable")
        self.assertEqual(inspection.plugin_results, loading_result.plugin_results)
        self.assertEqual(inspection.loaded_plugin_count, 1)
        self.assertEqual(inspection.skipped_not_activated_count, 1)
        self.assertEqual(inspection.skipped_no_runtime_entrypoint_count, 1)
        self.assertEqual(inspection.failed_import_count, 1)
        self.assertEqual(inspection.failed_entrypoint_count, 1)
        self.assertEqual(inspection.failed_provider_validation_count, 1)
        self.assertEqual(inspection.active_provider_count, 2)
        self.assertEqual(
            [
                (
                    provider.provider_id,
                    provider.provider_plugin_id,
                    provider.capability_name,
                    provider.risk_class,
                )
                for provider in inspection.active_providers
            ],
            [
                (
                    "fixture.browser.default",
                    "ai.branespace.fixture.browser",
                    "browser.navigate",
                    "high",
                ),
                (
                    "fixture.chat.default",
                    "ai.branespace.fixture.models",
                    "model.chat.infer",
                    "medium",
                ),
            ],
        )
        self.assertEqual(inspection.app_lifecycle_hook_count, 1)
        self.assertEqual(
            [
                (
                    hook.hook_id,
                    hook.hook_plugin_id,
                    hook.signal_name,
                )
                for hook in inspection.app_lifecycle_hooks
            ],
            [
                (
                    "startup",
                    "ai.branespace.fixture.models",
                    "app.lifecycle.ready",
                )
            ],
        )

    def test_runtime_inspection_from_loading_result_does_not_expose_lifecycle_handlers(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            runtime_inspection_from_loading_result,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        async def on_ready(context) -> None:
            raise AssertionError("inspection must not deliver lifecycle hooks")

        loading_result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=on_ready,
                ),
            ),
        )

        inspection = runtime_inspection_from_loading_result(
            loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        self.assertEqual(inspection.app_lifecycle_hook_count, 1)
        self.assertEqual(
            inspection.app_lifecycle_hooks[0].hook_plugin_id,
            "ai.branespace.fixture.startup",
        )
        self.assertFalse(hasattr(inspection.app_lifecycle_hooks[0], "handler"))

    def test_runtime_inspection_from_loading_result_reports_provider_handler_diagnostics(
        self,
    ) -> None:
        from branespace.app.services.extensions.runtime import (
            PluginRuntimeLoadingResult,
            ProviderHandlerReference,
            runtime_inspection_from_loading_result,
        )
        from branespace.kernel.services.capabilities.registry import (
            ActiveCapabilityProviderDescriptor,
            ActiveCapabilityRegistry,
            ActivePluginDescriptor,
        )

        def handle(*args, **kwargs):
            raise AssertionError("inspection must not invoke provider handlers")

        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(plugin_id="ai.branespace.fixture.models"),),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="fixture.chat.default",
                    provider_plugin_id="ai.branespace.fixture.models",
                    capability_name="model.chat.infer",
                    risk_class="medium",
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="fixture.chat.fallback",
                    provider_plugin_id="ai.branespace.fixture.models",
                    capability_name="model.chat.infer",
                    risk_class="medium",
                ),
            ),
        )
        loading_result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=active_capabilities,
            provider_handlers=(
                ProviderHandlerReference(
                    provider_id="fixture.chat.default",
                    provider_plugin_id="ai.branespace.fixture.models",
                    capability_name="model.chat.infer",
                    handler=handle,
                ),
            ),
        )

        inspection = runtime_inspection_from_loading_result(
            loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        self.assertEqual(inspection.provider_handler_count, 1)
        self.assertEqual(
            [
                (
                    provider.provider_id,
                    provider.handler_registered,
                    hasattr(provider, "handler"),
                )
                for provider in inspection.active_providers
            ],
            [
                ("fixture.chat.default", True, False),
                ("fixture.chat.fallback", False, False),
            ],
        )
