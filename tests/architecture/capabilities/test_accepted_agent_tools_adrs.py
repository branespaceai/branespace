from __future__ import annotations

import base64
import hashlib
import inspect
import json
import unittest
from dataclasses import MISSING, fields

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

GOVERNANCE_FIXTURES = REPOSITORY_ROOT / "tests/fixtures/governance"
AGENT_TOOL_CONTRACT_IDS_BY_STEWARD = {
    "plugins/core.tools/plugin.json": frozenset(
        {
            "mcp.catalog.read.v1",
            "mcp.tool.invoke.v1",
        }
    ),
    "plugins/core.models/plugin.json": frozenset(
        {
            "model.infer.tools.v1",
            "model.infer.contextual_tools.v1",
            "model.infer.contextual_tools.v2",
            "model.infer.contextual_tools.v3",
            "model.infer.contextual_tools.v4",
        }
    ),
    "plugins/core.agent_runtime/plugin.json": frozenset(
        {
            "agent.run.sequential.conversation_function_tools_trusted_host.v1",
            "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1",
            "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2",
            "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3",
            "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4",
        }
    ),
}


def _agent_tool_packages() -> list[tuple[str, dict[str, object]]]:
    rows: list[tuple[str, dict[str, object]]] = []
    for rel_path, expected_ids in AGENT_TOOL_CONTRACT_IDS_BY_STEWARD.items():
        manifest = json.loads((REPOSITORY_ROOT / rel_path).read_text(encoding="utf-8"))
        steward_id = manifest["id"]
        contracts = [
            item
            for item in manifest["capabilities"]["contracts"]
            if item["contract_id"] in expected_ids
        ]
        rows.extend((steward_id, item) for item in contracts)
    return rows


class AcceptedAgentToolsAdrTests(unittest.TestCase):
    def test_conversation_construction_matches_its_exact_consented_host_roles(self) -> None:
        from branespace.kernel.domain.tools.agent.authority.response_construction import (
            construction_display,
            validate_construction_display,
        )

        display = construction_display(
            selection={
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
            stages=[],
        )
        validate_construction_display({**display, "stages": list(display["stages"])})
        self.assertTrue(display["host_role_revision"].startswith("sha256:"))
        for field in (
            "source_adapter_id",
            "construction_port_id",
            "gate_id",
            "sink_adapter_id",
            "disclosure_schema_id",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_construction_display(
                    {**display, "stages": list(display["stages"]), field: "substituted.v1"}
                )
        with self.assertRaises(ValueError):
            validate_construction_display(
                {
                    **display,
                    "stages": list(display["stages"]),
                    "host_role_revision": "sha256:" + "0" * 64,
                }
            )

    def test_static_recipient_review_is_a_distinct_closed_signed_decision(self) -> None:
        from branespace.app.services.governance.local_access.web_shell_presenter.recipient_proof import (
            _FIELDS,
            STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID,
        )

        self.assertEqual(
            STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID,
            "agent.tool.web_shell_static_mcp_recipient_proof.v1",
        )
        self.assertEqual(len(_FIELDS), 16)

    def test_static_recipient_acceptance_and_fence_match_the_exact_contract(self) -> None:
        from branespace.kernel.domain.tools.remote.recipient_acceptance import (
            RECIPIENT_ACCEPTANCE_EVENTS,
            recipient_invalidated_event,
        )
        from tests.contract.tools.remote.test_recipient_acceptance import accepted, recipient_record

        record = recipient_record()
        events = (accepted(None, record), recipient_invalidated_event(record))
        self.assertEqual(len(RECIPIENT_ACCEPTANCE_EVENTS), 2)
        for payload in events:
            self.assertIn("schema_version", payload)

    def test_bearer_guard_and_static_response_commitments_are_reproducible(self) -> None:
        from branespace.app.services.governance.secrets.mcp_bearer_response import (
            MCP_BEARER_ADMISSION_PROTOCOL,
            McpBearerResponseCustody,
        )
        from branespace.kernel.domain.governance.credential_response_policy import (
            BEARER_RESPONSE_GUARD_DIGEST,
        )
        from branespace.kernel.domain.substrate.secrets import SecretValue
        from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest

        digest = "sha256:" + "1" * 64
        value = {
            "operation_id": "7db2d3e4-aaaa-4abc-9def-123456789012",
            "source_binding_digest": digest,
            "recipient_confidentiality_acceptance_digest": digest,
            "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
            "dispatch_fence_digest": digest,
            "credential_revision": None,
            "raw_response_digest": "sha256:" + hashlib.sha256(b"raw").hexdigest(),
            "normalized_response_digest": "sha256:" + hashlib.sha256(b"normalized").hexdigest(),
        }
        custody = McpBearerResponseCustody(
            operation_id=value["operation_id"],
            source_binding_digest=digest,
            recipient_acceptance_digest=digest,
            dispatch_fence_digest=digest,
            normalized_limit=128,
            require_current=lambda: None,
            read_bearer=lambda: SecretValue("fictional-bounded-credential"),
            invalidate_recipient=lambda: None,
        )
        self.addCleanup(custody.close)
        custody.release_static_bearer("bearer_token")
        raw = custody.admit_raw(b"raw")
        self.assertEqual(
            custody.admit_normalized(b"normalized", raw_admission=raw),
            tool_value_digest(MCP_BEARER_ADMISSION_PROTOCOL, value),
        )

    def test_public_tool_presenter_descriptor_omits_session_key(self) -> None:
        from branespace.surfaces.http.features.agents.agent_sessions.function_tool_schemas import (
            FunctionToolPresenterSession,
        )

        self.assertNotIn("presenter_session_key", FunctionToolPresenterSession.model_fields)

    def test_saved_gateway_choice_preserves_source_identity(self) -> None:
        from branespace.kernel.domain.tools.remote.client_selections import (
            REMOTE_CLIENT_SELECTION_EVENTS,
            SavedRemoteClientSelection,
            remote_client_selection_event,
        )
        from tests.contract.tools.remote.test_client_selections import selection_record

        selected = selection_record()
        cleared = SavedRemoteClientSelection(dict(selected.payload, state="cleared", revision=2))
        for prior, record in ((None, selected), (selected, cleared)):
            kind, _payload = remote_client_selection_event(prior, record)
            self.assertIn(kind, REMOTE_CLIENT_SELECTION_EVENTS)

    def test_initial_turn_run_binding_is_declared_by_conversations_steward(self) -> None:
        from branespace.kernel.domain.tools.agent.authority.initial_consent import (
            FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
            validate_function_tool_turn_run_bound,
        )
        from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent

        value = validate_function_tool_turn_run_bound(consent.turn_run_binding_payload())
        self.assertTrue(value)
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.conversations/plugin.json").read_text(encoding="utf-8")
        )
        self.assertIn(FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE, manifest["event_types"])

    def test_initial_consent_variant_uses_function_tool_plan_commitment(self) -> None:
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunApprovalDecision,
        )
        from branespace.kernel.domain.tools.agent.authority.initial_consent import (
            FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL,
        )
        from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent

        result = consent.prepared()
        decision = SequentialRunApprovalDecision(
            schema_id=f"agent.run.approval_decision.{consent.SUFFIX}",
            challenge_packet=result.challenge_packet,
            decision="approve",
        )
        for value in (
            result.challenge_packet.prepare_request.payload,
            result.plan.payload,
            result.challenge_packet.to_transport_payload(),
            result.to_transport_payload(),
            decision.to_transport_payload(),
        ):
            self.assertEqual(value["schema_version"], 1)
        self.assertEqual(
            result.plan.commitment_envelope["digest_protocol"],
            FUNCTION_TOOL_PLAN_COMMITMENT_PROTOCOL,
        )

    def test_remote_registration_protocol_exposes_only_client_declaration(self) -> None:
        from branespace.plugin_api.runtime import remote_tool_client_v1

        self.assertEqual(remote_tool_client_v1.__all__, ("RemoteToolClientRegistrationV1",))
        protocol = remote_tool_client_v1.RemoteToolClientRegistrationV1
        self.assertEqual(
            {
                name
                for name, value in vars(protocol).items()
                if callable(value) and not name.startswith("_")
            },
            {"declare_agent_tool_remote_client"},
        )

    def test_remote_endpoint_commitment_is_exact_and_separate_from_field_provenance(self) -> None:
        from branespace.kernel.domain.tools.agent.declarations.facets import (
            AgentToolRemoteEndpointProjection,
        )
        from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
        from tests.support.extensions.mcp_gateway import projection

        endpoint = projection()
        self.assertEqual(
            endpoint.endpoint_digest,
            tool_value_digest(
                "connection.endpoint.v1",
                {"schema_version": 1, "endpoint": endpoint.payload["endpoint"]},
            ),
        )
        other = AgentToolRemoteEndpointProjection(
            dict(endpoint.payload)
            | {
                "connection_type_declaration_digest": "sha256:" + "3" * 64,
            }
        )
        self.assertEqual(other.endpoint_digest, endpoint.endpoint_digest)
        self.assertNotEqual(other.digest, endpoint.digest)
        explicit_port = AgentToolRemoteEndpointProjection(
            dict(endpoint.payload)
            | {
                "endpoint": "https://mcp.example:443/endpoint",
            }
        )
        self.assertNotEqual(explicit_port.endpoint_digest, endpoint.endpoint_digest)

    def test_remote_marker_acknowledgement_returns_monotonic_int(self) -> None:
        from branespace.plugin_api.runtime.remote_connection_context_v1 import (
            RemoteConnectionContextV1,
        )

        method = RemoteConnectionContextV1.mark_dispatch_started
        self.assertIs(inspect.signature(method).return_annotation, int)

    def test_saved_execution_profile_is_explicit_and_has_no_implicit_mode_switch(self) -> None:
        field = next(
            item
            for item in fields(SequentialAgentRunFunctionToolPresetDocument)
            if item.name == "execution_profile"
        )
        self.assertIs(field.default, MISSING)
        self.assertIs(field.default_factory, MISSING)

    def test_oauth_packages_match_their_frozen_component_and_package_digests(self) -> None:
        rows = json.loads(
            (GOVERNANCE_FIXTURES / "oauth_authorization_v1_frozen_packages.json").read_text(
                encoding="utf-8"
            )
        )["Frozen public package inventory"]
        self.assertEqual(len(rows), 4)
        identities = set()
        for row in rows:
            owner = row["steward_plugin_id"]
            package = parse_capability_contract_packages([row["package"]])[0]
            with self.subTest(contract=package.contract_id):
                self.assertNotIn(package.contract_id, identities)
                identities.add(package.contract_id)
                self.assertEqual(
                    row["contract_digest"],
                    capability_contract_digest(steward_plugin_id=owner, package=package),
                )
                self.assertEqual(
                    row["semantic_profile_digest"],
                    capability_semantic_profile_digest(
                        steward_plugin_id=owner,
                        capability_name=package.capability_name,
                        profile=package.semantic_profile,
                    ),
                )
                for role in ("request", "response"):
                    self.assertEqual(
                        row[f"{role}_schema_digest"],
                        capability_contract_schema_digest(
                            steward_plugin_id=owner,
                            capability_name=package.capability_name,
                            schema_role=role,
                            schema=getattr(package, f"{role}_schema"),
                        ),
                    )

    def test_agent_request_and_response_schema_reuse_is_byte_exact(self) -> None:
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.agent_runtime/plugin.json").read_text(encoding="utf-8")
        )
        current = manifest["capabilities"]["contracts"]
        for _owner, package in _agent_tool_packages():
            if package["capability_name"] != "agent.run":
                continue
            for role in ("request_schema", "response_schema"):
                matches = [
                    old[role]
                    for old in current
                    if old[role]["schema_id"] == package[role]["schema_id"]
                ]
                self.assertTrue(matches)
                for old in matches:
                    self.assertEqual(canonical_json_bytes(package[role]), canonical_json_bytes(old))

    def test_source_catalog_contains_exact_accepted_agent_tool_packages(self) -> None:
        expected_rows = json.loads(
            (GOVERNANCE_FIXTURES / "agent_tool_public_package_digests_v1.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(len(expected_rows), 12)
        packages = _agent_tool_packages()
        self.assertEqual(len(packages), 12)
        packages_by_key = {(owner, package["contract_id"]): package for owner, package in packages}
        self.assertEqual(len(packages_by_key), 12)
        identities: set[str] = set()
        for expected in expected_rows:
            owner = expected["steward_plugin_id"]
            contract_id = expected["contract_id"]
            with self.subTest(contract=contract_id):
                self.assertNotIn(contract_id, identities)
                identities.add(contract_id)
                directory = owner.removeprefix("ai.branespace.")
                manifest = json.loads(
                    (REPOSITORY_ROOT / "plugins" / directory / "plugin.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(manifest["entrypoints"], {})
                raw_package = packages_by_key[(owner, contract_id)]
                package = parse_capability_contract_packages([raw_package])[0]
                self.assertEqual(package.capability_name, expected["capability_name"])
                self.assertEqual(
                    capability_contract_digest(steward_plugin_id=owner, package=package),
                    expected["contract_digest"],
                )
                self.assertEqual(
                    capability_semantic_profile_digest(
                        steward_plugin_id=owner,
                        capability_name=package.capability_name,
                        profile=package.semantic_profile,
                    ),
                    expected["semantic_profile_digest"],
                )
                for role in ("request", "response"):
                    self.assertEqual(
                        capability_contract_schema_digest(
                            steward_plugin_id=owner,
                            capability_name=package.capability_name,
                            schema_role=role,
                            schema=getattr(package, f"{role}_schema"),
                        ),
                        expected[f"{role}_schema_digest"],
                    )

    def test_model_arrays_are_closed_bounded_fields_without_dynamic_objects(self) -> None:
        for _owner, package in _agent_tool_packages():
            if package["capability_name"] != "model.infer":
                continue
            schema = package["request_schema"]["schema"]
            self.assertFalse(schema["additionalProperties"])
            limits = (
                (37, 1024)
                if package["contract_id"] == "model.infer.contextual_tools.v4"
                else (32, 64)
            )
            for field, count in zip(("tool_definitions", "tool_exchange"), limits, strict=True):
                self.assertIn(field, schema["required"])
                array = schema["properties"][field]
                if field == "tool_exchange":
                    self.assertNotIn("maxItems", array)
                else:
                    self.assertEqual(array["maxItems"], count)
                self.assertFalse(array["items"]["additionalProperties"])
                for leaf in array["items"]["properties"].values():
                    self.assertIn(leaf["type"], ("string", "integer"))
            definition = schema["properties"]["tool_definitions"]["items"]
            self.assertEqual(set(definition["required"]), set(definition["properties"]))

    def test_golden_canonical_and_pkce_vectors_are_independently_reproducible(self) -> None:
        vectors = json.loads(
            (GOVERNANCE_FIXTURES / "agent_tool_arguments_conformance_vectors_v1.json").read_text(
                encoding="utf-8"
            )
        )
        for item in vectors["accepted"]:
            self.assertEqual(canonical_json_bytes(item["value"]).decode(), item["canonical_json"])
            preimage = canonical_json_bytes(
                {
                    "protocol": "agent.tool.arguments.v1",
                    "value": item["value"],
                }
            )
            self.assertEqual(
                "sha256:" + hashlib.sha256(preimage).hexdigest(), item["arguments_digest"]
            )
        oauth_vectors = json.loads(
            (GOVERNANCE_FIXTURES / "oauth_authorization_v1_frozen_packages.json").read_text(
                encoding="utf-8"
            )
        )["Frozen conformance vectors"]
        pkce = oauth_vectors["pkce"]
        self.assertEqual(pkce["method"], "S256")
        self.assertEqual(len(pkce["verifier"]), 43)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(pkce["verifier"].encode()).digest())
        self.assertEqual(challenge.decode().rstrip("="), pkce["challenge"])


if __name__ == "__main__":
    unittest.main()
