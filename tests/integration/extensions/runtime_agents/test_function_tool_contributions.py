from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_typed_tool_projection,
)
from branespace.app.services.extensions.runtime import (
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    materialize_function_tool_contributions,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    runtime_inspection_from_loading_result,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState, PluginManifest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.policy import POLICY_CHOICES
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
from tests.contract.tools.agent.test_policy_and_projections import contract_policy, package_payload
from tests.support.extensions.contract_sidecars import base_manifest_data, install_and_activate

STEWARD = "ai.branespace.fixture.documents"
PROVIDER_PLUGIN = "ai.branespace.fixture.document_reader"
PROVIDER = PROVIDER_PLUGIN + ".default"
PROJECTION = PROVIDER_PLUGIN + ".read_document"
DIGEST = "sha256:" + "1" * 64
RUNTIME_DIGEST = "sha256:" + "2" * 64


def declaration():
    return {
        "package": package_payload(),
        "model_authorable_fields": ["document_id", "include_title"],
        "model_disclosable_fields": ["text", "title"],
        "policy": {key: contract_policy().payload[key] for key in POLICY_CHOICES},
    }


def provider_declarations():
    family = AgentToolContractFamily.from_declaration(declaration(), steward_plugin_id=STEWARD)
    coordinates = {
        key: family.policy.payload[key]
        for key in (
            "capability_name",
            "contract_steward_plugin_id",
            "contract_id",
            "contract_digest",
        )
    }
    policy = (
        dict(declaration()["policy"])
        | coordinates
        | {
            "schema_id": "agent.tool.policy.v1",
            "schema_version": 1,
            "provider_id": PROVIDER,
            "provider_plugin_id": PROVIDER_PLUGIN,
            "source_class": "typed_capability",
            "risk_floor": "low",
            "contract_policy_digest": family.policy.digest,
        }
    )
    projection = coordinates | {
        "projection_id": PROJECTION,
        "provider_id": PROVIDER,
        "public_name": "Read document",
        "public_description": "Read an authorized local document.",
        "request_projection_digest": family.request_projection.digest,
        "response_projection_digest": family.response_projection.digest,
        "agent_tool_contract_policy_digest": family.policy.digest,
    }
    return family, policy, projection


def manifest_data(plugin_id, *, steward=False):
    family, _, _ = provider_declarations()
    capabilities = {
        "contracts": [package_payload()] if steward else [],
        "requires": [],
        "provides": [],
    }
    if not steward:
        capabilities["provides"] = [
            {
                "name": "document.read",
                "risk_class": "low",
                "contract_references": [
                    {
                        "steward_plugin_id": STEWARD,
                        "contract_id": "document.read.v1",
                        "contract_digest": family.policy.payload["contract_digest"],
                    }
                ],
            }
        ]
    result = base_manifest_data(
        plugin_id=plugin_id,
        plugin_type="feature" if steward else "provider",
        entrypoints={"python": "runtime:register"},
        capabilities=capabilities,
    )
    result["runtime_artifacts"] = ["runtime.py"]
    return result


def handle(request, context):
    raise AssertionError("Declaration admission must never invoke a tool.")


class FunctionToolContributionTests(unittest.TestCase):
    def fixture(self):
        family, policy, projection = provider_declarations()
        manifest = PluginManifest.from_mapping(manifest_data(PROVIDER_PLUGIN))
        activated = ActivatedPluginManifest(
            PROVIDER_PLUGIN,
            PROVIDER_PLUGIN,
            "0.1.0",
            "/fixture/plugin.json",
            DIGEST,
            manifest,
            RUNTIME_DIGEST,
        )
        context = RuntimeRegistrationContext(PROVIDER_PLUGIN)
        context.declare_agent_tool_policy(declaration=policy)
        context.declare_agent_tool_projection(declaration=projection)
        provider = ActiveCapabilityProviderDescriptor(
            PROVIDER, PROVIDER_PLUGIN, "document.read", "low"
        )
        sidecar = ProviderContractSidecarResult(
            PROVIDER,
            PROVIDER_PLUGIN,
            "document.read",
            DIGEST,
            RUNTIME_DIGEST,
            STEWARD,
            "document.read.v1",
            family.policy.payload["contract_digest"],
        )
        return activated, dict(
            context=context,
            providers=(provider,),
            handlers=(
                ProviderHandlerReference(PROVIDER, PROVIDER_PLUGIN, "document.read", handle),
            ),
            sidecars=(sidecar,),
        )

    def test_materialization_derives_policy_digest_after_exact_artifact_binding(self):
        activated, inputs = self.fixture()
        (contribution,) = materialize_function_tool_contributions(activated, **inputs)
        (policy,) = contribution.policies
        (projection,) = contribution.projections
        self.assertEqual(policy.payload["activated_manifest_digest"], DIGEST)
        self.assertEqual(policy.payload["runtime_artifact_revision"], RUNTIME_DIGEST)
        self.assertEqual(projection.payload["agent_tool_policy_digest"], policy.digest)

    def test_missing_handler_sidecar_or_artifact_prevents_the_whole_publication(self):
        activated, inputs = self.fixture()
        for field in ("providers", "handlers", "sidecars"):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                materialize_function_tool_contributions(activated, **(inputs | {field: ()}))
        with self.assertRaises(AgentToolContractValidationError):
            materialize_function_tool_contributions(
                replace(activated, runtime_artifact_revision=None), **inputs
            )
        with self.assertRaises(AgentToolContractValidationError):
            materialize_function_tool_contributions(
                replace(activated, manifest_digest=RUNTIME_DIGEST), **inputs
            )

    def test_missing_and_duplicate_declarations_do_not_publish_partial_tool_evidence(self):
        for name in ("_function_tool_projections", "_function_tool_policies"):
            for duplicate in (False, True):
                activated, inputs = self.fixture()
                collection = getattr(inputs["context"], name)
                collection.append(collection[0]) if duplicate else collection.clear()
                with (
                    self.subTest(field=name, duplicate=duplicate),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    materialize_function_tool_contributions(activated, **inputs)

    def test_provider_cannot_register_another_plugins_steward_family(self):
        family, _, _ = provider_declarations()
        with self.assertRaises(ValueError):
            RuntimeRegistrationContext(PROVIDER_PLUGIN).declare_agent_tool_contract(family=family)

    def test_packaged_runtime_publication_and_steward_disable_change_exact_projection(self):
        family, policy, projection = provider_declarations()
        steward_source = f"""
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
def register(context):
    family = AgentToolContractFamily.from_declaration({declaration()!r}, steward_plugin_id={STEWARD!r})
    context.declare_agent_tool_contract(family=family)
"""
        provider_source = f"""
def handle(request, context):
    raise AssertionError("Declaration admission must never invoke a tool.")
def register(context):
    context.provide_capability(
        provider_id={PROVIDER!r}, capability_name="document.read", risk_class="low", handler=handle,
    )
    context.declare_provider_contract(
        provider_id={PROVIDER!r}, steward_plugin_id={STEWARD!r}, contract_id="document.read.v1",
        contract_digest={family.policy.payload["contract_digest"]!r},
    )
    context.declare_agent_tool_policy(declaration={policy!r})
    context.declare_agent_tool_projection(declaration={projection!r})
"""
        with tempfile.TemporaryDirectory() as temp, ExitStack() as releases:
            app_home = ensure_home(Path(temp) / "home")
            initialize_selected_core(app_home)
            root = Path(temp).resolve() / "plugins"
            for plugin_id, source, steward in (
                (STEWARD, steward_source, True),
                (PROVIDER_PLUGIN, provider_source, False),
            ):
                folder = root / plugin_id
                folder.mkdir(parents=True)
                (folder / "runtime.py").write_text(source)
                raw = manifest_data(plugin_id, steward=steward)
                path = folder / "plugin.json"
                path.write_text(json.dumps(raw))
                manifest = PluginManifest.from_mapping(raw)
                snapshot = stage_plugin_runtime_artifacts(
                    app_home=app_home,
                    plugin_id=plugin_id,
                    source_root=folder,
                    artifact_paths=("runtime.py",),
                )
                install_and_activate(
                    app_home=app_home,
                    source_root=root,
                    manifest_path=path,
                    manifest=manifest,
                    runtime_artifact_revision=snapshot.runtime_artifact_revision,
                )
            runtime = releases.enter_context(
                load_plugin_runtime_providers(home=app_home, plugin_source_roots=(root,))
            )
            self.assertEqual(
                {item.plugin_id: item.state for item in runtime.plugin_results},
                {STEWARD: "loaded", PROVIDER_PLUGIN: "loaded"},
            )
            evidence = resolve_typed_tool_projection(runtime, projection_id=PROJECTION)
            self.assertEqual(evidence.family.policy.digest, family.policy.digest)
            self.assertEqual(evidence.effective_policy["effect_floor"], "read_only")
            self.assertEqual(
                evidence.family.request_projection.materialize_request({"document_id": "example"}),
                {"schema_version": 1, "document_id": "example"},
            )
            inspection = runtime_inspection_from_loading_result(runtime, source_roots=(str(root),))
            self.assertTrue(
                all(not item._function_tool_contributions for item in inspection.plugin_results)
            )
            with closing(connect_database(database_path(app_home))) as connection:
                SQLitePluginLifecycleStore(connection).update_state(
                    plugin_id=STEWARD, state=PluginLifecycleState.DISABLED
                )
            disabled = releases.enter_context(
                load_plugin_runtime_providers(home=app_home, plugin_source_roots=(root,))
            )
            self.assertTrue(disabled.active_capabilities.has_plugin(PROVIDER_PLUGIN))
            with self.assertRaises(AgentToolContractValidationError):
                resolve_typed_tool_projection(disabled, projection_id=PROJECTION)
            self.assertEqual(
                to_json_compatible(evidence.family.policy.payload),
                to_json_compatible(family.policy.payload),
            )
