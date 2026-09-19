from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.permissions import RiskClass


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_entrypoint_imports_use_process_local_lock(self) -> None:
        import threading

        from branespace.app.services.extensions.runtime.loading import commands

        self.assertIsInstance(commands._PLUGIN_RUNTIME_IMPORT_LOCK, type(threading.RLock()))

    def test_handler_ready_registry_requires_exactly_one_handler_identity(self) -> None:
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.observer")

        self.assertFalse(hasattr(context, "record_observation"))

    def test_registration_context_rejects_unknown_app_lifecycle_signal(self) -> None:
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        with self.assertRaises(ValueError):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name="app.lifecycle.before_start",
            )

        self.assertEqual(context.app_lifecycle_hook_descriptors, ())

    def test_registration_context_rejects_duplicate_app_lifecycle_hook_ids(self) -> None:
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import RuntimeRegistrationContext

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
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult

        result = PluginRuntimeLoadingResult.empty()

        self.assertEqual(result.plugin_results, ())
        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())

    def test_record_plugin_runtime_observation_appends_fixed_event(self) -> None:
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
        from branespace.app.services.extensions.runtime import (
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
