from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from contextlib import closing
from json import dumps, loads
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_entrypoint_imports_use_process_local_lock(self) -> None:
        import threading

        from branespace.app.services.plugin_runtime import commands

        self.assertIsInstance(commands._PLUGIN_RUNTIME_IMPORT_LOCK, type(threading.RLock()))

    def test_handler_ready_registry_requires_exactly_one_handler_identity(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadingResult,
            ProviderHandlerReference,
            handler_ready_active_capabilities,
        )
        from branespace.kernel.services.capabilities.registry import (
            ActiveCapabilityProviderDescriptor,
            ActiveCapabilityRegistry,
            ActivePluginDescriptor,
        )

        def handle(request):
            raise AssertionError("handler must not be invoked while inspecting identity")

        provider = ActiveCapabilityProviderDescriptor(
            provider_id="ai.branespace.fixture.model.default",
            provider_plugin_id="ai.branespace.fixture.model",
            capability_name="model.infer",
            risk_class="high",
        )
        handler = ProviderHandlerReference(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            handler=handle,
        )
        active = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(provider.provider_plugin_id),),
            providers=(provider,),
        )

        unique = handler_ready_active_capabilities(
            PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=active,
                provider_handlers=(handler,),
            ),
            capability_name="model.infer",
        )
        duplicated = handler_ready_active_capabilities(
            PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=active,
                provider_handlers=(handler, handler),
            ),
            capability_name="model.infer",
        )

        self.assertEqual(unique.providers_for("model.infer"), (provider.provider_id,))
        self.assertEqual(duplicated.providers_for("model.infer"), ())
        self.assertTrue(unique.sealed)
        self.assertTrue(duplicated.sealed)

    def test_registration_context_collects_provider_descriptors_for_one_plugin(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
        )

        self.assertEqual(len(context.provider_descriptors), 1)
        descriptor = context.provider_descriptors[0]
        self.assertEqual(descriptor.provider_id, "openai.gpt_4o.chat")
        self.assertEqual(descriptor.provider_plugin_id, "ai.branespace.models.openai")
        self.assertEqual(descriptor.capability_name, "model.chat.infer")
        self.assertIs(descriptor.risk_class, RiskClass.MEDIUM)

    def test_registration_context_collects_provider_handler_references(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(*args, **kwargs):
            raise AssertionError("provider handler must not be invoked")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

        self.assertEqual(len(context.provider_descriptors), 1)
        self.assertEqual(len(context.provider_handlers), 1)
        handler_ref = context.provider_handlers[0]
        self.assertEqual(handler_ref.provider_id, "openai.gpt_4o.chat")
        self.assertEqual(
            handler_ref.provider_plugin_id,
            "ai.branespace.models.openai",
        )
        self.assertEqual(handler_ref.capability_name, "model.chat.infer")
        self.assertIs(handler_ref.handler, handle)
        self.assertFalse(handler_ref.accepts_context)

    def test_registration_context_marks_varargs_kwargs_provider_handler_legacy(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(*args, **kwargs):
            raise AssertionError("provider handler must not be invoked")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

        self.assertEqual(len(context.provider_descriptors), 1)
        self.assertEqual(len(context.provider_handlers), 1)
        self.assertFalse(context.provider_handlers[0].accepts_context)

    def test_registration_context_rejects_varargs_only_provider_handler(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(*args):
            return {}

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.gpt_4o.chat",
                capability_name="model.chat.infer",
                risk_class="medium",
                handler=handle,
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())

    def test_registration_context_marks_request_varargs_provider_handler_legacy(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(request, *args):
            raise AssertionError("provider handler must not be invoked")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

        self.assertEqual(len(context.provider_handlers), 1)
        self.assertFalse(context.provider_handlers[0].accepts_context)

    def test_registration_context_marks_request_context_varargs_provider_handler_context_aware(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(request, context, *args):
            raise AssertionError("provider handler must not be invoked")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

        self.assertEqual(len(context.provider_handlers), 1)
        self.assertTrue(context.provider_handlers[0].accepts_context)

    def test_registration_context_marks_two_argument_provider_handler_context_aware(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(request, context):
            raise AssertionError("provider handler must not be invoked")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

        self.assertEqual(len(context.provider_handlers), 1)
        self.assertTrue(context.provider_handlers[0].accepts_context)

    def test_registration_context_marks_one_argument_provider_handler_legacy(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(request):
            raise AssertionError("provider handler must not be invoked")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

        self.assertFalse(context.provider_handlers[0].accepts_context)

    def test_registration_context_rejects_provider_handler_with_no_request_argument(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle():
            return {}

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.gpt_4o.chat",
                capability_name="model.chat.infer",
                risk_class="medium",
                handler=handle,
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())

    def test_registration_context_rejects_provider_handler_with_too_many_required_arguments(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(request, context, extra):
            return {}

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.gpt_4o.chat",
                capability_name="model.chat.infer",
                risk_class="medium",
                handler=handle,
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())

    def test_registration_context_rejects_provider_handler_with_varargs_and_too_many_required_arguments(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def handle(request, context, extra, *args):
            return {}

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.gpt_4o.chat",
                capability_name="model.chat.infer",
                risk_class="medium",
                handler=handle,
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())

    def test_registration_context_rejects_provider_handler_with_required_keyword_only_argument(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        def request_with_keyword_only(request, *, extra):
            return {}

        def request_context_with_keyword_only(request, context, *, extra):
            return {}

        def varargs_with_keyword_only(*args, extra):
            return {}

        for handler in (
            request_with_keyword_only,
            request_context_with_keyword_only,
            varargs_with_keyword_only,
        ):
            with self.subTest(handler=handler.__name__):
                context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

                with self.assertRaises(TypeError):
                    context.provide_capability(
                        provider_id="openai.gpt_4o.chat",
                        capability_name="model.chat.infer",
                        risk_class="medium",
                        handler=handler,
                    )

                self.assertEqual(context.provider_descriptors, ())
                self.assertEqual(context.provider_handlers, ())

    def test_registration_context_rejects_non_callable_provider_handler(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.gpt_4o.chat",
                capability_name="model.chat.infer",
                risk_class="medium",
                handler="not-callable",
            )

        self.assertEqual(context.provider_descriptors, ())
        self.assertEqual(context.provider_handlers, ())

    def test_registration_context_does_not_allow_plugin_id_override(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.embeddings.default",
                provider_plugin_id="other.plugin",
                capability_name="embedding.create",
                risk_class=RiskClass.LOW,
            )

        context.provide_capability(
            provider_id="openai.embeddings.default",
            capability_name="embedding.create",
            risk_class=RiskClass.LOW,
        )

        self.assertEqual(
            context.provider_descriptors[0].provider_plugin_id,
            "ai.branespace.models.openai",
        )

    def test_registration_context_rejects_model_authority_before_provider_registration(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(
            plugin_id="ai.branespace.fixture.scoped_model_provider"
        )

        with self.assertRaises(ValueError):
            context.declare_model_inference_authority(
                provider_id="ai.branespace.fixture.scoped_model_provider.default",
                provider_class="cloud_api",
                data_egress_class="external_provider",
            )

        self.assertEqual(context.model_inference_authorities, ())

    def test_registration_context_rejects_duplicate_model_authority_declarations(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(
            plugin_id="ai.branespace.fixture.scoped_model_provider"
        )
        context.provide_capability(
            provider_id="ai.branespace.fixture.scoped_model_provider.default",
            capability_name="model.infer",
            risk_class="high",
        )
        context.declare_model_inference_authority(
            provider_id="ai.branespace.fixture.scoped_model_provider.default",
            provider_class="cloud_api",
            data_egress_class="external_provider",
        )

        with self.assertRaises(ValueError):
            context.declare_model_inference_authority(
                provider_id="ai.branespace.fixture.scoped_model_provider.default",
                provider_class="cloud_api",
                data_egress_class="external_provider",
            )

        self.assertEqual(len(context.model_inference_authorities), 1)

    def test_registration_context_rejects_model_authority_for_non_model_provider(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.search")
        context.provide_capability(
            provider_id="ai.branespace.fixture.search.default",
            capability_name="web.search",
            risk_class="high",
        )

        with self.assertRaisesRegex(ValueError, "must provide model.infer"):
            context.declare_model_inference_authority(
                provider_id="ai.branespace.fixture.search.default",
                provider_class="cloud_api",
                data_egress_class="external_provider",
            )

        self.assertEqual(context.model_inference_authorities, ())

    def test_registration_context_collects_app_lifecycle_hook_descriptors(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        context.register_app_lifecycle_hook(
            hook_id="startup",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
        )

        self.assertEqual(len(context.app_lifecycle_hook_descriptors), 1)
        descriptor = context.app_lifecycle_hook_descriptors[0]
        self.assertEqual(descriptor.hook_id, "startup")
        self.assertEqual(descriptor.hook_plugin_id, "ai.branespace.fixture.startup")
        self.assertEqual(descriptor.signal_name, "app.lifecycle.ready")

    def test_registration_context_collects_app_lifecycle_hook_handler_references(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        async def on_ready(context) -> None:
            self.assertEqual(context.signal_name, APP_LIFECYCLE_READY_SIGNAL)

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        context.register_app_lifecycle_hook(
            hook_id="startup",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
            handler=on_ready,
        )

        self.assertEqual(len(context.app_lifecycle_hook_descriptors), 1)
        self.assertEqual(len(context.app_lifecycle_hook_handlers), 1)
        handler_ref = context.app_lifecycle_hook_handlers[0]
        self.assertEqual(handler_ref.hook_id, "startup")
        self.assertEqual(handler_ref.hook_plugin_id, "ai.branespace.fixture.startup")
        self.assertEqual(handler_ref.signal_name, APP_LIFECYCLE_READY_SIGNAL)
        self.assertIs(handler_ref.handler, on_ready)

    def test_registration_context_rejects_non_callable_app_lifecycle_hook_handler(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        with self.assertRaises(TypeError):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
                handler="not-callable",
            )

        self.assertEqual(context.app_lifecycle_hook_descriptors, ())
        self.assertEqual(context.app_lifecycle_hook_handlers, ())

    def test_registration_context_rejects_sync_app_lifecycle_hook_handler(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        def on_ready(context) -> None:
            raise AssertionError("sync lifecycle hooks must not be accepted")

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        with self.assertRaisesRegex(TypeError, "cooperative async function"):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
                handler=on_ready,
            )

        self.assertEqual(context.app_lifecycle_hook_descriptors, ())
        self.assertEqual(context.app_lifecycle_hook_handlers, ())

    def test_lifecycle_context_records_observation_through_injected_recorder(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleSignalContext,
        )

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
                self.calls.append(
                    {
                        "plugin_id": plugin_id,
                        "hook_id": hook_id,
                        "signal_name": signal_name,
                        "kind": kind,
                        "data": data,
                    }
                )
                return "recorded"

        recorder = RecordingObservationRecorder()
        context = AppLifecycleSignalContext(
            hook_id="startup",
            hook_plugin_id="ai.branespace.fixture.observer",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
            observation_recorder=recorder,
        )

        result = context.record_observation(
            kind="ready",
            data={"detail": "prepared"},
        )

        self.assertEqual(result, "recorded")
        self.assertEqual(
            recorder.calls,
            [
                {
                    "plugin_id": "ai.branespace.fixture.observer",
                    "hook_id": "startup",
                    "signal_name": APP_LIFECYCLE_READY_SIGNAL,
                    "kind": "ready",
                    "data": {"detail": "prepared"},
                }
            ],
        )

    def test_runtime_registration_context_does_not_expose_observation_recording(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.observer")

        self.assertFalse(hasattr(context, "record_observation"))

    def test_registration_context_rejects_unknown_app_lifecycle_signal(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        with self.assertRaises(ValueError):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name="app.lifecycle.before_start",
            )

        self.assertEqual(context.app_lifecycle_hook_descriptors, ())

    def test_registration_context_rejects_duplicate_app_lifecycle_hook_ids(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        context.register_app_lifecycle_hook(
            hook_id="startup",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
        )

        with self.assertRaises(ValueError):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
            )

        self.assertEqual(len(context.app_lifecycle_hook_descriptors), 1)

    def test_registration_context_plugin_id_is_immutable(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(AttributeError):
            context.plugin_id = "other.plugin"

        context.provide_capability(
            provider_id="openai.responses.default",
            capability_name="model.responses.create",
            risk_class=RiskClass.MEDIUM,
        )

        self.assertEqual(
            context.provider_descriptors[0].provider_plugin_id,
            "ai.branespace.models.openai",
        )

    def test_runtime_loading_result_defaults_to_empty_registry(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult

        result = PluginRuntimeLoadingResult.empty()

        self.assertEqual(result.plugin_results, ())
        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())

    def test_record_plugin_runtime_observation_appends_fixed_event(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
            record_plugin_runtime_observation,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            result = record_plugin_runtime_observation(
                home=app_home,
                plugin_id="ai.branespace.fixture.observer",
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
                kind="ready",
                data={"detail": "prepared"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(result.sequence, 1)
        self.assertEqual(result.event_id, events[0].id)
        self.assertEqual(events[0].event_type, PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE)
        self.assertEqual(events[0].source, PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE)
        self.assertEqual(events[0].actor_id, "ai.branespace.fixture.observer")
        self.assertEqual(
            events[0].payload,
            {
                "plugin_id": "ai.branespace.fixture.observer",
                "hook_id": "startup",
                "signal_name": APP_LIFECYCLE_READY_SIGNAL,
                "kind": "ready",
                "data": {"detail": "prepared"},
            },
        )

    def test_record_plugin_runtime_observation_rejects_padded_kind(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            record_plugin_runtime_observation,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with self.assertRaises(ValueError):
                record_plugin_runtime_observation(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.observer",
                    hook_id="startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    kind=" ready ",
                    data={},
                )

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), ())

    def test_record_plugin_runtime_observation_rejects_non_object_data(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            record_plugin_runtime_observation,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with self.assertRaises(ValueError):
                record_plugin_runtime_observation(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.observer",
                    hook_id="startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    kind="ready",
                    data=[],
                )

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), ())

    def test_record_plugin_runtime_observation_requires_initialized_home(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            record_plugin_runtime_observation,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            db_path = database_path(app_home)

            with self.assertRaisesRegex(RuntimeError, "Branespace home is not initialized"):
                record_plugin_runtime_observation(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.observer",
                    hook_id="startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    kind="ready",
                    data={},
                )

            self.assertFalse(db_path.exists())

    def test_mount_plugin_runtime_exposes_descriptor_only_inspection_and_preserves_handlers(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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
        from branespace.app.services.plugin_runtime import (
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

    def test_runtime_loading_stages_provider_handler_without_invoking_it(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def handle(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "        handler=handle,",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        )

        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(result.provider_handler_count, 1)
        self.assertEqual(
            tuple(handler.provider_id for handler in result.provider_handlers),
            ("fixture.chat.default",),
        )
        self.assertEqual(
            result.plugin_results[0].provider_handler_ids,
            ("fixture.chat.default",),
        )

    def test_runtime_loading_carries_model_inference_authority_declarations(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            plugin_id="ai.branespace.fixture.scoped_model_provider",
            runtime_source="\n".join(
                [
                    "def handle(request, context):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='ai.branespace.fixture.scoped_model_provider.default',",
                    "        capability_name='model.infer',",
                    "        risk_class='high',",
                    "        handler=handle,",
                    "    )",
                    "    context.declare_model_inference_authority(",
                    "        provider_id='ai.branespace.fixture.scoped_model_provider.default',",
                    "        provider_class='cloud_api',",
                    "        data_egress_class='external_provider',",
                    "        connection_type_id='ai.branespace.provider.openai.connection.account',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.infer",),
            risk_class="high",
        )

        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(len(result.model_inference_authorities), 1)
        self.assertEqual(
            result.model_inference_authorities[0].provider_plugin_id,
            "ai.branespace.fixture.scoped_model_provider",
        )
        self.assertEqual(result.model_inference_authorities[0].provider_class, "cloud_api")

    def test_runtime_loading_rejects_model_provider_without_authority(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            plugin_id="ai.branespace.fixture.unscoped_model_provider",
            runtime_source="\n".join(
                [
                    "def handle(request):",
                    "    return {'schema_version': 1, 'output': []}",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='ai.branespace.fixture.unscoped_model_provider.default',",
                    "        capability_name='model.infer',",
                    "        risk_class='high',",
                    "        handler=handle,",
                    "    )",
                    "",
                ]
            ),
            provides=("model.infer",),
            risk_class="high",
        )

        self.assertEqual(
            result.plugin_results[0].state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(result.active_capabilities.providers_for("model.infer"), ())
        self.assertEqual(result.provider_handlers, ())
        self.assertIn(
            "lacks a model inference authority declaration",
            result.plugin_results[0].detail,
        )

    def test_runtime_loading_rejects_unsupported_model_authority_values(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            plugin_id="ai.branespace.fixture.invalid_model_authority",
            runtime_source="\n".join(
                [
                    "def handle(request):",
                    "    return {'schema_version': 1, 'output': []}",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='ai.branespace.fixture.invalid_model_authority.default',",
                    "        capability_name='model.infer',",
                    "        risk_class='high',",
                    "        handler=handle,",
                    "    )",
                    "    context.declare_model_inference_authority(",
                    "        provider_id='ai.branespace.fixture.invalid_model_authority.default',",
                    "        provider_class='unsupported',",
                    "        data_egress_class='none',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.infer",),
            risk_class="high",
        )

        self.assertEqual(
            result.plugin_results[0].state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(result.active_capabilities.providers_for("model.infer"), ())
        self.assertEqual(result.provider_handlers, ())
        self.assertIn("provider_class is unsupported", result.plugin_results[0].detail)

    def test_runtime_loading_keeps_handlerless_provider_active(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        )

        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(result.provider_handler_count, 0)
        self.assertEqual(result.provider_handlers, ())
        self.assertEqual(result.plugin_results[0].provider_handler_ids, ())

    def test_runtime_loading_rejects_provider_for_undeclared_capability(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.bad.default',",
                    "        capability_name='model.embedding.create',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
        )

        self.assertEqual(result.active_capabilities.providers_for("model.embedding.create"), ())
        self.assertEqual(
            result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
        )
        self.assertIn("not declared by activated plugin", result.plugin_results[0].detail)

    def test_runtime_loading_rejects_provider_risk_downgrade(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="high",
        )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(
            result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
        )
        self.assertIn(
            "risk class does not match activated declaration", result.plugin_results[0].detail
        )

    def test_runtime_loading_rejects_provider_for_different_plugin_id(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "from branespace.kernel.services.capabilities.registry import (",
                    "    ActiveCapabilityProviderDescriptor,",
                    ")",
                    "",
                    "def register(context):",
                    "    context._provider_descriptors.append(",
                    "        ActiveCapabilityProviderDescriptor(",
                    "            provider_id='fixture.wrong_plugin.chat',",
                    "            provider_plugin_id='other.plugin',",
                    "            capability_name='model.chat.infer',",
                    "            risk_class='low',",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(
            result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
        )
        self.assertIn(
            "provider plugin id does not match loaded plugin",
            result.plugin_results[0].detail,
        )

    def test_runtime_loading_rejects_provider_handler_without_matching_provider(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "from branespace.app.services.plugin_runtime import ProviderHandlerReference",
                    "",
                    "def handle(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context._provider_handlers.append(",
                    "        ProviderHandlerReference(",
                    "            provider_id='fixture.missing.chat',",
                    "            provider_plugin_id='ai.branespace.fixture.activated',",
                    "            capability_name='model.chat.infer',",
                    "            handler=handle,",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.provider_handlers, ())
        self.assertEqual(
            result.plugin_results[0].state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertIn(
            "provider handler has no matching provider descriptor",
            result.plugin_results[0].detail,
        )

    def test_runtime_loading_rejects_provider_handler_capability_mismatch(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "from branespace.app.services.plugin_runtime import ProviderHandlerReference",
                    "",
                    "def handle(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "    context._provider_handlers.append(",
                    "        ProviderHandlerReference(",
                    "            provider_id='fixture.chat.default',",
                    "            provider_plugin_id='ai.branespace.fixture.activated',",
                    "            capability_name='model.embedding.create',",
                    "            handler=handle,",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.provider_handlers, ())
        self.assertEqual(
            result.plugin_results[0].state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertIn(
            "provider handler capability does not match provider descriptor",
            result.plugin_results[0].detail,
        )

    def test_runtime_loading_rejects_duplicate_provider_handlers(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "from branespace.app.services.plugin_runtime import ProviderHandlerReference",
                    "",
                    "def handle_one(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def handle_two(*args, **kwargs):",
                    "    raise AssertionError('provider handler must not be invoked')",
                    "",
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "        handler=handle_one,",
                    "    )",
                    "    context._provider_handlers.append(",
                    "        ProviderHandlerReference(",
                    "            provider_id='fixture.chat.default',",
                    "            provider_plugin_id='ai.branespace.fixture.activated',",
                    "            capability_name='model.chat.infer',",
                    "            handler=handle_two,",
                    "        )",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="low",
        )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.provider_handlers, ())
        self.assertEqual(
            result.plugin_results[0].state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertIn("provider handler is already registered", result.plugin_results[0].detail)

    def test_runtime_loading_registers_active_caller_requirements_from_activation(self) -> None:
        result = runtime_result_for_single_activated_plugin(
            runtime_source="def register(context):\n    return None\n",
            provides=(),
            requires=("model.chat.infer",),
        )

        self.assertTrue(
            result.active_capabilities.plugin_requires(
                "ai.branespace.fixture.activated",
                "model.chat.infer",
            )
        )
        self.assertEqual(
            result.active_capabilities.required_by("model.chat.infer"),
            ("ai.branespace.fixture.activated",),
        )

    def test_runtime_loading_skips_source_plugin_that_is_not_activated(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            initialize_database(app_home)
            write_runtime_module(
                plugin_root / "source-only",
                "source_only_runtime",
                "raise AssertionError('source-only runtime imported')\n",
            )
            write_manifest(
                plugin_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(
            [(item.plugin_id, item.state) for item in result.plugin_results],
            [
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                )
            ],
        )

    def test_runtime_loading_reports_database_diagnostics_without_importing(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_root = root / "plugins"
            write_runtime_module(
                plugin_root / "source",
                "missing_db_runtime",
                "raise AssertionError('runtime imported without database')\n",
            )
            write_manifest(
                plugin_root / "source" / "plugin.json",
                plugin_id="ai.branespace.fixture.source",
                entrypoint="missing_db_runtime:register",
                provides=("model.chat.infer",),
            )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertFalse(app_home.exists())
        self.assertEqual(result.lifecycle_error, "database missing")
        self.assertEqual(result.activation_error, "database missing")
        self.assertEqual(
            [(item.plugin_id, item.state) for item in result.plugin_results],
            [
                (
                    "ai.branespace.fixture.source",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                )
            ],
        )

    def test_runtime_loading_skips_activated_plugin_without_python_entrypoint(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            manifest_path = write_manifest(
                plugin_root / "contract-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.contract_only",
                entrypoint=None,
                provides=("model.chat.infer",),
            )
            manifest = load_manifest(manifest_path)
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), manifest_path)
                append_activation_success(
                    SQLiteEventStore(connection),
                    manifest_path,
                    manifest,
                )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.contract_only")
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        )
        self.assertEqual(
            plugin_result.detail,
            "activated plugin has no python runtime entrypoint",
        )

    def test_runtime_loading_imports_only_currently_activated_plugin_runtime(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            activated_dir = plugin_root / "activated"
            source_only_dir = plugin_root / "source-only"
            write_runtime_module(
                activated_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.chat.default',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                source_only_dir,
                "source_only_runtime",
                "raise AssertionError('source-only runtime imported')\n",
            )
            activated_path = write_manifest(
                activated_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
            )
            write_manifest(
                source_only_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, activated_path)
                append_activation_success(events, activated_path, load_manifest(activated_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.chat.default",),
        )
        self.assertEqual(
            [(item.plugin_id, item.state, item.provider_ids) for item in result.plugin_results],
            [
                (
                    "ai.branespace.fixture.activated",
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.chat.default",),
                ),
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    (),
                ),
            ],
        )

    def test_inspect_plugin_runtime_loading_loads_and_reports_active_providers(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            inspect_plugin_runtime_loading,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            runtime_source = "\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='medium',",
                    "    )",
                    "",
                ]
            )
            write_runtime_module(plugin_dir, "activated_runtime", runtime_source)
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
                risk_class="medium",
            )
            write_manifest(
                plugin_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            inspection = inspect_plugin_runtime_loading(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(inspection.source_roots, (plugin_root,))
        self.assertEqual(inspection.source_error_count, 0)
        self.assertEqual(inspection.source_conflict_count, 0)
        self.assertIsNone(inspection.lifecycle_error)
        self.assertIsNone(inspection.activation_error)
        self.assertEqual(inspection.loaded_plugin_count, 1)
        self.assertEqual(inspection.skipped_not_activated_count, 1)
        self.assertEqual(inspection.active_provider_count, 1)
        self.assertEqual(
            [(result.plugin_id, result.state) for result in inspection.plugin_results],
            [
                (
                    "ai.branespace.fixture.activated",
                    PluginRuntimeLoadState.LOADED,
                ),
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                ),
            ],
        )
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
                    "fixture.chat.default",
                    "ai.branespace.fixture.activated",
                    "model.chat.infer",
                    "medium",
                )
            ],
        )

    def test_runtime_loading_isolates_dotted_module_cache_per_plugin_directory(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            one_dir = plugin_root / "one"
            two_dir = plugin_root / "two"
            write_runtime_package(
                one_dir,
                "shared_runtime",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.one.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_package(
                two_dir,
                "shared_runtime",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.two.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            one_path = write_manifest(
                one_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.one",
                entrypoint="shared_runtime.entry:register",
                provides=("model.chat.infer",),
            )
            two_path = write_manifest(
                two_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.two",
                entrypoint="shared_runtime.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in (one_path, two_path):
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.one.chat", "fixture.two.chat"),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {
                "fixture.one.chat": "ai.branespace.fixture.one",
                "fixture.two.chat": "ai.branespace.fixture.two",
            },
        )
        self.assertEqual(
            {item.plugin_id: (item.state, item.provider_ids) for item in result.plugin_results},
            {
                "ai.branespace.fixture.one": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.one.chat",),
                ),
                "ai.branespace.fixture.two": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.two.chat",),
                ),
            },
        )

    def test_package_runtime_entrypoint_supports_plugin_local_lazy_import(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "lazy"
            write_runtime_package(
                plugin_dir,
                "runtime_pkg",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    from .helper import provider_id",
                        "    context.provide_capability(",
                        "        provider_id=provider_id,",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            (plugin_dir / "runtime_pkg" / "helper.py").write_text(
                "provider_id = 'fixture.lazy.chat'\n",
                encoding="utf-8",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.lazy",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertNotIn(str(plugin_dir), sys.path)
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (plugin_dir,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.lazy.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(result.plugin_results[0].provider_ids, ("fixture.lazy.chat",))

    def test_runtime_loading_restores_sys_path_after_runtime_mutation(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "path-mutating"
            (plugin_dir / "helpers").mkdir(parents=True, exist_ok=True)
            write_runtime_module(
                plugin_dir,
                "path_mutating_runtime",
                "\n".join(
                    [
                        "import sys",
                        "from pathlib import Path",
                        "",
                        "def register(context):",
                        "    plugin_dir = Path(__file__).parent",
                        "    sys.path.insert(0, str(plugin_dir))",
                        "    sys.path.insert(0, str(plugin_dir / 'helpers'))",
                        "    context.provide_capability(",
                        "        provider_id='fixture.path_mutating.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.path_mutating",
                entrypoint="path_mutating_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            original_sys_path = tuple(sys.path)
            try:
                result = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_root,),
                )

                self.assertEqual(tuple(sys.path), original_sys_path)
            finally:
                sys.path[:] = original_sys_path

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.path_mutating.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            result.plugin_results[0].provider_ids,
            ("fixture.path_mutating.chat",),
        )

    def test_runtime_loading_isolates_lazy_helper_imports_per_plugin_directory(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            one_dir = plugin_root / "one"
            two_dir = plugin_root / "two"
            for plugin_dir, provider_id in (
                (one_dir, "fixture.lazy_one.chat"),
                (two_dir, "fixture.lazy_two.chat"),
            ):
                write_runtime_package(
                    plugin_dir,
                    "runtime_pkg",
                    "entry",
                    "\n".join(
                        [
                            "def handle(_request):",
                            "    from .helper import provider_id",
                            "    return provider_id",
                            "",
                            "def register(context):",
                            "    from .helper import provider_id",
                            "    context.provide_capability(",
                            "        provider_id=provider_id,",
                            "        capability_name='model.chat.infer',",
                            "        risk_class='low',",
                            "        handler=handle,",
                            "    )",
                            "",
                        ]
                    ),
                )
                (plugin_dir / "runtime_pkg" / "helper.py").write_text(
                    f"provider_id = '{provider_id}'\n",
                    encoding="utf-8",
                )
            one_path = write_manifest(
                one_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.lazy_one",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            two_path = write_manifest(
                two_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.lazy_two",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in (one_path, two_path):
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertNotIn(str(one_dir), sys.path)
            self.assertNotIn(str(two_dir), sys.path)
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (one_dir, two_dir),
            )
            handler_results = {
                handler.provider_id: handler.handler(object())
                for handler in result.provider_handlers
            }
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (one_dir, two_dir),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.lazy_one.chat", "fixture.lazy_two.chat"),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {
                "fixture.lazy_one.chat": "ai.branespace.fixture.lazy_one",
                "fixture.lazy_two.chat": "ai.branespace.fixture.lazy_two",
            },
        )
        self.assertEqual(
            handler_results,
            {
                "fixture.lazy_one.chat": "fixture.lazy_one.chat",
                "fixture.lazy_two.chat": "fixture.lazy_two.chat",
            },
        )
        self.assertEqual(
            {item.plugin_id: (item.state, item.provider_ids) for item in result.plugin_results},
            {
                "ai.branespace.fixture.lazy_one": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.lazy_one.chat",),
                ),
                "ai.branespace.fixture.lazy_two": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.lazy_two.chat",),
                ),
            },
        )

    def test_runtime_loading_duplicate_provider_ids_fail_only_involved_plugins(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_specs = (
                ("valid", "ai.branespace.fixture.valid", "fixture.valid.chat"),
                ("duplicate-a", "ai.branespace.fixture.duplicate_a", "fixture.duplicate.chat"),
                ("duplicate-b", "ai.branespace.fixture.duplicate_b", "fixture.duplicate.chat"),
            )
            manifest_paths = []
            for dir_name, plugin_id, provider_id in plugin_specs:
                plugin_dir = plugin_root / dir_name
                write_runtime_module(
                    plugin_dir,
                    "runtime",
                    "\n".join(
                        [
                            "def register(context):",
                            "    context.provide_capability(",
                            f"        provider_id='{provider_id}',",
                            "        capability_name='model.chat.infer',",
                            "        risk_class='low',",
                            "    )",
                            "",
                        ]
                    ),
                )
                manifest_paths.append(
                    write_manifest(
                        plugin_dir / "plugin.json",
                        plugin_id=plugin_id,
                        entrypoint="runtime:register",
                        provides=("model.chat.infer",),
                    )
                )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in manifest_paths:
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid.chat",),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {"fixture.valid.chat": "ai.branespace.fixture.valid"},
        )
        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        self.assertEqual(
            results_by_plugin["ai.branespace.fixture.valid"].state,
            PluginRuntimeLoadState.LOADED,
        )
        self.assertEqual(
            results_by_plugin["ai.branespace.fixture.valid"].provider_ids,
            ("fixture.valid.chat",),
        )
        for plugin_id in (
            "ai.branespace.fixture.duplicate_a",
            "ai.branespace.fixture.duplicate_b",
        ):
            plugin_result = results_by_plugin[plugin_id]
            self.assertEqual(
                plugin_result.state,
                PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
            )
            self.assertEqual(plugin_result.provider_ids, ())
            self.assertIn("provider is already registered", plugin_result.detail)
            self.assertIn("fixture.duplicate.chat", plugin_result.detail)

    def test_runtime_loading_same_plugin_duplicate_provider_ids_fail_that_plugin_only(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            valid_dir = plugin_root / "valid"
            duplicate_dir = plugin_root / "same-duplicate"
            write_runtime_module(
                valid_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.valid.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                duplicate_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    for _ in range(2):",
                        "        context.provide_capability(",
                        "            provider_id='fixture.same_duplicate.chat',",
                        "            capability_name='model.chat.infer',",
                        "            risk_class='low',",
                        "        )",
                        "",
                    ]
                ),
            )
            manifest_paths = (
                write_manifest(
                    valid_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.valid",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
                write_manifest(
                    duplicate_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.same_duplicate",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in manifest_paths:
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid.chat",),
        )
        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        valid_result = results_by_plugin["ai.branespace.fixture.valid"]
        self.assertEqual(valid_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(valid_result.provider_ids, ("fixture.valid.chat",))

        duplicate_result = results_by_plugin["ai.branespace.fixture.same_duplicate"]
        self.assertEqual(
            duplicate_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(duplicate_result.provider_ids, ())
        self.assertIn("provider is already registered", duplicate_result.detail)
        self.assertIn("fixture.same_duplicate.chat", duplicate_result.detail)

    def test_runtime_loading_provider_id_collision_fails_only_descriptor_owner(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            valid_dir = plugin_root / "valid-collision"
            bad_dir = plugin_root / "bad-collision"
            valid_plugin_id = "ai.branespace.fixture.valid_collision"
            write_runtime_module(
                valid_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.valid_collision.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                bad_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id='{valid_plugin_id}',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_paths = (
                write_manifest(
                    valid_dir / "plugin.json",
                    plugin_id=valid_plugin_id,
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
                write_manifest(
                    bad_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.bad_collision",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in manifest_paths:
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid_collision.chat",),
        )
        active_provider_ids = {
            descriptor.provider_id
            for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
        }
        self.assertNotIn(valid_plugin_id, active_provider_ids)

        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        valid_result = results_by_plugin[valid_plugin_id]
        self.assertEqual(valid_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(valid_result.provider_ids, ("fixture.valid_collision.chat",))

        bad_result = results_by_plugin["ai.branespace.fixture.bad_collision"]
        self.assertEqual(
            bad_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(bad_result.provider_ids, ())
        self.assertIn("provider id conflicts with active plugin", bad_result.detail)
        self.assertIn(valid_plugin_id, bad_result.detail)

    def test_runtime_loading_rejects_non_plugin_local_entrypoint_without_importing(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            external_dir = root / "external"
            external_dir.mkdir()
            import_marker = root / "external-imported"
            call_marker = root / "external-called"
            (external_dir / "external_runtime.py").write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(import_marker)!r}).write_text('imported', encoding='utf-8')",
                        "",
                        "def register(context):",
                        f"    Path({str(call_marker)!r}).write_text('called', encoding='utf-8')",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.external_entrypoint",
                entrypoint="external_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            original_sys_path = tuple(sys.path)
            sys.path.insert(0, str(external_dir))
            try:
                result = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_root,),
                )
            finally:
                sys.path[:] = original_sys_path

            self.assertFalse(import_marker.exists())
            self.assertFalse(call_marker.exists())

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.external_entrypoint")
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertIn("runtime entrypoint module", plugin_result.detail)
        self.assertEqual(
            plugin_result.detail,
            "runtime entrypoint module is absent from the activated plugin runtime.",
        )

    def test_runtime_loading_rejects_namespace_package_entrypoint_escape(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            plugin_runtime_dir = plugin_dir / "runtime_pkg"
            plugin_runtime_dir.mkdir(parents=True)
            (plugin_runtime_dir / "entry.py").write_text(
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.plugin_local_namespace.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            external_dir = root / "external"
            external_runtime_dir = external_dir / "runtime_pkg"
            external_runtime_dir.mkdir(parents=True)
            (external_runtime_dir / "__init__.py").write_text("", encoding="utf-8")
            import_marker = root / "external-namespace-imported"
            call_marker = root / "external-namespace-called"
            (external_runtime_dir / "entry.py").write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(import_marker)!r}).write_text('imported', encoding='utf-8')",
                        "",
                        "def register(context):",
                        f"    Path({str(call_marker)!r}).write_text('called', encoding='utf-8')",
                        "    context.provide_capability(",
                        "        provider_id='fixture.external_namespace.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.namespace_escape",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            original_sys_path = tuple(sys.path)
            sys.path.insert(0, str(external_dir))
            try:
                result = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_root,),
                )
            finally:
                sys.path[:] = original_sys_path

            self.assertFalse(import_marker.exists())
            self.assertFalse(call_marker.exists())

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.namespace_escape")
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertIn("runtime entrypoint module", plugin_result.detail)
        self.assertIn("expected plugin-local file", plugin_result.detail)

    def test_runtime_loading_rejects_symlinked_parent_package_init_escape(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            plugin_runtime_dir = plugin_dir / "runtime_pkg"
            plugin_runtime_dir.mkdir(parents=True)
            (plugin_runtime_dir / "entry.py").write_text(
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.symlink_parent.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            external_init_marker = root / "external-init-imported"
            external_init = root / "external_init.py"
            external_init.write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(external_init_marker)!r}).write_text(",
                        "    'imported',",
                        "    encoding='utf-8',",
                        ")",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            try:
                (plugin_runtime_dir / "__init__.py").symlink_to(external_init)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"symlink creation is unavailable: {exc}")

            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.symlink_parent_escape",
                entrypoint="runtime_pkg.entry:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertFalse(external_init_marker.exists())

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(
            plugin_result.plugin_id,
            "ai.branespace.fixture.symlink_parent_escape",
        )
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertIn("parent package", plugin_result.detail)
        self.assertIn("plugin-local package", plugin_result.detail)

    def test_runtime_loading_reports_import_failure_without_active_provider(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "broken"
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.broken",
                entrypoint="missing_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_IMPORT)

    def test_runtime_loading_reports_entrypoint_failure_without_active_provider(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "broken"
            write_runtime_module(
                plugin_dir,
                "broken_runtime",
                "def register(context):\n    raise RuntimeError('fixture boom')\n",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.broken",
                entrypoint="broken_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_ENTRYPOINT)

    def test_runtime_loading_reports_descriptor_failure_from_context_as_provider_validation(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "invalid-provider"
            plugin_id = "ai.branespace.fixture.invalid"
            write_runtime_module(
                plugin_dir,
                "invalid_provider_runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        f"        provider_id='{plugin_id}',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id=plugin_id,
                entrypoint="invalid_provider_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, plugin_id)
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(
            plugin_result.detail,
            "python runtime registration failed validation.",
        )

    def test_runtime_loading_malformed_staged_provider_fails_only_that_plugin(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            valid_dir = plugin_root / "valid"
            malformed_dir = plugin_root / "malformed"
            write_runtime_module(
                valid_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.valid_malformed_guard.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                malformed_dir,
                "runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context._provider_descriptors.append(object())",
                        "",
                    ]
                ),
            )
            manifest_paths = (
                write_manifest(
                    valid_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.valid_malformed_guard",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
                write_manifest(
                    malformed_dir / "plugin.json",
                    plugin_id="ai.branespace.fixture.malformed_descriptor",
                    entrypoint="runtime:register",
                    provides=("model.chat.infer",),
                ),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                for manifest_path in manifest_paths:
                    install_enabled(lifecycle, manifest_path)
                    append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.valid_malformed_guard.chat",),
        )
        results_by_plugin = {item.plugin_id: item for item in result.plugin_results}
        valid_result = results_by_plugin["ai.branespace.fixture.valid_malformed_guard"]
        self.assertIs(valid_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(valid_result.provider_ids, ("fixture.valid_malformed_guard.chat",))

        malformed_result = results_by_plugin["ai.branespace.fixture.malformed_descriptor"]
        self.assertIs(
            malformed_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(malformed_result.provider_ids, ())
        self.assertIn("malformed provider descriptor", malformed_result.detail)

    def test_runtime_loading_collects_app_lifecycle_hook_descriptors_without_delivery(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "startup-hook"
            marker_path = root / "runtime-register-count.txt"
            write_runtime_module(
                plugin_dir,
                "runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"MARKER = Path({str(marker_path)!r})",
                        "",
                        "def register(context):",
                        "    count = int(MARKER.read_text(encoding='utf-8')) if MARKER.exists() else 0",
                        "    MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        "        signal_name='app.lifecycle.ready',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.startup_hook",
                entrypoint="runtime:register",
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertEqual(marker_path.read_text(encoding="utf-8"), "1")

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.startup_hook")
        self.assertIs(plugin_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(plugin_result.provider_ids, ())
        self.assertEqual(len(result.app_lifecycle_hooks), 1)
        hook = result.app_lifecycle_hooks[0]
        self.assertEqual(hook.hook_id, "startup")
        self.assertEqual(hook.hook_plugin_id, "ai.branespace.fixture.startup_hook")
        self.assertEqual(hook.signal_name, APP_LIFECYCLE_READY_SIGNAL)

    def test_runtime_loading_collects_lifecycle_handlers_without_delivering_them(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            deliver_app_lifecycle_ready,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "async def on_ready(context):",
                        "    READY_MARKER.write_text(",
                        "        f'{context.hook_plugin_id}:{context.hook_id}:{context.signal_name}',",
                        "        encoding='utf-8',",
                        "    )",
                        "",
                        "def register(context):",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=(),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertFalse(ready_marker.exists())
            self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(len(result.app_lifecycle_hooks), 1)
            self.assertEqual(len(result.app_lifecycle_hook_handlers), 1)

            delivery = asyncio.run(deliver_app_lifecycle_ready(result))

            self.assertEqual(delivery.delivered_count, 1)
            self.assertEqual(
                ready_marker.read_text(encoding="utf-8"),
                "ai.branespace.fixture.activated:startup:app.lifecycle.ready",
            )

    def test_load_and_mount_plugin_runtime_loads_without_starting_handlers(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            load_and_mount_plugin_runtime,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            register_marker = root / "runtime-register-count.txt"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"REGISTER_MARKER = Path({str(register_marker)!r})",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "async def on_ready(context):",
                        "    READY_MARKER.write_text(context.hook_id, encoding='utf-8')",
                        "",
                        "def register(context):",
                        "    if REGISTER_MARKER.exists():",
                        "        count = int(REGISTER_MARKER.read_text(encoding='utf-8'))",
                        "    else:",
                        "        count = 0",
                        "    REGISTER_MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=(),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            mounted = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertEqual(register_marker.read_text(encoding="utf-8"), "1")
            self.assertFalse(ready_marker.exists())
            self.assertFalse(mounted.started)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 1)
            self.assertTrue(hasattr(mounted.runtime_inspection, "started"))
            self.assertTrue(hasattr(mounted.runtime_inspection, "app_lifecycle_ready_delivery"))
            self.assertFalse(mounted.runtime_inspection.started)
            self.assertIsNone(mounted.runtime_inspection.app_lifecycle_ready_delivery)

            delivery = asyncio.run(mounted.start())

            self.assertEqual(ready_marker.read_text(encoding="utf-8"), "startup")
            self.assertTrue(mounted.runtime_inspection.started)
            self.assertIs(mounted.app_lifecycle_ready_delivery, delivery)
            self.assertIsNotNone(mounted.runtime_inspection.app_lifecycle_ready_delivery)
            self.assertEqual(
                mounted.runtime_inspection.app_lifecycle_ready_delivery.delivered_count,
                1,
            )
            self.assertEqual(
                mounted.runtime_inspection.app_lifecycle_ready_delivery.hook_results[0].state,
                "delivered",
            )

    def test_runtime_loading_excludes_lifecycle_hooks_from_provider_validation_failures(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "invalid-provider"
            write_runtime_module(
                plugin_dir,
                "runtime",
                "\n".join(
                    [
                        "async def on_ready(context):",
                        "    raise AssertionError('failed plugins must not be delivered')",
                        "",
                        "def register(context):",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "    context.provide_capability(",
                        "        provider_id='fixture.undeclared.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.invalid_provider_hook",
                entrypoint="runtime:register",
                provides=(),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.app_lifecycle_hooks, ())
        self.assertEqual(result.app_lifecycle_hook_handlers, ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.invalid_provider_hook")
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertIn("capability model.chat.infer is not declared", plugin_result.detail)

    def test_runtime_loading_reports_import_time_failure_without_active_provider(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            write_runtime_module(
                plugin_root / "runtime-inert",
                "activated_runtime",
                "raise AssertionError('fixture import boom')\n",
            )
            manifest_path = write_manifest(
                plugin_root / "runtime-inert" / "plugin.json",
                plugin_id="ai.branespace.fixture.runtime_inert",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
            )
            manifest = load_manifest(manifest_path)
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), manifest_path)
                append_activation_success(
                    SQLiteEventStore(connection),
                    manifest_path,
                    manifest,
                )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        plugin_result = result.plugin_results[0]
        self.assertEqual(plugin_result.plugin_id, "ai.branespace.fixture.runtime_inert")
        self.assertIs(
            plugin_result.state,
            PluginRuntimeLoadState.FAILED_IMPORT,
        )
        self.assertEqual(plugin_result.detail, "python runtime entrypoint import failed.")


def write_runtime_module(plugin_dir: Path, module_name: str, source: str) -> Path:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    module_path = plugin_dir / f"{module_name}.py"
    module_path.write_text(source, encoding="utf-8")
    return module_path


def write_runtime_package(
    plugin_dir: Path,
    package_name: str,
    module_name: str,
    source: str,
) -> Path:
    package_dir = plugin_dir / package_name
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    module_path = package_dir / f"{module_name}.py"
    module_path.write_text(source, encoding="utf-8")
    return module_path


def runtime_result_for_single_activated_plugin(
    *,
    runtime_source: str,
    provides: tuple[str, ...],
    requires: tuple[str, ...] = (),
    risk_class: str = "low",
    plugin_id: str = "ai.branespace.fixture.activated",
):
    from branespace.app.services.plugin_runtime import load_plugin_runtime_providers

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = ensure_home(root / ".branespace")
        plugin_root = root / "plugins"
        plugin_dir = plugin_root / "activated"
        write_runtime_module(plugin_dir, "activated_runtime", runtime_source)
        manifest_path = write_manifest(
            plugin_dir / "plugin.json",
            plugin_id=plugin_id,
            entrypoint="activated_runtime:register",
            provides=provides,
            requires=requires,
            risk_class=risk_class,
        )
        initialize_database(app_home)
        with closing(connect_database(database_path(app_home))) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            events = SQLiteEventStore(connection)
            install_enabled(lifecycle, manifest_path)
            append_activation_success(events, manifest_path, load_manifest(manifest_path))

        return load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(plugin_root,),
        )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    entrypoint: str | None,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    risk_class: str = "low",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    entrypoints = {"web": "fixture.web:mount"} if entrypoint is None else {"python": entrypoint}
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints,
                "capabilities": {
                    "provides": [
                        {"name": capability_name, "risk_class": risk_class}
                        for capability_name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )
    return path


def load_manifest(path: Path) -> PluginManifest:
    return PluginManifest.from_mapping(loads(path.read_text(encoding="utf-8")))


def assert_no_plugin_origin_modules(
    module_names: tuple[str, ...],
    plugin_dirs: tuple[Path, ...],
) -> None:
    plugin_roots = tuple(path.resolve() for path in plugin_dirs)
    for module_name in module_names:
        module = sys.modules.get(module_name)
        if module is None:
            continue
        module_file = getattr(module, "__file__", None)
        if module_file is None:
            continue
        module_path = Path(module_file).resolve()
        for plugin_root in plugin_roots:
            try:
                module_path.relative_to(plugin_root)
            except ValueError:
                continue
            raise AssertionError(f"{module_name} remains loaded from {plugin_root}")


def install_enabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )
    lifecycle.update_state(plugin_id=manifest.id, state=PluginLifecycleState.ENABLED)


def append_activation_success(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        },
    )
