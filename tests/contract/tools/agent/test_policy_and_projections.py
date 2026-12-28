from __future__ import annotations

import unittest

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolContractPolicy,
    AgentToolContractValidationError,
    AgentToolProviderPolicy,
    AgentToolRequestProjection,
    AgentToolResponseProjection,
    combine_agent_tool_policy,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import (
    AgentToolContractFamily,
)

STEWARD = "ai.branespace.fixture.documents"
DIGEST = "sha256:" + "1" * 64


def package_payload():
    def schema(role, properties, required):
        return {
            "schema_id": f"document.read.{role}.v1",
            "schema_language": "branespace.closed_json_schema.v1",
            "schema": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        }

    version = {"type": "integer", "const": 1}
    return {
        "contract_id": "document.read.v1",
        "capability_name": "document.read",
        "semantic_profile": {
            "profile_id": "document.read.semantics.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "Read one already-authorized local document by its business id.",
        },
        "request_schema": schema(
            "request",
            {
                "schema_version": version,
                "document_id": {"type": "string", "maxLength": 128},
                "include_title": {"type": "boolean"},
            },
            ["schema_version", "document_id"],
        ),
        "response_schema": schema(
            "response",
            {
                "schema_version": version,
                "text": {"type": "string", "maxLength": 4096},
                "title": {"type": "string", "maxLength": 128},
                "private_trace": {"type": "string", "maxLength": 256},
            },
            ["schema_version", "text", "private_trace"],
        ),
    }


def projections():
    (package,) = parse_capability_contract_packages([package_payload()])
    request = AgentToolRequestProjection.from_package(
        package, steward_plugin_id=STEWARD, model_authorable_fields=["document_id", "include_title"]
    )
    response = AgentToolResponseProjection.from_package(
        package, steward_plugin_id=STEWARD, model_disclosable_fields=["text", "title"]
    )
    return request, response


def contract_policy():
    request, response = projections()
    return AgentToolContractPolicy(
        {
            "schema_id": "agent.tool.contract_policy.v1",
            "schema_version": 1,
            "contract_steward_plugin_id": STEWARD,
            "capability_name": "document.read",
            "contract_id": "document.read.v1",
            "contract_digest": request.payload["contract_digest"],
            "request_projection_digest": request.digest,
            "response_projection_digest": response.digest,
            "effect_floor": "read_only",
            "data_egress_floor": "none",
            "result_custody_class": "typed_private",
            "result_limit_class": "bounded_closed_json",
            "settlement_evidence_class": "contract_typed",
            "retry_class": "pre_dispatch_only",
            "network_policy_class": "none",
            "approval_class": "persistent_exact_tool",
            "operation_approval_class": "per_operation",
        }
    )


def provider_policy(contract=None):
    contract = contract or contract_policy()
    payload = dict(contract.payload)
    del payload["request_projection_digest"]
    del payload["response_projection_digest"]
    return payload | {
        "schema_id": "agent.tool.policy.v1",
        "provider_id": "ai.branespace.fixture.reader.default",
        "provider_plugin_id": "ai.branespace.fixture.reader",
        "source_class": "typed_capability",
        "contract_policy_digest": contract.digest,
        "risk_floor": "low",
        "activated_manifest_digest": DIGEST,
        "runtime_artifact_revision": DIGEST,
    }


class AgentToolPolicyAndProjectionTests(unittest.TestCase):
    def test_steward_family_checks_all_three_independent_sidecar_coordinates(self):
        request, response = projections()
        policy = contract_policy()
        family = AgentToolContractFamily(request, response, policy)
        self.assertEqual(family.policy.digest, policy.digest)
        for key in ("request_projection_digest", "response_projection_digest", "contract_digest"):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolContractFamily(
                    request, response, AgentToolContractPolicy(dict(policy.payload) | {key: DIGEST})
                )

    def test_projections_reject_tampered_coordinates_mappings_or_digests(self):
        request, response = projections()
        for value in (request, response):
            for field, replacement in (
                ("mapping", "computed"),
                ("contract_digest", DIGEST),
                ("schema_version", True),
                ("unexpected", "diagnostic"),
            ):
                with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                    type(value)(dict(value.payload) | {field: replacement}, value.package)

    def test_missing_or_wrong_steward_and_false_risk_are_ineligible(self):
        contract = contract_policy()
        raw = provider_policy(contract)
        for payload, base, risk in (
            (raw, None, "low"),
            (dict(raw, contract_policy_digest=DIGEST), contract, "low"),
            (dict(raw, contract_steward_plugin_id="ai.branespace.other"), contract, "low"),
            (raw, contract, "high"),
            (raw, contract, "physical.actuation"),
        ):
            with self.assertRaises(AgentToolContractValidationError):
                combine_agent_tool_policy(
                    AgentToolProviderPolicy(payload), active_provider_risk=risk, contract=base
                )
