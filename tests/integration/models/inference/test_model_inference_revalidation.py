from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    delegated_model_inputs,
    grant_model_infer,
    install_delegation_fixtures,
    install_single_model,
    model_inputs,
    model_request,
    write_model_provider_fixture,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"


class PublishedBoundModelCurrentnessTests(unittest.TestCase):
    pass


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
    from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
    from branespace.app.services.models.inference.bound_invocations import (
        _preseal_model_inference_child,
    )
    from tests.integration.models.inference.test_bound_model_inference_invocations import (
        _build_fixture,
    )

    with tempfile.TemporaryDirectory() as directory:
        fixture = _build_fixture(Path(directory))
        mounted = load_and_mount_plugin_runtime(
            home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
        )
        try:
            runtime = mounted.loading_result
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
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app_home = initialized_home(root)
        self.plugin_source_root = root / "plugins"
        self.call_log_path = root / "model-provider-calls.log"
        self.downstream_call_log_path = root / "downstream-model-provider-calls.log"

    def _delegated_inputs(self):
        return delegated_model_inputs(self.app_home, self.plugin_source_root, "hello context")

    def _install_delegation(
        self, *, context_aware=True, requires_model_infer=True, handlerless_downstream=False
    ):
        write_model_provider_fixture(
            self.plugin_source_root,
            call_log_path=self.call_log_path,
            context_aware_binding_context=context_aware,
            requires_model_infer=requires_model_infer,
        )
        install_delegation_fixtures(
            self.app_home,
            self.plugin_source_root,
            self.downstream_call_log_path,
            handlerless=handlerless_downstream,
        )
        grant_model_infer(self.app_home)

    def _prepare_delegated(self, runtimes: ExitStack):
        self._install_delegation()
        grant_model_infer(self.app_home, caller_plugin_id=MODEL_PROVIDER_PLUGIN_ID)
        prepared = prepare_model_inference_provider_invocation(**self._delegated_inputs())
        runtimes.enter_context(prepared.runtime_loading_result)
        return prepared

    def _assert_binding_rejected(self, result, state, reason):
        self.assertEqual(result.invocation_state, state)
        self.assertEqual(result.invocation_reason, reason)
        self.assertFalse(self.call_log_path.exists())
        self.assertFalse(self.downstream_call_log_path.exists())

    def _assert_stale_binding(self, prepared):
        self._assert_binding_rejected(
            invoke_prepared_model_inference_provider(prepared),
            "not_routed",
            "prepared model invocation no longer matches current capability admission.",
        )

    def _assert_downstream_ready(self, prepared):
        runtime = prepared.runtime_loading_result
        self.assertIn(
            DOWNSTREAM_MODEL_PROVIDER_ID,
            runtime.active_capabilities.providers_for(MODEL_INFER_CAPABILITY_NAME),
        )
        self.assertIn(
            DOWNSTREAM_MODEL_PROVIDER_ID,
            [handler.provider_id for handler in runtime.provider_handlers],
        )

    def _reload_with_prepared_storage(self, prepared, runtimes: ExitStack):
        runtime = load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=(self.plugin_source_root,),
            storage_provider=prepared._storage_provider,
        )
        return replace(prepared, runtime_loading_result=runtimes.enter_context(runtime))

    def test_invalid_model_infer_response_maps_to_response_invalid_without_secret_leakage(
        self,
    ) -> None:
        install_single_model(
            self.app_home, self.plugin_source_root, self.call_log_path, invalid_response=True
        )
        grant_model_infer(self.app_home)

        traced = invoke_model_inference_with_trace(
            **model_inputs(self.app_home, self.plugin_source_root, model_request("hello model"))
        )

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "response_invalid")
        self.assertEqual(traced.trace_state, "recorded")
        self.assertEqual(self.call_log_path.read_text(encoding="utf-8"), "called\n")
        self.assertIsNone(invocation.response_envelope)
        self.assertIsNotNone(invocation.response_error)
        self.assertNotIn("secret-token-123", invocation.invocation_reason)
        self.assertNotIn("secret-token-123", invocation.response_error or "")
        traces = list_capability_invocation_traces(
            storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
        )
        trace = traces.traces[-1]
        self.assertEqual(trace.invocation_state, "response_invalid")
        self.assertNotIn("secret-token-123", trace.response_error or "")
        self.assertFalse(trace.payload_persisted)
        self.assertFalse(trace.response_data_persisted)


if __name__ == "__main__":
    unittest.main()
