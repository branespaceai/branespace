from __future__ import annotations

import unittest

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.policy import remote_tool_policy_floor
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.domain.tools.remote.catalog import MCP_CATALOG_READ_CONTRACT_DIGEST
from branespace.kernel.domain.tools.remote.invocation import MCP_TOOL_INVOKE_CONTRACT_DIGEST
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
    ModelToolContractCompatibility,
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
    def test_model_compatibility_requires_an_exact_model_and_tool_package(self):
        payload = {
            "schema_id": "model.infer.tool_contract_compatibility.v1",
            "schema_version": 1,
            "provider_id": "ai.branespace.fixture.model.default",
            "model_id": "fixture-model",
            "contract_steward_plugin_id": "ai.branespace.core.models",
            "contract_id": MODEL_INFER_TOOLS_CONTRACT_ID,
            "contract_digest": MODEL_INFER_TOOLS_CONTRACT_DIGEST,
        }
        compatibility = ModelToolContractCompatibility(payload)
        self.assertNotEqual(
            compatibility.digest,
            ModelToolContractCompatibility(dict(payload, model_id="other-model")).digest,
        )
        for field, value in (
            ("model_id", "*"),
            ("schema_version", True),
            ("contract_id", "model.infer.v1"),
            ("contract_id", []),
            ("contract_digest", DIGEST),
            ("supports_native_tools", True),
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                ModelToolContractCompatibility(payload | {field: value})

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

    def test_request_uses_exact_identity_mapping_and_preserves_omission(self):
        request, _ = projections()
        arguments = {"document_id": "doc.42"}
        result = request.materialize_request(arguments)
        self.assertEqual(result, {"schema_version": 1, "document_id": "doc.42"})
        arguments["document_id"] = "changed"
        self.assertEqual(result["document_id"], "doc.42")
        self.assertEqual(
            canonical_json_bytes(result), b'{"document_id":"doc.42","schema_version":1}'
        )
        with self.assertRaises(TypeError):
            result["document_id"] = "changed"
        for invalid in (
            {"document_id": 42},
            {"document_id": "doc.42", "schema_version": 1},
            {"provider_id": "elsewhere"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                request.materialize_request(invalid)

    def test_every_nonversion_field_requires_explicit_steward_classification(self):
        request, _ = projections()
        for fields in (
            ["document_id"],
            ["document_id", "include_title", "schema_version"],
            ["include_title", "document_id"],
            ["document_id", "document_id"],
        ):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolRequestProjection.from_package(
                    request.package, steward_plugin_id=STEWARD, model_authorable_fields=fields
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

    def test_response_validates_the_complete_package_before_closed_projection(self):
        _, response = projections()
        raw = {
            "schema_version": 1,
            "text": "Document body",
            "private_trace": "synthetic-private-metadata",
        }
        result = response.project_result(raw)
        self.assertEqual(result, {"text": "Document body"})
        self.assertNotIn("private_trace", canonical_json_bytes(result).decode())
        self.assertEqual(
            response.payload["result_schema_digest"],
            tool_value_digest("agent.tool.result_schema.v1", response.result_schema.schema),
        )
        for invalid in (
            dict(raw, text=12),
            dict(raw, unexpected="field"),
            {"schema_version": 1, "text": "body"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                response.project_result(invalid)
        for fields in ([], ["missing"], ["text", "text"]):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolResponseProjection.from_package(
                    response.package, steward_plugin_id=STEWARD, model_disclosable_fields=fields
                )

    def test_unsupported_nested_contract_schemas_are_not_silently_widened(self):
        raw = package_payload()
        raw["request_schema"]["schema"]["properties"]["document_id"]["unpadded"] = True
        (package,) = parse_capability_contract_packages([raw])
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolRequestProjection.from_package(
                package,
                steward_plugin_id=STEWARD,
                model_authorable_fields=["document_id", "include_title"],
            )

    def test_typed_policy_joins_exact_independent_steward_and_provider_records(self):
        contract = contract_policy()
        provider = AgentToolProviderPolicy(provider_policy(contract))
        result = combine_agent_tool_policy(provider, active_provider_risk="low", contract=contract)
        self.assertEqual(result["risk_floor"], "low")
        with self.assertRaises(TypeError):
            result["effect_floor"] = "read_only"
        raised = AgentToolProviderPolicy(
            dict(
                provider.payload,
                effect_floor="non_idempotent_write",
                risk_floor="high",
                retry_class="none",
            )
        )
        joined = combine_agent_tool_policy(
            raised, active_provider_risk="medium", contract=contract, host_risk_floor="critical"
        )
        self.assertEqual(joined["risk_floor"], "critical")
        self.assertEqual(joined["effect_floor"], "non_idempotent_write")
        self.assertEqual(joined["retry_class"], "none")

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

    def test_categorical_policy_changes_are_not_ordered_or_coerced(self):
        contract = contract_policy()
        for field, value in (
            ("data_egress_floor", "external_provider"),
            ("result_custody_class", "untrusted_external"),
            ("result_limit_class", "bounded_text_and_canonical_json"),
            ("settlement_evidence_class", "unclassified_remote"),
            ("network_policy_class", "remote_mcp_strict"),
            ("approval_class", "persistent_exact_source"),
            ("operation_approval_class", "run_delegated"),
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                combine_agent_tool_policy(
                    AgentToolProviderPolicy(provider_policy(contract) | {field: value}),
                    active_provider_risk="low",
                    contract=contract,
                )

    def test_effect_and_retry_cannot_be_downgraded(self):
        original = contract_policy()
        contract = AgentToolContractPolicy(
            dict(original.payload, effect_floor="idempotent_write", retry_class="none")
        )
        for field, value in (("effect_floor", "read_only"), ("retry_class", "pre_dispatch_only")):
            with self.assertRaises(AgentToolContractValidationError):
                combine_agent_tool_policy(
                    AgentToolProviderPolicy(provider_policy(contract) | {field: value}),
                    active_provider_risk="low",
                    contract=contract,
                )

    def test_delegation_is_read_only_and_cannot_survive_a_host_effect_raise(self):
        contract = AgentToolContractPolicy(
            dict(contract_policy().payload, operation_approval_class="run_delegated")
        )
        provider = AgentToolProviderPolicy(provider_policy(contract))
        combine_agent_tool_policy(provider, active_provider_risk="low", contract=contract)
        with self.assertRaises(AgentToolContractValidationError):
            combine_agent_tool_policy(
                provider,
                active_provider_risk="low",
                contract=contract,
                host_effect_floor="idempotent_write",
            )
        for operation in ("none", "trusted_plugin"):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolContractPolicy(dict(contract.payload, operation_approval_class=operation))

    def test_registration_derives_release_coordinates_and_rejects_caller_copies(self):
        raw = provider_policy()
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolProviderPolicy.from_registration(
                raw, activated_manifest_digest=DIGEST, runtime_artifact_revision=DIGEST
            )
        declaration = {
            key: value
            for key, value in raw.items()
            if key not in ("activated_manifest_digest", "runtime_artifact_revision")
        }
        result = AgentToolProviderPolicy.from_registration(
            declaration, activated_manifest_digest=DIGEST, runtime_artifact_revision=DIGEST
        )
        self.assertEqual(result.payload, raw)
        self.assertNotIn(DIGEST, repr(result))
        self.assertEqual(to_json_compatible(result.payload), raw)

    def test_remote_policy_uses_fixed_capability_floors_and_exact_packages(self):
        for name, digest in (
            ("mcp.catalog.read", MCP_CATALOG_READ_CONTRACT_DIGEST),
            ("mcp.tool.invoke", MCP_TOOL_INVOKE_CONTRACT_DIGEST),
        ):
            floor = remote_tool_policy_floor(name)
            raw = (
                provider_policy()
                | dict(floor)
                | {
                    "source_class": "remote_mcp",
                    "contract_policy_digest": None,
                    "contract_steward_plugin_id": "ai.branespace.core.tools",
                    "capability_name": name,
                    "contract_id": name + ".v1",
                    "contract_digest": digest,
                }
            )
            provider = AgentToolProviderPolicy(raw)
            result = combine_agent_tool_policy(
                provider, active_provider_risk=floor["risk_floor"], contract=None
            )
            self.assertEqual(result, floor)
            for key, value in (
                ("risk_floor", "low"),
                ("data_egress_floor", "none"),
                ("contract_digest", DIGEST),
                ("contract_policy_digest", DIGEST),
            ):
                with (
                    self.subTest(capability=name, field=key),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    combine_agent_tool_policy(
                        AgentToolProviderPolicy(raw | {key: value}),
                        active_provider_risk=floor["risk_floor"],
                        contract=None,
                    )


class ExecutionContextDeclarationTests(unittest.TestCase):
    def test_additive_context_preserves_package_projection_and_policy_digests(self):
        from branespace.kernel.domain.tools.agent.declarations.policy import POLICY_CHOICES

        declaration = {
            "package": package_payload(),
            "model_authorable_fields": ["document_id", "include_title"],
            "model_disclosable_fields": ["text", "title"],
            "policy": {key: contract_policy().payload[key] for key in POLICY_CHOICES},
        }
        old = AgentToolContractFamily.from_declaration(declaration, steward_plugin_id=STEWARD)
        context = {
            "schema_id": "agent.tool.execution_context.v1",
            "schema_version": 1,
            "host_services": [],
        }
        new = AgentToolContractFamily.from_declaration(
            declaration | {"execution_context": context}, steward_plugin_id=STEWARD
        )
        self.assertIsNone(old.execution_context_digest)
        self.assertIsNotNone(new.execution_context_digest)
        self.assertEqual(old.request_projection.digest, new.request_projection.digest)
        self.assertEqual(old.response_projection.digest, new.response_projection.digest)
        self.assertEqual(old.policy.digest, new.policy.digest)
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolContractFamily.from_declaration(
                declaration | {"execution_context": None}, steward_plugin_id=STEWARD
            )
