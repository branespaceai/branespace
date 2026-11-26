from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.app.services.agents.tools.native.bound_invocations import (
    BoundImageGenerationInvocationResult,
    BoundWebSearchInvocationResult,
    _CurrentNativeTool,
    _CurrentNativeToolState,
    _exact_grant_state,
    _inspect_current_native_tool,
    _prepared_matches_exact,
    invoke_bound_image_generation,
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
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.capabilities.invocation_traces.commands import (
    _dedicated_non_generic_trace_capability_name,
)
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
    ScopedPermissionGrantStatus,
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
    WEB_SEARCH_MAX_SOURCES,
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
    def test_image_success_uses_host_bound_model_and_exact_provider_trace(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        captured: dict[str, object] = {}

        def invoke_membrane(**kwargs):
            captured.update(kwargs)
            self.assertIsNone(kwargs["pre_handler_check"]())
            return _provider_result(kwargs, data=_image_response(prepared))

        current = _current(prepared)
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=current,
            ) as inspect_current,
            patch.object(
                bound_invocations,
                "_invoke_provider_handler_membrane",
                side_effect=invoke_membrane,
            ),
        ):
            result = invoke_bound_image_generation(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                invocation_id=_IMAGE_INVOCATION_ID,
                bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                prompt="Draw one blue circle.",
                display_name="circle.png",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
            )

        self.assertIs(type(result), BoundImageGenerationInvocationResult)
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertIsNotNone(result.response)
        assert result.response is not None
        self.assertEqual(result.response.content, _PNG_BYTES)
        request = captured["request_envelope"]
        self.assertEqual(request.invocation_id, _IMAGE_INVOCATION_ID)
        self.assertEqual(request.payload["prompt"], "Draw one blue circle.")
        self.assertEqual(request.payload["display_name"], "circle.png")
        self.assertEqual(request.payload["model"], {"requested_model_id": _MODEL_ID})
        self.assertEqual(request.payload["generation"], {})
        self.assertEqual(request.payload["metadata"], {})
        self.assertTrue(captured["enforce_bound_connection_type"])
        self.assertEqual(captured["bound_connection_type_id"], _CONNECTION_TYPE_ID)
        self.assertTrue(captured["provider_exception_is_outcome_unknown"])
        self.assertEqual(inspect_current.call_count, 2)
        self.assertNotIn("Draw one blue circle.", repr(result))

    def test_web_success_fixes_host_model_and_maximum_source_bound(self) -> None:
        prepared = _prepared(WEB_SEARCH_CAPABILITY_NAME)
        captured: dict[str, object] = {}

        def invoke_membrane(**kwargs):
            captured.update(kwargs)
            self.assertIsNone(kwargs["pre_handler_check"]())
            return _provider_result(kwargs, data=_web_response(prepared))

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=_current(prepared),
            ),
            patch.object(
                bound_invocations,
                "_invoke_provider_handler_membrane",
                side_effect=invoke_membrane,
            ),
        ):
            result = invoke_bound_web_search(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                invocation_id=_WEB_INVOCATION_ID,
                bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                query="What changed?",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
            )

        self.assertIs(type(result), BoundWebSearchInvocationResult)
        self.assertEqual(result.invocation_state, "succeeded")
        assert result.response is not None
        self.assertEqual(result.response.answer, "A bounded answer.")
        request = captured["request_envelope"]
        self.assertEqual(request.invocation_id, _WEB_INVOCATION_ID)
        self.assertEqual(request.payload["query"], "What changed?")
        self.assertEqual(request.payload["model"], {"requested_model_id": _MODEL_ID})
        self.assertEqual(request.payload["search"], {"max_sources": WEB_SEARCH_MAX_SOURCES})
        self.assertEqual(request.payload["metadata"], {})

    def test_mismatched_provider_trace_is_a_known_invalid_response(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)

        def invoke_membrane(**kwargs):
            self.assertIsNone(kwargs["pre_handler_check"]())
            return _provider_result(
                kwargs,
                data=_image_response(prepared, trace_provider_id="wrong.provider"),
            )

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=_current(prepared),
            ),
            patch.object(
                bound_invocations,
                "_invoke_provider_handler_membrane",
                side_effect=invoke_membrane,
            ),
        ):
            result = invoke_bound_image_generation(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                invocation_id=_IMAGE_INVOCATION_ID,
                bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                prompt="Draw safely.",
                display_name="circle.png",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
            )

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertIsNone(result.response)

    def test_web_provider_plugin_trace_must_match_bound_route(self) -> None:
        prepared = _prepared(WEB_SEARCH_CAPABILITY_NAME)

        def invoke_membrane(**kwargs):
            self.assertIsNone(kwargs["pre_handler_check"]())
            return _provider_result(
                kwargs,
                data=_web_response(prepared, trace_provider_plugin_id="wrong.plugin"),
            )

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=_current(prepared),
            ),
            patch.object(
                bound_invocations,
                "_invoke_provider_handler_membrane",
                side_effect=invoke_membrane,
            ),
        ):
            result = invoke_bound_web_search(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                invocation_id=_WEB_INVOCATION_ID,
                bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                query="Search safely.",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
            )

        self.assertEqual(result.invocation_state, "response_invalid")
        self.assertIsNone(result.response)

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
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=_current(prepared),
            ),
            patch.object(
                bound_invocations,
                "_invoke_provider_handler_membrane",
                side_effect=invoke_membrane,
            ),
        ):
            result = invoke_bound_web_search(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                invocation_id=_WEB_INVOCATION_ID,
                bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                query="Search once.",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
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
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                invocation_id=_WEB_INVOCATION_ID,
                bound_agent_provider_plugin_id=_CALLER_PLUGIN_ID,
                caller_plugin_id=_CALLER_PLUGIN_ID,
                query="Search once.",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                vault=None,
                pre_provider_revalidation=lambda: None,
            )

        self.assertEqual(calls, 1)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertEqual(result.provider_failure_code, "provider_failed")
        self.assertIsNone(result.response)

    def test_invocation_requires_canonical_move_id_and_bound_agent_caller(self) -> None:
        prepared = _prepared(WEB_SEARCH_CAPABILITY_NAME)
        common = {
            "app_home": Path("/tmp/example-home"),
            "plugin_source_roots": (),
            "mounted_runtime": object.__new__(MountedPluginRuntime),
            "prepared": prepared,
            "bound_agent_provider_plugin_id": _CALLER_PLUGIN_ID,
            "query": "Search safely.",
            "command_origin": LOCAL_HTTP_COMMAND_ORIGIN,
            "vault": None,
            "pre_provider_revalidation": lambda: None,
        }
        invalid_id = invoke_bound_web_search(
            **common,
            invocation_id="22222222-2222-4222-8222-22222222222A",
            caller_plugin_id=_CALLER_PLUGIN_ID,
        )
        wrong_caller = invoke_bound_web_search(
            **common,
            invocation_id=_WEB_INVOCATION_ID,
            caller_plugin_id="example.unbound.agent",
        )

        self.assertEqual(invalid_id.invocation_state, "request_invalid")
        self.assertEqual(wrong_caller.invocation_state, "authority_denied")

        for remote in (None, object()):
            with self.subTest(remote=type(remote).__name__):
                unowned = invoke_bound_web_search(
                    **(common | {"command_origin": "remote.channel"}),
                    invocation_id=_WEB_INVOCATION_ID,
                    caller_plugin_id=_CALLER_PLUGIN_ID,
                    remote=remote,
                )
                self.assertEqual(unowned.invocation_state, "unavailable")

    def test_currentness_requires_same_route_options_handler_and_exact_grant(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        runtime = _runtime(prepared)
        mounted = object.__new__(MountedPluginRuntime)
        with (
            patch.object(
                MountedPluginRuntime,
                "loading_result_for_host",
                return_value=runtime,
            ),
            patch.object(
                bound_invocations,
                "runtime_admission_unavailable_reason",
                return_value=None,
            ),
            patch.object(
                bound_invocations,
                "prepare_sequential_native_tool",
                return_value=prepared,
            ) as prepare,
            patch.object(
                bound_invocations,
                "_exact_grant_state",
                return_value=_CurrentNativeToolState.READY,
            ) as grant,
        ):
            current = _inspect_current_native_tool(
                app_home=Path("/tmp/example-home"),
                plugin_source_roots=(),
                mounted_runtime=mounted,
                prepared=prepared,
                caller_plugin_id=_CALLER_PLUGIN_ID,
            )

        self.assertIs(current.state, _CurrentNativeToolState.READY)
        self.assertIs(current.prepared, prepared)
        self.assertIs(current.runtime, runtime)
        self.assertFalse(
            runtime.active_capabilities.plugin_requires(
                _CALLER_PLUGIN_ID,
                IMAGE_GENERATE_CAPABILITY_NAME,
            )
        )
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(grant.call_count, 1)

        drifted = replace(
            prepared,
            resolved=replace(
                prepared.resolved,
                handler=ProviderHandlerReference(
                    provider_id=prepared.resolved.provider.provider_id,
                    provider_plugin_id=_PROVIDER_PLUGIN_ID,
                    capability_name=IMAGE_GENERATE_CAPABILITY_NAME,
                    handler=_different_handler,
                ),
            ),
        )
        self.assertFalse(_prepared_matches_exact(drifted, prepared))

    def test_native_tool_binding_accepts_exact_contract_and_sidecar_fields(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        binding = prepared.binding.payload

        self.assertEqual(binding["contract_id"], IMAGE_GENERATE_CONTRACT_ID)
        self.assertEqual(binding["runtime_sidecar_contract_id"], IMAGE_GENERATE_CONTRACT_ID)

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
                session = Mock(
                    scoped_permissions=Mock(
                        get_current_with_event_revision=Mock(return_value=(record, 1))
                    )
                )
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

    def test_scoped_grant_and_generic_surfaces_are_exactly_closed(self) -> None:
        for capability_name in (IMAGE_GENERATE_CAPABILITY_NAME, WEB_SEARCH_CAPABILITY_NAME):
            with self.subTest(capability_name=capability_name):
                prepared = _prepared(capability_name)
                record = ScopedPermissionGrantRecord(
                    caller_plugin_id=_CALLER_PLUGIN_ID,
                    capability_name=capability_name,
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=prepared.authority_scope.schema_id,
                    authority_scope=prepared.authority_scope.payload,
                    authority_scope_digest=prepared.authority_scope.digest,
                    granted_by="local-operator",
                    granted_at="2026-08-29T00:00:00Z",
                )
                with patch.object(
                    bound_invocations,
                    "profile_read_session",
                    return_value=nullcontext(
                        Mock(
                            scoped_permissions=Mock(
                                get_current_with_event_revision=Mock(return_value=(record, 1)),
                            )
                        )
                    ),
                ):
                    self.assertIs(
                        _exact_grant_state(
                            app_home=Path("/tmp/example-home"),
                            caller_plugin_id=_CALLER_PLUGIN_ID,
                            prepared=prepared,
                        ),
                        _CurrentNativeToolState.READY,
                    )
                revoked = replace(
                    record,
                    status=ScopedPermissionGrantStatus.REVOKED,
                    revoked_by="local-operator",
                    revoked_at="2026-08-29T00:01:00Z",
                )
                with patch.object(
                    bound_invocations,
                    "profile_read_session",
                    return_value=nullcontext(
                        Mock(
                            scoped_permissions=Mock(
                                get_current_with_event_revision=Mock(return_value=(revoked, 1)),
                            )
                        )
                    ),
                ):
                    self.assertIs(
                        _exact_grant_state(
                            app_home=Path("/tmp/example-home"),
                            caller_plugin_id=_CALLER_PLUGIN_ID,
                            prepared=prepared,
                        ),
                        _CurrentNativeToolState.DENIED,
                    )
                self.assertIsNotNone(
                    generic_capability_invocation_unsupported_reason(capability_name)
                )
                denied = CapabilityProviderInvocationResult(
                    app_home=None,
                    command_name="test",
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    command_allowed=False,
                    command_reason="test",
                    caller_plugin_id=_CALLER_PLUGIN_ID,
                    capability_name=capability_name,
                    requested_provider_id=None,
                    invocation_state="command_denied",
                    invocation_reason="test",
                    preparation=None,
                    request_envelope=None,
                    response_envelope=None,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )
                self.assertEqual(
                    _dedicated_non_generic_trace_capability_name(denied),
                    capability_name,
                )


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
