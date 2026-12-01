from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    prepare_sequential_native_tool,
)
from branespace.app.services.agents.tools.native.provider_options import (
    list_available_agent_tool_provider_options,
    resolve_agent_tool_provider_option,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOptionsResolverReference,
    agent_tool_provider_options_query,
    validate_agent_tool_provider_options,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery

_PLUGIN_ID = "example.search.brave"
_PROVIDER_ID = "example.search.brave.web_search"
_TOOL_TARGET = "brave-llm-context-v1"
_MANIFEST_DIGEST = f"sha256:{'a' * 64}"
_RUNTIME_REVISION = f"sha256:{'b' * 64}"
_CONNECTION_TYPE_ID = "example.search.brave.api"
_SECRET_REF = "os:connection-brave-api-key"
_SECOND_SECRET_REF = "os:connection-brave-organization-token"

MODULE = "branespace.app.services.agents.tools.native.provider_options"


class AgentToolProviderOptionsTests(TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory()))

    def test_unverified_is_explicit_v2_metadata_and_never_legacy_support(self):
        payload = {
            "schema_id": "agent.tool.provider_options.v2",
            "schema_version": 2,
            "provider_id": _PROVIDER_ID,
            "provider_plugin_id": _PLUGIN_ID,
            "capability_name": WEB_SEARCH_CAPABILITY_NAME,
            "options": [{"model_id": "future.opaque.model", "availability": "unverified"}],
        }
        identity = dict(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=WEB_SEARCH_CAPABILITY_NAME,
        )
        result = validate_agent_tool_provider_options(payload, version=2, **identity)
        self.assertEqual(result.options[0].availability, "unverified")
        with self.assertRaises(ValueError):
            validate_agent_tool_provider_options(payload, **identity)
        payload.update(schema_id="agent.tool.provider_options.v1", schema_version=1)
        with self.assertRaises(ValueError):
            validate_agent_tool_provider_options(payload, **identity)
        self.assertEqual(
            agent_tool_provider_options_query(requested_model_id=None, version=2)["schema_id"],
            "agent.tool.provider_options.query.v2",
        )

    def test_lists_standalone_provider_target_without_leaf_model_coupling(self) -> None:
        captured_queries: list[dict[str, object]] = []
        runtime = _runtime(self.home, captured_queries)

        resolved = list_available_agent_tool_provider_options(
            home=self.home,
            plugin_source_roots=(),
            mounted_runtime=runtime,
            capability_name=WEB_SEARCH_CAPABILITY_NAME,
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
        )

        self.assertEqual(tuple(item.option.model_id for item in resolved), (_TOOL_TARGET,))
        self.assertEqual(len(captured_queries), 1)
        self.assertIsNone(captured_queries[0]["requested_model_id"])

    def test_exact_resolution_does_not_substitute_an_independent_target(self) -> None:
        runtime = _runtime(self.home, [])

        self.assertIsNone(
            resolve_agent_tool_provider_option(
                home=self.home,
                plugin_source_roots=(),
                mounted_runtime=runtime,
                capability_name=WEB_SEARCH_CAPABILITY_NAME,
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PLUGIN_ID,
                model_id="qwen3:8b",
            )
        )

    def test_omits_connection_bound_provider_when_required_secret_is_missing(self) -> None:
        captured_queries: list[dict[str, object]] = []
        runtime = _runtime(self.home, captured_queries, connection_type_id=_CONNECTION_TYPE_ID)
        vault = _PresenceOnlyVault(present_refs={SecretRef.parse(_SECRET_REF)})

        with _ready_connection():
            resolved = list_available_agent_tool_provider_options(
                home=self.home,
                plugin_source_roots=(),
                mounted_runtime=runtime,
                capability_name=WEB_SEARCH_CAPABILITY_NAME,
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PLUGIN_ID,
                vault=vault,
            )

        self.assertEqual(resolved, ())
        self.assertEqual(captured_queries, [])
        self.assertEqual(
            vault.inspected,
            [SecretRef.parse(_SECRET_REF), SecretRef.parse(_SECOND_SECRET_REF)],
        )

    def test_selects_connection_bound_provider_when_every_required_secret_exists(self) -> None:
        captured_queries: list[dict[str, object]] = []
        runtime = _runtime(self.home, captured_queries, connection_type_id=_CONNECTION_TYPE_ID)
        vault = _PresenceOnlyVault(
            present_refs={
                SecretRef.parse(_SECRET_REF),
                SecretRef.parse(_SECOND_SECRET_REF),
            }
        )

        with _ready_connection():
            resolved = list_available_agent_tool_provider_options(
                home=self.home,
                plugin_source_roots=(),
                mounted_runtime=runtime,
                capability_name=WEB_SEARCH_CAPABILITY_NAME,
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PLUGIN_ID,
                vault=vault,
            )

        self.assertEqual(tuple(item.option.model_id for item in resolved), (_TOOL_TARGET,))
        self.assertEqual(len(captured_queries), 1)
        self.assertEqual(
            vault.inspected,
            [SecretRef.parse(_SECRET_REF), SecretRef.parse(_SECOND_SECRET_REF)],
        )

    def test_captured_source_keeps_connection_settings_and_secret_presence_fresh(self) -> None:
        queries: list[dict[str, object]] = []
        runtime = _runtime(
            self.home, queries, connection_type_id=_CONNECTION_TYPE_ID, read_settings=True
        )
        source = SourcePluginDiscovery()
        vault = _PresenceOnlyVault(
            present_refs={SecretRef.parse(_SECRET_REF), SecretRef.parse(_SECOND_SECRET_REF)}
        )
        arguments = dict(
            home=self.home,
            plugin_source_roots=(),
            mounted_runtime=runtime,
            capability_name=WEB_SEARCH_CAPABILITY_NAME,
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            model_id=_TOOL_TARGET,
            vault=vault,
            _source_discovery=source,
            _activation_candidates=(),
        )
        context_module = "branespace.app.services.governance.connection_context.queries"
        with (
            _ready_connection() as (_, default, contract),
            patch(
                f"{context_module}.resolve_global_default_connection", return_value=default
            ) as context_default,
        ):
            self.assertIsNotNone(resolve_agent_tool_provider_option(**arguments))
            default.connection.settings = {"endpoint": "https://fixture.invalid/changed"}
            self.assertIsNotNone(resolve_agent_tool_provider_option(**arguments))
            vault.present_refs.remove(SecretRef.parse(_SECOND_SECRET_REF))
            self.assertIsNone(resolve_agent_tool_provider_option(**arguments))
        self.assertEqual(
            [query["settings"] for query in queries],
            [
                {"endpoint": "https://fixture.invalid/search"},
                {"endpoint": "https://fixture.invalid/changed"},
            ],
        )
        self.assertEqual(contract.call_count, 3)
        self.assertEqual(context_default.call_count, 2)
        for call in (*contract.call_args_list, *context_default.call_args_list):
            self.assertIs(call.kwargs["_source_discovery"], source)
            self.assertEqual(call.kwargs["_activation_candidates"], ())
        self.assertEqual(
            vault.inspected,
            [SecretRef.parse(_SECRET_REF), SecretRef.parse(_SECOND_SECRET_REF)] * 3,
        )

    def test_native_preparation_forwards_only_its_explicit_source_observation(self) -> None:
        runtime = _runtime(self.home, [])
        source = SourcePluginDiscovery()
        with patch(
            "branespace.app.services.agents.runs.sequential.callbacks.native.preparation.resolve_agent_tool_provider_option",
            return_value=None,
        ) as resolve:
            self.assertIsNone(
                prepare_sequential_native_tool(
                    home=self.home,
                    plugin_source_roots=(),
                    mounted_runtime=runtime,
                    capability_name=WEB_SEARCH_CAPABILITY_NAME,
                    provider_id=_PROVIDER_ID,
                    provider_plugin_id=_PLUGIN_ID,
                    model_id=_TOOL_TARGET,
                    _source_discovery=source,
                    _activation_candidates=(),
                )
            )
        self.assertEqual(resolve.call_count, 1)
        self.assertIs(resolve.call_args.kwargs["_source_discovery"], source)
        self.assertEqual(resolve.call_args.kwargs["_activation_candidates"], ())


def _runtime(
    home: Path,
    captured_queries: list[dict[str, object]],
    *,
    connection_type_id: str | None = None,
    read_settings: bool = False,
) -> MountedPluginRuntime:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        risk_class=RiskClass.HIGH,
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(_PLUGIN_ID),),
        providers=(provider,),
    )
    registry.seal()
    authority = AgentToolProviderAuthorityDescriptor(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        provider_class="cloud_api",
        data_egress_class="external_provider",
        connection_type_id=connection_type_id,
    )
    handler = ProviderHandlerReference(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        handler=_handler,
    )

    def resolver(query, context):
        captured = dict(query)
        if read_settings:
            captured["settings"] = dict(context.require_bound_connection_settings())
        captured_queries.append(captured)
        requested = query["requested_model_id"]
        options = (
            [{"model_id": _TOOL_TARGET, "availability": "available"}]
            if requested is None or requested == _TOOL_TARGET
            else []
        )
        return {
            "schema_id": "agent.tool.provider_options.v1",
            "schema_version": 1,
            "provider_id": _PROVIDER_ID,
            "provider_plugin_id": _PLUGIN_ID,
            "capability_name": WEB_SEARCH_CAPABILITY_NAME,
            "options": options,
        }

    resolver_reference = AgentToolProviderOptionsResolverReference(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=WEB_SEARCH_CAPABILITY_NAME,
        resolver=resolver,
    )
    loading_result = PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        agent_tool_authorities=(authority,),
        provider_handlers=(handler,),
        agent_tool_provider_option_resolvers=(resolver_reference,),
        activated_manifest_digests=(
            ActivatedPluginManifestDigest(
                plugin_id=_PLUGIN_ID,
                manifest_digest=_MANIFEST_DIGEST,
                runtime_artifact_revision=_RUNTIME_REVISION,
            ),
        ),
        provider_contract_sidecars=(
            ProviderContractSidecarResult(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PLUGIN_ID,
                capability_name=WEB_SEARCH_CAPABILITY_NAME,
                activated_manifest_digest=_MANIFEST_DIGEST,
                runtime_artifact_revision=_RUNTIME_REVISION,
                steward_plugin_id=WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=WEB_SEARCH_CONTRACT_ID,
                contract_digest=WEB_SEARCH_CONTRACT_DIGEST,
            ),
        ),
    )
    return mount_plugin_runtime(home=home, loading_result=loading_result, source_roots=())


@contextmanager
def _ready_connection():
    resolved_type = SimpleNamespace(
        plugin_id=_PLUGIN_ID,
        connection_type_id=_CONNECTION_TYPE_ID,
        required_secret_names=frozenset({"api_key", "organization_token"}),
    )
    default = SimpleNamespace(
        available=True,
        connection_type_id=_CONNECTION_TYPE_ID,
        connection=SimpleNamespace(
            connection_type_id=_CONNECTION_TYPE_ID,
            declaring_plugin_id=_PLUGIN_ID,
            settings={"endpoint": "https://fixture.invalid/search"},
            secret_refs={
                "api_key": _SECRET_REF,
                "organization_token": _SECOND_SECRET_REF,
            },
        ),
    )
    with (
        patch(
            f"{MODULE}.resolve_activated_connection_type", return_value=resolved_type
        ) as contract,
        patch(f"{MODULE}.resolve_global_default_connection", return_value=default),
    ):
        yield resolved_type, default, contract


class _PresenceOnlyVault:
    def __init__(self, *, present_refs: set[SecretRef]) -> None:
        self.present_refs = present_refs
        self.inspected: list[SecretRef] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.inspected.append(secret_ref)
        return secret_ref in self.present_refs

    def read_secret(self, secret_ref: SecretRef) -> Any:
        raise AssertionError(f"secret value must not be read: {secret_ref}")


def _handler(request, context):
    del request, context
    return None
