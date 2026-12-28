from __future__ import annotations

import unittest
from dataclasses import replace as replace

from branespace.app.services.extensions.runtime import (
    RuntimeRegistrationContext,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    materialize_function_tool_contributions,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.tools.agent.declarations.policy import POLICY_CHOICES
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
from tests.contract.tools.agent.test_policy_and_projections import contract_policy, package_payload
from tests.support.extensions.contract_sidecars import base_manifest_data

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
