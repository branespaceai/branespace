from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.app.services.agents.tools.native.bound_invocations import (
    _CurrentNativeTool,
    _CurrentNativeToolState,
    invoke_bound_web_search,
)
from branespace.app.services.agents.tools.native.provider_options import (
    ResolvedAgentToolProviderOption,
)
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOption,
    AgentToolProviderOptionsResolverReference,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID,
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
    IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID,
    IMAGE_GENERATE_REQUEST_SCHEMA_ID,
    IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
    WEB_SEARCH_REQUEST_SCHEMA_ID,
    WEB_SEARCH_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

_CALLER_PLUGIN_ID = "ai.branespace.core.agentic_engine"
_PROVIDER_PLUGIN_ID = "example.provider"
_MODEL_ID = "native-model-v1"
_IMAGE_INVOCATION_ID = "11111111-1111-4111-8111-111111111111"
_WEB_INVOCATION_ID = "22222222-2222-4222-8222-222222222222"
_MANIFEST_DIGEST = "sha256:" + ("a" * 64)
_RUNTIME_REVISION = "sha256:" + ("b" * 64)
_CONNECTION_TYPE_ID = "example.provider.api"


class BoundNativeToolInvocationTests(unittest.TestCase):
    def test_provider_timeout_result_remains_outcome_unknown(self) -> None:
        prepared = _prepared(WEB_SEARCH_CAPABILITY_NAME)

        def invoke_membrane(**kwargs):
            self.assertIsNone(kwargs["pre_handler_check"]())
            return _provider_result(
                kwargs,
                state="provider_failed",
                provider_failure_code="transport_failed",
            )

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            _mock_provider(_current(prepared), invoke_membrane),
        ):
            result = invoke_bound_web_search(
                **_invocation_args(tmpdir, prepared),
                invocation_id=_WEB_INVOCATION_ID,
                query="Search once.",
            )

        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertEqual(result.provider_failure_code, "transport_failed")
        self.assertIsNone(result.response)

    def test_provider_exception_is_single_dispatch_outcome_unknown(self) -> None:
        calls = 0

        def raising_handler(request, context):
            nonlocal calls
            del request, context
            calls += 1
            raise RuntimeError("private provider failure")

        original = _prepared(WEB_SEARCH_CAPABILITY_NAME)
        prepared = replace(
            original,
            resolved=replace(
                original.resolved,
                handler=ProviderHandlerReference(
                    provider_id=original.resolved.provider.provider_id,
                    provider_plugin_id=_PROVIDER_PLUGIN_ID,
                    capability_name=WEB_SEARCH_CAPABILITY_NAME,
                    handler=raising_handler,
                ),
            ),
        )
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=_current(prepared),
            ),
        ):
            result = invoke_bound_web_search(
                **_invocation_args(tmpdir, prepared),
                invocation_id=_WEB_INVOCATION_ID,
                query="Search once.",
            )

        self.assertEqual(calls, 1)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertEqual(result.provider_failure_code, "provider_failed")
        self.assertIsNone(result.response)

    def test_sequential_metadata_currentness_uses_supplied_grant_rows_without_options_callback(
        self,
    ):
        from types import SimpleNamespace

        from branespace.app.services.agents.runs.sequential.execution.currentness import (
            runtime as checks,
        )
        from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
            SEQUENTIAL_EXECUTION_CURRENT,
            SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
        )

        for capability, field in (
            (IMAGE_GENERATE_CAPABILITY_NAME, "image_generation_binding"),
            (WEB_SEARCH_CAPABILITY_NAME, "web_search_binding"),
        ):
            with self.subTest(capability=capability):
                prepared = _prepared(capability)
                route = prepared.resolved
                runtime = replace(
                    _runtime(prepared),
                    agent_tool_authorities=(route.authority,),
                    activated_manifest_digests=(route.activation,),
                    provider_contract_sidecars=(route.contract,),
                    provider_handlers=(route.handler,),
                    agent_tool_provider_option_resolvers=(route.resolver,),
                )
                mounted = SimpleNamespace(loading_result=runtime)
                record = ScopedPermissionGrantRecord(
                    caller_plugin_id=_CALLER_PLUGIN_ID,
                    capability_name=capability,
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=prepared.authority_scope.schema_id,
                    authority_scope=prepared.authority_scope.payload,
                    authority_scope_digest=prepared.authority_scope.digest,
                    granted_by="local-operator",
                    granted_at="2026-08-29T00:00:00Z",
                )
                session = _grant_session(record)
                values = dict(
                    app_home=Path("/tmp/example-home"),
                    source_roots=(),
                    mounted_runtime=mounted,
                    binding=SimpleNamespace(
                        payload={
                            field: prepared.binding.payload,
                            "agent_provider_plugin_id": _CALLER_PLUGIN_ID,
                        }
                    ),
                    prepared=prepared,
                    binding_field=field,
                    storage_session=session,
                    transaction_scope=None,
                )
                with (
                    patch.object(
                        checks, "_require_mounted_runtime_current", return_value=runtime
                    ) as current,
                    patch.object(checks, "verify_plugin_runtime_artifact_stage"),
                    patch.object(
                        bound_invocations,
                        "profile_read_session",
                        side_effect=AssertionError("opened storage"),
                    ),
                    patch.object(
                        bound_invocations,
                        "prepare_sequential_native_tool",
                        side_effect=AssertionError("options callback"),
                    ),
                ):
                    self.assertIs(
                        checks._inspect_sequential_native_tool_runtime_currentness(**values),
                        SEQUENTIAL_EXECUTION_CURRENT,
                    )
                    self.assertIs(current.call_args.kwargs["storage_session"], session)
                    session.scoped_permissions.get_current_with_event_revision.return_value = (
                        None,
                        2,
                    )
                    self.assertIs(
                        checks._inspect_sequential_native_tool_runtime_currentness(**values),
                        SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
                    )


@contextmanager
def _mock_provider(current: _CurrentNativeTool, invoke_membrane):
    with (
        patch.object(
            bound_invocations, "_inspect_current_native_tool", return_value=current
        ) as inspect_current,
        patch.object(
            bound_invocations, "_invoke_provider_handler_membrane", side_effect=invoke_membrane
        ),
    ):
        yield inspect_current


def _invocation_args(tmpdir: str, prepared: PreparedSequentialNativeTool):
    return dict(
        app_home=Path(tmpdir),
        plugin_source_roots=(),
        mounted_runtime=object.__new__(MountedPluginRuntime),
        prepared=prepared,
        bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
        caller_plugin_id=_CALLER_PLUGIN_ID,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        vault=None,
        pre_provider_revalidation=lambda: None,
    )


def _grant_session(record: ScopedPermissionGrantRecord) -> Mock:
    read = Mock(return_value=(record, 1))
    return Mock(scoped_permissions=Mock(get_current_with_event_revision=read))


def _prepared(capability_name: str) -> PreparedSequentialNativeTool:
    if capability_name == IMAGE_GENERATE_CAPABILITY_NAME:
        provider_id = "example.provider.image"
        schema_id = SEQUENTIAL_IMAGE_GENERATION_BINDING_SCHEMA_ID
        contract_steward = IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID
        contract_id = IMAGE_GENERATE_CONTRACT_ID
        contract_digest = IMAGE_GENERATE_CONTRACT_DIGEST
        authority_type = ImageGenerationAuthorityScope
        binding_schema_version = 2
    else:
        provider_id = "example.provider.web"
        schema_id = SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID
        contract_steward = WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID
        contract_id = WEB_SEARCH_CONTRACT_ID
        contract_digest = WEB_SEARCH_CONTRACT_DIGEST
        authority_type = WebSearchAuthorityScope
        binding_schema_version = 1
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=capability_name,
        risk_class=RiskClass.HIGH,
    )
    authority = AgentToolProviderAuthorityDescriptor(
        provider_id=provider_id,
        provider_plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=capability_name,
        provider_class="cloud_api",
        data_egress_class="external_provider",
        connection_type_id=_CONNECTION_TYPE_ID,
    )
    activation = ActivatedPluginManifestDigest(
        plugin_id=_PROVIDER_PLUGIN_ID,
        manifest_digest=_MANIFEST_DIGEST,
        runtime_artifact_revision=_RUNTIME_REVISION,
    )
    contract = ProviderContractSidecarResult(
        provider_id=provider_id,
        provider_plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=capability_name,
        activated_manifest_digest=_MANIFEST_DIGEST,
        runtime_artifact_revision=_RUNTIME_REVISION,
        steward_plugin_id=contract_steward,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    option = AgentToolProviderOption(model_id=_MODEL_ID, availability="available")
    handler = ProviderHandlerReference(
        provider_id=provider_id,
        provider_plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=capability_name,
        handler=_handler,
    )
    resolver = AgentToolProviderOptionsResolverReference(
        provider_id=provider_id,
        provider_plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=capability_name,
        resolver=_resolver,
    )
    scope = authority_type.from_parts(
        provider_id=provider_id,
        provider_plugin_id=_PROVIDER_PLUGIN_ID,
        provider_class=authority.provider_class,
        model_id=_MODEL_ID,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    binding = SequentialNativeToolBinding(
        {
            "schema_id": schema_id,
            "schema_version": binding_schema_version,
            "capability_name": capability_name,
            "provider_id": provider_id,
            "provider_plugin_id": _PROVIDER_PLUGIN_ID,
            "model_id": _MODEL_ID,
            "activated_manifest_digest": _MANIFEST_DIGEST,
            "runtime_artifact_revision": _RUNTIME_REVISION,
            "contract_steward_plugin_id": contract_steward,
            "contract_id": contract_id,
            "contract_digest": contract_digest,
            "runtime_sidecar_steward_plugin_id": contract_steward,
            "runtime_sidecar_contract_id": contract_id,
            "runtime_sidecar_contract_digest": contract_digest,
            "provider_class": authority.provider_class,
            "data_egress_class": authority.data_egress_class,
            "connection_type_id": authority.connection_type_id,
            "authority_scope_schema_id": scope.schema_id,
            "authority_scope_digest": scope.digest,
        }
    )
    return PreparedSequentialNativeTool(
        binding=binding,
        authority_scope=scope,
        resolved=ResolvedAgentToolProviderOption(
            provider=provider,
            authority=authority,
            activation=activation,
            contract=contract,
            option=option,
            handler=handler,
            resolver=resolver,
        ),
    )


def _current(prepared: PreparedSequentialNativeTool) -> _CurrentNativeTool:
    return _CurrentNativeTool(
        _CurrentNativeToolState.READY,
        prepared=prepared,
        runtime=PluginRuntimeLoadingResult.empty(),
    )


def _runtime(prepared: PreparedSequentialNativeTool) -> PluginRuntimeLoadingResult:
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(
                _CALLER_PLUGIN_ID,
                required_capabilities=("model.infer",),
            ),
            ActivePluginDescriptor(_PROVIDER_PLUGIN_ID),
        ),
        providers=(prepared.resolved.provider,),
    )
    registry.seal()
    return PluginRuntimeLoadingResult(plugin_results=(), active_capabilities=registry)


def _provider_result(
    kwargs,
    *,
    data=None,
    state: str = "succeeded",
    provider_failure_code: str | None = None,
) -> CapabilityProviderInvocationResult:
    preparation = kwargs["preparation"]
    request = kwargs["request_envelope"]
    response = (
        CapabilityInvocationResponseEnvelope(
            invocation_id=request.invocation_id,
            provider_id=request.selected_provider_id,
            provider_plugin_id=request.selected_provider_plugin_id,
            capability_name=request.selected_capability_name,
            data=data,
        )
        if state == "succeeded"
        else None
    )
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=True,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state=state,
        invocation_reason="test provider result",
        preparation=preparation,
        request_envelope=request,
        response_envelope=response,
        provider_error_type=("ProviderError" if provider_failure_code else None),
        provider_error_reason=provider_failure_code,
        response_error=None,
    )


_PNG_BYTES = b"\x89PNG\r\n\x1a\nunit-test"


def _image_response(
    prepared: PreparedSequentialNativeTool,
    *,
    trace_provider_id: str | None = None,
):
    encoded = base64.b64encode(_PNG_BYTES).decode("ascii")
    binding = prepared.binding.payload
    return {
        "schema_version": 2,
        "image": {
            "display_name": "circle.png",
            "media_type": "image/png",
            "encoding": "base64_chunks",
            "data_base64_chunks": [encoded],
            "size_bytes": len(_PNG_BYTES),
            "sha256": "sha256:" + hashlib.sha256(_PNG_BYTES).hexdigest(),
        },
        "provider_trace": {
            "provider_id": trace_provider_id or binding["provider_id"],
            "provider_plugin_id": binding["provider_plugin_id"],
            "request_schema": IMAGE_GENERATE_REQUEST_SCHEMA_ID,
            "response_schema": IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
        },
    }


def _web_response(
    prepared: PreparedSequentialNativeTool,
    *,
    trace_provider_plugin_id: str | None = None,
):
    binding = prepared.binding.payload
    return {
        "schema_version": 1,
        "answer": "A bounded answer.",
        "sources": [{"url": "https://example.com/", "title": "Example"}],
        "provider_trace": {
            "provider_id": binding["provider_id"],
            "provider_plugin_id": trace_provider_plugin_id or binding["provider_plugin_id"],
            "request_schema": WEB_SEARCH_REQUEST_SCHEMA_ID,
            "response_schema": WEB_SEARCH_RESPONSE_SCHEMA_ID,
        },
    }


def _handler(request, context):
    del request, context
    return {}


def _different_handler(request, context):
    del request, context
    return {}


def _resolver(query, context):
    del query, context
    return {}


if __name__ == "__main__":
    unittest.main()
