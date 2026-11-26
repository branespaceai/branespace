from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.models.inference import (
    MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
    MODEL_INFER_PRIMARY_PROVIDER_ROLE,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderBindingContextBinding,
    invoke_model_inference_with_trace,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    grant_model_infer,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"


class PublishedBoundModelCurrentnessTests(unittest.TestCase):
    def test_child_construction_uses_captured_metadata_without_storage(self):
        with _mounted_bound_fixture() as fixture:
            child = _reseal_without_storage(fixture)
            self.assertEqual(child, fixture.child)
            self.assertIs(child._runtime_snapshot, fixture.child._runtime_snapshot)
            self.assertEqual(
                child._publication._state.cursor,
                fixture.child._publication._state.publication.cursor,
            )
            self.assertEqual(fixture.provider_call_count, 0)

    def test_inert_child_does_not_authorize_a_revoked_or_disabled_provider(self):
        from tests.integration.models.inference.test_bound_model_inference_invocations import (
            _invoke,
            _model_events,
            _revoke,
        )

        for change in ("grant", "runtime"):
            with self.subTest(change=change), _mounted_bound_fixture() as fixture:
                if change == "grant":
                    _revoke(fixture)
                else:
                    disable_plugin(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        plugin_id=fixture.child.provider.provider_plugin_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                child = _reseal_without_storage(fixture)
                result = _invoke(replace(fixture, child=child))
                self.assertIn(result.invocation_state, ("authority_denied", "unavailable"))
                self.assertEqual(fixture.provider_call_count, 0)
                self.assertEqual(_model_events(fixture), ())

    def test_combined_authority_read_keeps_original_frontier_and_rejects_changeback(self):
        from branespace.app.services.extensions.management.lifecycle.commands import enable_plugin
        from tests.integration.models.inference.test_bound_model_inference_invocations import (
            _grant,
            _invoke,
            _revoke,
        )

        with _mounted_bound_fixture() as fixture:
            participant = fixture.child._publication
            original_cursor = participant._state.cursor
            self.assertEqual(_invoke(fixture).invocation_state, "succeeded")
            self.assertEqual(participant._state.cursor, original_cursor)

            def regrant():
                _revoke(fixture)
                _grant(fixture)

            self.assertEqual(_invoke(fixture, checkpoint=regrant).invocation_state, "succeeded")

            def changeback():
                options = dict(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    plugin_id=fixture.child.caller_activation.plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                disable_plugin(**options)
                enable_plugin(**options)

            self.assertEqual(
                _invoke(fixture, checkpoint=changeback).invocation_state, "unavailable"
            )
            self.assertEqual(fixture.provider_call_count, 2)
            self.assertEqual(participant._state.cursor, original_cursor)

    def test_participant_or_generation_close_during_grant_acquisition_prevents_egress(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )
        from tests.integration.models.inference.test_bound_model_inference_invocations import (
            _invoke,
            _model_events,
        )

        store = SQLiteScopedPermissionGrantStore
        original = store.get_current_with_event_revision
        for close in ("participant", "generation"):
            with self.subTest(close=close), _mounted_bound_fixture() as fixture:
                participant = fixture.child._publication

                def acquire_then_close(
                    session, *, close=close, participant=participant, **selectors
                ):
                    record = original(session, **selectors)
                    if close == "participant":
                        participant._state.close()
                    else:
                        asyncio.run(participant._mounted.stop())
                    return record

                with patch.object(store, "get_current_with_event_revision", acquire_then_close):
                    self.assertEqual(_invoke(fixture).invocation_state, "unavailable")
                self.assertEqual(fixture.provider_call_count, 0)
                self.assertEqual(_model_events(fixture), ())


def _reseal_without_storage(fixture):
    from branespace.app.services.models.inference.bound_invocations import (
        _preseal_model_inference_child,
    )

    original = fixture.child
    provider = original._storage_provider
    with ExitStack() as patches:
        patches.enter_context(
            patch.object(
                type(provider.connection_owner),
                "_connection",
                side_effect=AssertionError("Inert model child borrowed a database connection"),
            )
        )
        for name in ("session", "phase_session", "_resource_read_phase"):
            if hasattr(type(provider), name):
                patches.enter_context(
                    patch.object(
                        type(provider),
                        name,
                        side_effect=AssertionError("Inert model child acquired storage"),
                    )
                )
        return _preseal_model_inference_child(
            caller_activation=original.caller_activation,
            provider=original.provider,
            provider_activation=original.provider_activation,
            provider_contract=original.provider_contract,
            authority_scope=original.authority_scope,
            loading_result=original._runtime_snapshot,
            app_home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            mounted_runtime=original._publication._mounted,
            storage_provider=provider,
        )


@contextmanager
def _mounted_bound_fixture():
    from branespace.app.services.extensions.runtime import mount_plugin_runtime
    from branespace.app.services.models.inference.bound_invocations import (
        _preseal_model_inference_child,
    )
    from tests.integration.models.inference.test_bound_model_inference_invocations import (
        _build_fixture,
    )

    with tempfile.TemporaryDirectory() as directory:
        fixture = _build_fixture(Path(directory))
        with load_plugin_runtime_providers(
            home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
        ) as runtime:
            mounted = mount_plugin_runtime(
                home=fixture.app_home, source_roots=(fixture.source_root,), loading_result=runtime
            )
            try:
                original = fixture.child
                child = _preseal_model_inference_child(
                    caller_activation=original.caller_activation,
                    provider=original.provider,
                    provider_activation=original.provider_activation,
                    provider_contract=original.provider_contract,
                    authority_scope=original.authority_scope,
                    loading_result=runtime,
                    app_home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    mounted_runtime=mounted,
                    storage_provider=runtime._publication_metadata.storage_provider,
                )
                yield replace(fixture, child=child)
            finally:
                asyncio.run(mounted.stop())


class ModelInferenceInvocationTests(unittest.TestCase):
    def test_prepared_model_invocation_revalidates_downstream_binding_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            disable_plugin(
                home=app_home,
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            prepared = replace(
                prepared,
                runtime_loading_result=load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                ),
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_handlerless_downstream_binding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                requires_model_infer=True,
                context_aware_binding_context=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                handlerless=True,
            )
            prepared = replace(
                prepared,
                runtime_loading_result=load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                ),
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_downstream_binding_requires_context_aware_primary_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "unavailable")
            self.assertEqual(
                invocation.invocation_reason,
                "capability admission unavailable.",
            )
            self.assertEqual(
                invocation.preparation.preflight.runtime_failed_provider_validation_count,
                1,
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_deactivated_primary_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
            )
            prepared = replace(
                prepared,
                runtime_loading_result=load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                ),
            )
            result = invoke_prepared_model_inference_provider(prepared)

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertEqual(
                result.invocation_reason,
                "model authority scope unavailable",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_mismatched_binding_primary(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            forged_primary = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                provider_plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            forged_prepared = replace(
                prepared,
                operation_binding_context=ModelInferenceProviderBindingContext(
                    state="ready",
                    downstream_required=False,
                    execution_profile=None,
                    binding_digest="sha256:" + ("0" * 64),
                    primary=forged_primary,
                    downstream=None,
                    bindings=(forged_primary,),
                ),
            )

            result = invoke_prepared_model_inference_provider(forged_prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_prepared_model_invocation_rejects_self_recursive_binding_context(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            prepared = prepare_model_inference_provider_invocation(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            primary = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_PRIMARY_PROVIDER_ROLE,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            downstream = ModelInferenceProviderBindingContextBinding(
                role=MODEL_INFER_DOWNSTREAM_PROVIDER_ROLE,
                provider_id=MODEL_PROVIDER_ID,
                provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
            )
            forged_prepared = replace(
                prepared,
                operation_binding_context=ModelInferenceProviderBindingContext(
                    state="ready",
                    downstream_required=True,
                    execution_profile="model.infer.composite.single_hop.v1",
                    binding_digest="sha256:" + ("0" * 64),
                    primary=primary,
                    downstream=downstream,
                    bindings=(primary, downstream),
                ),
            )

            result = invoke_prepared_model_inference_provider(forged_prepared)

            self.assertEqual(result.invocation_state, "not_routed")
            self.assertEqual(
                result.invocation_reason,
                "prepared model invocation no longer matches current capability admission.",
            )
            self.assertFalse(call_log_path.exists())

    def test_explicit_undeclared_downstream_binding_fails_before_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "downstream provider binding is not declared for primary provider.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_handlerless_downstream_binding_fails_before_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            downstream_call_log_path = root / "downstream-model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                context_aware_binding_context=True,
                requires_model_infer=True,
            )
            write_model_provider_fixture(
                plugin_source_root,
                plugin_dir_name="downstream_model_provider",
                plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                call_log_path=downstream_call_log_path,
                handlerless=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            grant_model_infer(app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello context"),
                provider_id=MODEL_PROVIDER_ID,
                downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "not_routed")
            self.assertEqual(
                invocation.invocation_reason,
                "one or more model inference provider roles could not be bound.",
            )
            self.assertFalse(call_log_path.exists())
            self.assertFalse(downstream_call_log_path.exists())

    def test_invalid_model_infer_payload_short_circuits_before_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            payload = {
                "schema_version": 1,
                "input": [
                    {
                        "type": "image",
                        "text": "secret-token-123",
                    },
                ],
                "model": {"requested_model_id": "deterministic.echo"},
            }

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "payload_invalid")
            self.assertEqual(traced.trace_state, "skipped")
            self.assertIsNone(invocation.response_envelope)
            self.assertFalse(call_log_path.exists())
            self.assertNotIn("secret-token-123", invocation.invocation_reason)

    def test_invalid_model_infer_response_maps_to_response_invalid_without_secret_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                invalid_response=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello model"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "response_invalid")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assertIsNone(invocation.response_envelope)
            self.assertIsNotNone(invocation.response_error)
            self.assertNotIn("secret-token-123", invocation.invocation_reason)
            self.assertNotIn("secret-token-123", invocation.response_error or "")
            traces = list_capability_invocation_traces(
                storage_provider=sqlite_storage_provider(app_home), home=app_home
            )
            trace = traces.traces[-1]
            self.assertEqual(trace.invocation_state, "response_invalid")
            self.assertNotIn("secret-token-123", trace.response_error or "")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)


if __name__ == "__main__":
    unittest.main()
