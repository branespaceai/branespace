from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionPlanRequest,
    ConstructionPortBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionOperationId,
    ConstructionPlanReason,
    ConstructionPlanState,
    Sha256Digest,
)
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy


def _selection(
    provider_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
        "schema_version": 1,
        "operator_provider_ids": provider_ids
        if provider_ids is not None
        else [
            "com.example.response.redact",
            "com.example.response.strip_links",
        ],
    }


def _stage(
    *,
    ordinal: int,
    provider_id: str,
    provider_plugin_id: str,
    manifest_digit: str,
    runtime_digit: str,
) -> dict[str, Any]:
    return {
        "ordinal": ordinal,
        "provider_id": provider_id,
        "provider_plugin_id": provider_plugin_id,
        "capability_name": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        "risk_class": "high",
        "activated_manifest_digest": "sha256:" + manifest_digit * 64,
        "runtime_artifact_revision": "sha256:" + runtime_digit * 64,
        "steward_plugin_id": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
        ),
        "contract_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "contract_digest": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        "handler_shape": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE,
        "configuration_digest": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
        ),
    }


def _vector_stages() -> list[dict[str, Any]]:
    return [
        _stage(
            ordinal=1,
            provider_id="com.example.response.redact",
            provider_plugin_id="com.example.redaction",
            manifest_digit="7",
            runtime_digit="9",
        ),
        _stage(
            ordinal=2,
            provider_id="com.example.response.strip_links",
            provider_plugin_id="com.example.link_policy",
            manifest_digit="8",
            runtime_digit="a",
        ),
    ]


def _display(
    *,
    sink_adapter_id: str = (
        contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID
    ),
    selection: dict[str, Any] | None = None,
    stages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    exact_selection = _selection() if selection is None else selection
    selection_value = contract.AgentRunSequentialResponseConstructionSelection(exact_selection)
    return {
        "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID,
        "schema_version": 1,
        "profile_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID,
        "profile_revision": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION,
        "selection": exact_selection,
        "selection_digest": (
            contract.agent_run_sequential_response_construction_selection_digest(selection_value)
        ),
        "source_adapter_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
        "source_response_schema_id": "agent.run.sequential.response.v1",
        "construction_port_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
        "subject_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
        "operator_capability_name": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
        ),
        "operator_contract_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        "operator_contract_digest": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
        ),
        "operator_request_schema_id": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID
        ),
        "operator_response_schema_id": (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID
        ),
        "stages": _vector_stages() if stages is None else stages,
        "execution_location": "local_same_process",
        "mediated_nested_effects": "none",
        "containment": "none",
        "purpose": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE,
        "gate_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
        "sink_contract_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "sink_adapter_id": sink_adapter_id,
        "command_result_schema_id": (
            contract.AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID
        ),
        "failure_policy": "withhold",
        "fallback_policy": "none",
        "retry_policy": "none",
    }


def _vector_authority_scope(*, binding_digit: str = "3") -> SequentialAgentRunAuthorityScope:
    return SequentialAgentRunAuthorityScope(
        {
            "schema_id": "agent.run.sequential.authority_scope.v1",
            "schema_version": 1,
            "initiator": AgentRunInitiator.for_local_operator(command_origin="local.cli").payload,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "binding_digest": "sha256:" + binding_digit * 64,
            "plan_commitment": (
                "hmac-sha256:563c9bda91c552b091b61b60b87e15d58c39d209422149b7e820e5ac691a7570"
            ),
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "authority_mode": "direct_command",
        }
    )


def _zero_stage_plan_request(
    *,
    scope: SequentialAgentRunAuthorityScope,
    sink_adapter_id: str = (
        contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID
    ),
) -> ConstructionPlanRequest:
    identity = contract.agent_run_sequential_response_construction_contract_identity
    adapter = contract.agent_run_sequential_response_construction_adapter_identity
    authority = contract.agent_run_sequential_response_construction_authority_binding(scope)
    port = identity(contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID)
    subject = identity(contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID)
    sink = identity(contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID)
    return ConstructionPlanRequest(
        operation_id=ConstructionOperationId("operation:adr125-host-role-vector"),
        initiator=(
            contract.agent_run_sequential_response_construction_host_initiator_binding(scope)
        ),
        profile=contract.agent_run_sequential_response_construction_profile_identity(),
        profile_port_contract=port,
        source=ConstructionSourceBinding(
            adapter=adapter(contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID),
            source_contract=identity(contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID),
            subject_contract=subject,
            supported_port_contracts=(port,),
            authority=authority,
        ),
        port=ConstructionPortBinding(
            port_contract=port,
            subject_contract=subject,
            transform_protocol=identity(
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
            ),
            sink_contract=sink,
        ),
        stages=(),
        gate=ConstructionGateBinding(
            adapter=adapter(contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID),
            gate_contract=identity(contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID),
            subject_contract=subject,
            authority=authority,
        ),
        sink=ConstructionSinkBinding(
            adapter=adapter(sink_adapter_id),
            sink_contract=sink,
            subject_contract=subject,
            destination_scope_commitment=Sha256Digest(scope.digest),
            authority=authority,
        ),
    )


class _StringSubclass(str):
    pass


class SequentialResponseConstructionDomainTests(unittest.TestCase):
    def test_fixed_identities_and_package_digests_are_exact(self) -> None:
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID,
            "agent.run.sequential.response_construction.explicit.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            "agent.run.sequential.response_source.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
            "agent.run.sequential.response.before_disclosure.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
            "agent.run.sequential.public_text_subject.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            "agent.run.sequential.public_response_gate.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            "agent.run.sequential.public_response_disclosure.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
            "agent.run.sequential.public_response_sink.local_cli.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
            "agent.run.sequential.public_response_sink.local_http.v1",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_DIGEST,
            "sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_DIGEST,
            "sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_DIGEST,
            "sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe",
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
            "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b",
        )

    def test_fixed_profile_and_configuration_digests_reproduce(self) -> None:
        self.assertEqual(
            contract.agent_run_sequential_response_construction_profile_revision(),
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION,
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION,
            "sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596",
        )
        self.assertEqual(
            contract.agent_run_sequential_response_transform_configuration_digest(),
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST,
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST,
            "sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7",
        )
        with self.assertRaises(TypeError):
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE["profile_id"] = "changed"  # type: ignore[index]

    def test_host_role_revision_authority_vector_and_exact_identities_reproduce(self) -> None:
        self.assertEqual(
            contract.agent_run_sequential_response_construction_host_role_revision(),
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION,
        )
        self.assertEqual(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION,
            "sha256:dcf51ff387c4a187d4f1b986b34eda77e8e68f89203a741f06eecffedb916f29",
        )
        scope = _vector_authority_scope()
        self.assertEqual(
            scope.digest,
            "sha256:a2691c806272409f13f770edcdd2f32e6b50ebc8302c946463dadce031721c48",
        )

        host_contract_ids = (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID,
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID,
        )
        identities = tuple(
            contract.agent_run_sequential_response_construction_contract_identity(value)
            for value in host_contract_ids
        )
        self.assertEqual({value.contract_id for value in identities}, set(host_contract_ids))
        self.assertEqual(
            {value.contract_digest.value for value in identities},
            {contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION},
        )
        transform = contract.agent_run_sequential_response_construction_contract_identity(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
        )
        self.assertEqual(
            transform.contract_digest.value,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )

        adapter_ids = (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
        )
        adapters = tuple(
            contract.agent_run_sequential_response_construction_adapter_identity(value)
            for value in adapter_ids
        )
        self.assertEqual({value.adapter_id for value in adapters}, set(adapter_ids))
        self.assertTrue(
            all(
                value.adapter_revision.value
                == contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION
                for value in adapters
            )
        )
        authority = contract.agent_run_sequential_response_construction_authority_binding(scope)
        initiator = contract.agent_run_sequential_response_construction_host_initiator_binding(
            scope
        )
        self.assertEqual(
            authority.authority_contract.contract_id,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_AUTHORITY_CONTRACT_ID,
        )
        self.assertEqual(authority.scope_commitment.value, scope.digest)
        self.assertEqual(initiator.initiator_id, "local.node.operator")
        self.assertEqual(initiator.initiator_revision.value, identities[0].contract_digest.value)
        with self.assertRaises(TypeError):
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLES["retry_policy"] = (  # type: ignore[index]
                "changed"
            )

    def test_private_source_commitment_and_transient_ids_reproduce(self) -> None:
        response = AgentRunSequentialResponse(
            {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": "00000000-0000-4000-8000-000000000020",
                "run_id": "00000000-0000-4000-8000-000000000021",
                "move_count": 1,
                "final_move_id": "00000000-0000-4000-8000-000000000022",
                "output": [{"type": "text", "text": "vector response"}],
            }
        )
        commit_source = contract.agent_run_sequential_response_source_result_commitment
        operation_id = contract.agent_run_sequential_response_construction_operation_id
        execution_id = contract.agent_run_sequential_response_construction_execution_id
        stage_id = contract.agent_run_sequential_response_construction_stage_id
        commitment = commit_source(response)
        self.assertEqual(
            commitment.value,
            "sha256:a45fae2418d4e28bdaee9bf543f6b02cad5c4dcbc7c26958521746eb7878d58c",
        )
        self.assertEqual(repr(commitment), "<sha256 digest>")
        self.assertEqual(
            operation_id("00000000-0000-4000-8000-000000000002").value,
            "00000000-0000-4000-8000-000000000002",
        )
        self.assertEqual(
            execution_id(response, expected_run_id=response.payload["run_id"]).value,
            "00000000-0000-4000-8000-000000000021",
        )
        self.assertEqual((stage_id(1), stage_id(32)), ("stage:1", "stage:32"))
        changed = AgentRunSequentialResponse(
            {**response.payload, "output": [{"type": "text", "text": "changed"}]}
        )
        self.assertNotEqual(commit_source(changed), commitment)
        invalid = (
            lambda: commit_source(response.payload),  # type: ignore[arg-type]
            lambda: operation_id("bad"),
            lambda: execution_id(response, expected_run_id="00000000-0000-4000-8000-000000000023"),
            lambda: stage_id(0),
            lambda: stage_id(33),
        )
        error = contract.AgentRunSequentialResponseConstructionValidationError
        for operation in invalid:
            with self.assertRaises(error):
                operation()

    def test_zero_stage_host_roles_seal_and_every_binding_mutation_is_detected(self) -> None:
        scope = _vector_authority_scope()
        request = _zero_stage_plan_request(scope=scope)
        preparation = ConstructionPlanPolicy.prepare(request)
        self.assertIs(preparation.state, ConstructionPlanState.READY)
        self.assertIs(preparation.reason, ConstructionPlanReason.READY)
        self.assertIsNotNone(preparation.plan)
        baseline = preparation.plan
        self.assertEqual(baseline.stages, ())
        self.assertEqual(
            baseline.sink.destination_scope_commitment.value,
            scope.digest,
        )
        self.assertEqual(
            baseline.port.transform_protocol.contract_digest.value,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )

        other_revision = Sha256Digest("sha256:" + "0" * 64)
        mutations = (
            replace(
                request,
                initiator=replace(request.initiator, initiator_revision=other_revision),
            ),
            replace(
                request,
                source=replace(
                    request.source,
                    adapter=replace(request.source.adapter, adapter_revision=other_revision),
                ),
            ),
            replace(
                request,
                gate=replace(
                    request.gate,
                    adapter=replace(request.gate.adapter, adapter_revision=other_revision),
                ),
            ),
            replace(
                request,
                sink=replace(request.sink, destination_scope_commitment=other_revision),
            ),
            _zero_stage_plan_request(scope=_vector_authority_scope(binding_digit="4")),
            _zero_stage_plan_request(
                scope=scope,
                sink_adapter_id=(
                    contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID
                ),
            ),
        )
        for mutated in mutations:
            with self.subTest(mutation=mutations.index(mutated)):
                result = ConstructionPlanPolicy.prepare(mutated)
                self.assertIs(result.state, ConstructionPlanState.READY)
                self.assertIsNotNone(result.plan)
                self.assertNotEqual(result.plan.plan_commitment, baseline.plan_commitment)

        wrong_port = replace(request.port.port_contract, contract_digest=other_revision)
        blocked = ConstructionPlanPolicy.prepare(
            replace(request, port=replace(request.port, port_contract=wrong_port))
        )
        self.assertIs(blocked.state, ConstructionPlanState.BLOCKED)
        self.assertIs(blocked.reason, ConstructionPlanReason.PROFILE_PORT_MISMATCH)
        self.assertIsNone(blocked.plan)

        invalid_helpers = (
            lambda: contract.agent_run_sequential_response_construction_contract_identity(
                "agent.run.sequential.unknown.v1"
            ),
            lambda: contract.agent_run_sequential_response_construction_adapter_identity(
                "agent.run.sequential.unknown.v1"
            ),
            lambda: contract.agent_run_sequential_response_construction_authority_binding(  # type: ignore[arg-type]
                scope.payload
            ),
        )
        for operation in invalid_helpers:
            with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
                operation()

    def test_selection_vectors_preserve_order_repetition_and_explicit_empty(self) -> None:
        selected = contract.parse_agent_run_sequential_response_construction_selection(_selection())
        empty = contract.AgentRunSequentialResponseConstructionSelection(_selection([]))
        reversed_value = contract.AgentRunSequentialResponseConstructionSelection(
            _selection(
                [
                    "com.example.response.strip_links",
                    "com.example.response.redact",
                ]
            )
        )
        repeated = contract.AgentRunSequentialResponseConstructionSelection(
            _selection(["com.example.response.redact"] * 2)
        )

        self.assertEqual(
            contract.agent_run_sequential_response_construction_selection_digest(selected),
            "sha256:98800e840faff42479414a52c9e1cc5960c64a7feafc9e5fa1bbb08da6817598",
        )
        self.assertEqual(
            contract.agent_run_sequential_response_construction_selection_digest(empty),
            "sha256:93750387bc9051f149f92317e2620b1ad7320c68e2fe43ba07ae7ce85ec085d3",
        )
        self.assertEqual(
            contract.agent_run_sequential_response_construction_selection_digest(reversed_value),
            "sha256:1baf11ed6ef6f795354180f8cb81d43e89c4ab514a84d0d7d25ed6c7e0a0439f",
        )
        self.assertEqual(repeated.operator_provider_ids, ("com.example.response.redact",) * 2)
        self.assertNotIn("com.example.response.redact", repr(selected))
        with self.assertRaises(TypeError):
            selected.payload["schema_version"] = 2  # type: ignore[index]

    def test_selection_rejects_null_non_object_unknown_and_invalid_providers(self) -> None:
        invalid_values: tuple[Any, ...] = (
            None,
            [],
            {**_selection(), "configuration": {}},
            {"schema_id": _selection()["schema_id"], "schema_version": 1},
            _selection(["com.example.response.redact"] * 33),
            _selection(["Com.Example.Invalid"]),
            _selection(["a" * 256]),
            _selection([_StringSubclass("com.example.response.redact")]),
            {**_selection(), "operator_provider_ids": tuple(_selection()["operator_provider_ids"])},
        )
        for value in invalid_values:
            with (
                self.subTest(value=type(value).__name__),
                self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError),
            ):
                contract.parse_agent_run_sequential_response_construction_selection(value)

    def test_subject_vectors_and_exact_byte_boundary(self) -> None:
        empty = contract.AgentRunSequentialPublicTextSubject({"schema_version": 1, "blocks": []})
        unicode_value = contract.AgentRunSequentialPublicTextSubject(
            {"schema_version": 1, "blocks": [{"type": "text", "text": "π"}]}
        )
        exact_boundary = contract.AgentRunSequentialPublicTextSubject(
            {
                "schema_version": 1,
                "blocks": [{"type": "text", "text": "x" * 1_048_519}],
            }
        )

        self.assertEqual(
            contract.serialize_agent_run_sequential_public_text_subject(empty),
            b'{"blocks":[],"schema_version":1}',
        )
        self.assertEqual(
            len(contract.serialize_agent_run_sequential_public_text_subject(empty)), 32
        )
        self.assertEqual(
            contract.serialize_agent_run_sequential_public_text_subject(unicode_value),
            '{"blocks":[{"text":"π","type":"text"}],"schema_version":1}'.encode(),
        )
        self.assertEqual(
            len(contract.serialize_agent_run_sequential_public_text_subject(unicode_value)),
            59,
        )
        self.assertEqual(
            len(contract.serialize_agent_run_sequential_public_text_subject(exact_boundary)),
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_MAX_SUBJECT_BYTES,
        )
        with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
            contract.AgentRunSequentialPublicTextSubject(
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "x" * 1_048_520}],
                }
            )

    def test_subject_enforces_closed_scalar_nonempty_and_block_bounds(self) -> None:
        accepted_maximum = contract.AgentRunSequentialPublicTextSubject(
            {
                "schema_version": 1,
                "blocks": [{"type": "text", "text": "x"}] * 4_096,
            }
        )
        self.assertEqual(len(accepted_maximum.blocks), 4_096)

        invalid_values: tuple[Any, ...] = (
            {"schema_version": 1, "blocks": [{"type": "text", "text": ""}]},
            {"schema_version": 1, "blocks": [{"type": "text", "text": "\ud800"}]},
            {"schema_version": 1, "blocks": [{"type": "image", "text": "x"}]},
            {"schema_version": 1, "blocks": [{"type": "text", "text": "x", "id": 1}]},
            {"schema_version": 1, "blocks": [{"type": "text"}]},
            {"schema_version": 1, "blocks": [{"type": "text", "text": _StringSubclass("x")}]},
            {"schema_version": 1, "blocks": tuple()},
            {"schema_version": 1, "blocks": [{"type": "text", "text": "x"}] * 4_097},
            {
                "schema_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
                "schema_version": 1,
                "blocks": [],
            },
        )
        for value in invalid_values:
            with (
                self.subTest(value=repr(value)[:80]),
                self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError),
            ):
                contract.AgentRunSequentialPublicTextSubject(value)

    def test_request_and_response_instances_are_exact_subjects_without_metadata(self) -> None:
        payload = {"schema_version": 1, "blocks": [{"type": "text", "text": "ok"}]}
        request = contract.validate_agent_run_sequential_response_transform_request_payload(payload)
        response = contract.validate_agent_run_sequential_response_transform_response_payload(
            payload
        )
        self.assertEqual(canonical_json_bytes(request), canonical_json_bytes(response))
        with self.assertRaises(TypeError):
            request["blocks"] = []  # type: ignore[index]
        for forbidden in (
            "configuration",
            "authority",
            "provider_id",
            "callback",
            "continuation",
            "sink",
        ):
            with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
                contract.validate_agent_run_sequential_response_transform_request_payload(
                    {**payload, forbidden: None}
                )

    def test_display_reproduces_cli_and_http_digest_vectors(self) -> None:
        cli = contract.AgentRunSequentialResponseConstructionDisplay(_display())
        http = contract.AgentRunSequentialResponseConstructionDisplay(
            _display(
                sink_adapter_id=(
                    contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID
                )
            )
        )

        self.assertEqual(
            contract.agent_run_sequential_response_construction_display_digest(cli),
            "sha256:ee33c40a03237572ad13b1be5402a7e4bb570a06c8d6ce4bd550945c591bb84b",
        )
        self.assertEqual(
            contract.agent_run_sequential_response_construction_display_digest(http),
            "sha256:0352dca8868fd13da688fd8df34df181d253641ac8ac8b1c0014a83da76da78f",
        )
        self.assertEqual(
            cli.selection.operator_provider_ids, tuple(_selection()["operator_provider_ids"])
        )
        self.assertEqual(tuple(stage.ordinal for stage in cli.stages), (1, 2))
        self.assertNotIn("com.example.response.redact", repr(cli))
        with self.assertRaises(TypeError):
            cli.payload["purpose"] = "changed"  # type: ignore[index]

    def test_display_rejects_mismatched_selection_stage_and_fixed_fields(self) -> None:
        invalid_values: list[dict[str, Any]] = []

        extra = _display()
        extra["response"] = {"private": "must reject"}
        invalid_values.append(extra)

        wrong_digest = _display()
        wrong_digest["selection_digest"] = "sha256:" + "0" * 64
        invalid_values.append(wrong_digest)

        reversed_stages = _display()
        reversed_stages["stages"] = list(reversed(reversed_stages["stages"]))
        invalid_values.append(reversed_stages)

        wrong_provider = _display()
        wrong_provider["stages"][0]["provider_id"] = "com.example.response.other"
        invalid_values.append(wrong_provider)

        wrong_fixed_profile = _display()
        wrong_fixed_profile["profile_revision"] = "sha256:" + "0" * 64
        invalid_values.append(wrong_fixed_profile)

        wrong_sink = _display()
        wrong_sink["sink_adapter_id"] = "agent.run.sequential.public_response_sink.other.v1"
        invalid_values.append(wrong_sink)

        wrong_risk = _display()
        wrong_risk["stages"][0]["risk_class"] = "unknown"
        invalid_values.append(wrong_risk)

        wrong_stage_contract = _display()
        wrong_stage_contract["stages"][0]["contract_digest"] = "sha256:" + "0" * 64
        invalid_values.append(wrong_stage_contract)

        for value in invalid_values:
            with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
                contract.AgentRunSequentialResponseConstructionDisplay(value)

    def test_reordered_valid_display_changes_digest(self) -> None:
        reversed_selection = _selection(
            [
                "com.example.response.strip_links",
                "com.example.response.redact",
            ]
        )
        reversed_stages = [
            _stage(
                ordinal=1,
                provider_id="com.example.response.strip_links",
                provider_plugin_id="com.example.link_policy",
                manifest_digit="8",
                runtime_digit="a",
            ),
            _stage(
                ordinal=2,
                provider_id="com.example.response.redact",
                provider_plugin_id="com.example.redaction",
                manifest_digit="7",
                runtime_digit="9",
            ),
        ]
        baseline = contract.AgentRunSequentialResponseConstructionDisplay(_display())
        reordered = contract.AgentRunSequentialResponseConstructionDisplay(
            _display(selection=reversed_selection, stages=reversed_stages)
        )
        self.assertNotEqual(
            contract.agent_run_sequential_response_construction_display_digest(baseline),
            contract.agent_run_sequential_response_construction_display_digest(reordered),
        )

    def test_zero_stage_display_remains_an_explicit_v2_display(self) -> None:
        display = contract.AgentRunSequentialResponseConstructionDisplay(
            _display(selection=_selection([]), stages=[])
        )
        self.assertEqual(display.selection.operator_provider_ids, ())
        self.assertEqual(display.stages, ())
        self.assertEqual(
            display.payload["gate_id"],
            contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
        )

    def test_disclosure_is_closed_immutable_and_subject_bounded(self) -> None:
        disclosure = contract.parse_agent_run_sequential_public_response_disclosure(
            {
                "schema_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
                "schema_version": 1,
                "blocks": [{"type": "text", "text": "released"}],
            }
        )
        empty = contract.AgentRunSequentialPublicResponseDisclosure(
            {
                "schema_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
                "schema_version": 1,
                "blocks": [],
            }
        )
        self.assertEqual(disclosure.blocks[0]["text"], "released")
        self.assertEqual(empty.blocks, ())
        self.assertNotIn("released", repr(disclosure))
        self.assertNotIn("response", set(disclosure.payload))
        with self.assertRaises(TypeError):
            disclosure.payload["blocks"] = []  # type: ignore[index]
        with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
            contract.AgentRunSequentialPublicResponseDisclosure(
                {
                    "schema_id": (
                        contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID
                    ),
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "x" * 1_048_520}],
                }
            )
        with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
            contract.AgentRunSequentialPublicResponseDisclosure(
                {**dict(disclosure.payload), "run_id": "must-not-enter"}
            )

    def test_digest_and_serialization_apis_require_exact_closed_values(self) -> None:
        with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
            contract.agent_run_sequential_response_construction_selection_digest(
                _selection()  # type: ignore[arg-type]
            )
        with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
            contract.agent_run_sequential_response_construction_display_digest(
                _display()  # type: ignore[arg-type]
            )
        with self.assertRaises(contract.AgentRunSequentialResponseConstructionValidationError):
            contract.serialize_agent_run_sequential_public_text_subject(
                {"schema_version": 1, "blocks": []}  # type: ignore[arg-type]
            )


if __name__ == "__main__":
    unittest.main()
