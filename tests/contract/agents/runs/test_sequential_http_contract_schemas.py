from __future__ import annotations

import unittest
from types import MappingProxyType

from pydantic import ValidationError

from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    build_sequential_run_prepare_result,
    new_sequential_run_approval_decision_result,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPlan,
    build_sequential_computer_operation_approval_packet,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
    SequentialComputerOperationApprovalDecisionProjection,
    SequentialComputerOperationApprovalDecisionState,
    SequentialComputerOperationApprovalQueryProjection,
    SequentialComputerOperationApprovalQueryState,
    SequentialRunCompositionOptionsProjection,
    SequentialRunComputerOptionProjection,
    SequentialRunMemoryBoundOptionProjection,
    SequentialRunModelOptionProjection,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schemas import (
    LegacyAgentRunInspectionResponse,
    SequentialComputerOperationApprovalDecisionResultResponse,
    SequentialComputerOperationApprovalDecisionSchema,
    SequentialComputerOperationApprovalHttpRequestSchema,
    SequentialComputerOperationApprovalPlanResponse,
    SequentialComputerOperationApprovalQueryResponse,
    SequentialRunCancellationRequestSchema,
    SequentialRunCancellationResultResponse,
    SequentialRunCompositionOptionsResponse,
    SequentialRunDisplayedPlanSchema,
    SequentialRunInitialApprovalDecisionResultResponse,
    SequentialRunInitialApprovalDecisionSchema,
    SequentialRunInitialApprovalHttpRequestSchema,
    SequentialRunInspectionQuerySchema,
    SequentialRunInspectionResponse,
    SequentialRunPrepareRequestSchema,
    SequentialRunPrepareResultResponse,
    SequentialRunStartRequestSchema,
    SequentialRunStartResultResponse,
    profile_aware_agent_run_inspection_response,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_schemas import (
    FunctionToolTurnSubmitRequest,
)
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionRunDefaultsRequest,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
    FunctionToolGrantReviewQuery,
)
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_OPERATION_NONCE = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_COMPUTER_SELECTION_ID = "sha256:" + ("a" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _agent_request() -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": "transport contract"}],
    }


def _predicates(*, web: bool) -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation" if web else "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def _prepare_request_payload(*, web: bool = False) -> dict[str, object]:
    return {
        "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
        "schema_version": 1,
        "agent_provider_id": "agent.example",
        "model_provider_id": "model.example",
        "model_id": "example-model",
        "presenter_session_id": _id(14) if web else None,
        "memory_mode": "disabled",
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": _id(5),
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(web=web),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "request": _agent_request(),
    }


def _plan_payload(*, web: bool, descriptor_digest: str) -> dict[str, object]:
    return {
        "schema_id": "agent.run.plan.sequential_trusted_host.v1",
        "schema_version": 1,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "challenge_id": _id(1),
        "invocation_id": _id(2),
        "host_generation_id": _id(4),
        "command_name": "kernel.agent_runs.invoke",
        "command_origin": "local.http" if web else "local.cli",
        "actor_id": "local.node.operator",
        "authority_scope": "app_home:/tmp/brane",
        "presenter_id": (
            SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
            if web
            else SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
        ),
        "approval_method": (
            SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
            if web
            else SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
        ),
        "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
        "presenter_nonce": _NONCE,
        "presenter_session_id": _id(14) if web else None,
        "agent_worker_trust_class": "trusted_local_plugin",
        "agent_worker_containment": "none",
        "agent_provider_id": "agent.example",
        "agent_provider_plugin_id": "plugin.agent.example",
        "agent_runtime_artifact_revision": _DIGEST_1,
        "model_provider_id": "model.example",
        "model_provider_plugin_id": "plugin.model.example",
        "model_id": "example-model",
        "model_provider_class": "cloud_api",
        "model_data_egress_class": "external_provider",
        "memory_mode": "disabled",
        "memory_plugin_id": None,
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "resource_reference": _id(5),
        "resource_descriptor_digest": descriptor_digest,
        "principal_class": "current_user",
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(web=web),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "concurrency": 1,
        "agent_binding_digest": _DIGEST_3,
        "computer_binding_digest": _DIGEST_4,
        "policy_digest": _DIGEST_5,
        "limits_digest": _DIGEST_6,
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "issued_at": "2026-08-02T10:00:00Z",
        "challenge_expires_at": "2026-08-02T10:05:00Z",
        "request_schema_id": "agent.run.request.v1",
        "request": _agent_request(),
    }


def _prepare_result(*, web: bool = False):
    descriptor = _descriptor()
    request = SequentialRunPrepareRequest(_prepare_request_payload(web=web))
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    plan = SequentialRunDisplayedPlan(
        _plan_payload(web=web, descriptor_digest=descriptor.descriptor_digest)
    )
    return build_sequential_run_prepare_result(packet, plan)


def _web_proof(
    *,
    target_kind: str,
    target_id: str,
    commitment: str,
    fingerprint: str,
    decision: str = "approve",
    presenter_nonce: str = _NONCE,
) -> dict[str, object]:
    return {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": _id(14),
        "target_kind": target_kind,
        "target_id": target_id,
        "decision": decision,
        "target_commitment": commitment,
        "fingerprint": fingerprint,
        "actor_id": "local.node.operator",
        "authority_scope": "app_home:/tmp/brane",
        "shell_origin": "http://127.0.0.1:8766",
        "presenter_nonce": presenter_nonce,
        "issued_at": "2026-08-02T10:00:02Z",
        "expires_at": "2026-08-02T10:05:00Z",
        "mac": "hmac-sha256:" + ("a" * 64),
    }


def _operation_packet(*, web: bool = True):
    request = {
        "schema_version": 1,
        "executable": "/bin/printf",
        "arguments": ["%s", "hello"],
        "cwd": "/tmp",
    }
    plan = SequentialComputerOperationApprovalPlan.from_payload(
        {
            "schema_id": "agent.run.computer_operation_approval_plan.v1",
            "schema_version": 1,
            "approval_id": _id(12),
            "invocation_id": _id(2),
            "job_id": _id(3),
            "run_id": _id(4),
            "delegation_id": _id(5),
            "worker_generation_id": _id(6),
            "callback_ordinal": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation",
            "expected_delegation_revision": 1,
            "operation_id": _id(7),
            "prospective_allowance_ordinal": 1,
            "operation_request_commitment": "hmac-sha256:" + ("b" * 64),
            "resource_reference": _id(8),
            "principal_class": "current_user",
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "presenter_session_id": _id(14) if web else None,
            "presenter_nonce": _OPERATION_NONCE,
            "issued_at": "2026-08-02T10:01:00Z",
            "expires_at": "2026-08-02T10:02:00Z",
            "request": request,
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    return build_sequential_computer_operation_approval_packet(
        plan,
        challenge_token=_TOKEN,
    )


def _command_payload(*, namespace: AgentRunSequentialCommandNamespace) -> dict[str, object]:
    cancellation = namespace is AgentRunSequentialCommandNamespace.CANCELLATION
    return {
        "schema_id": "agent.run.sequential.command_result.v1",
        "schema_version": 1,
        "state": "cancelled" if cancellation else "succeeded",
        "lifecycle_present": True,
        "challenge_id": None if cancellation else _id(1),
        "invocation_id": _id(2),
        "job_id": _id(3),
        "run_id": _id(4),
        "delegation_id": _id(5),
        "reason_code": "operator_cancelled" if cancellation else None,
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": (
            None
            if cancellation
            else {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": _id(3),
                "run_id": _id(4),
                "move_count": 0,
                "final_move_id": None,
                "output": [{"type": "text", "text": "done"}],
            }
        ),
        "observation_lane_state": "disabled",
    }


class SequentialHttpContractSchemaTests(unittest.TestCase):
    def test_numeric_request_limits_use_exact_representation_not_operational_ceilings(self):
        limits = {"computer_allowance": 17, "delegation_lifetime_seconds": 3601}
        schemas = (
            (SequentialRunPrepareRequestSchema, _prepare_request_payload()),
            (
                SequentialRunDisplayedPlanSchema,
                _plan_payload(web=False, descriptor_digest=_descriptor().descriptor_digest),
            ),
            (AgentSessionRunDefaultsRequest, {"response_operators": None}),
            (FunctionToolGrantReviewQuery, {"expected_revision": "rev_" + "a" * 32}),
            (
                FunctionToolTurnSubmitRequest,
                {
                    "preset_id": "preset_" + "a" * 32,
                    "expected_revision": "rev_" + "a" * 32,
                    "goal": [{"type": "text", "text": "Boundary validation"}],
                },
            ),
        )
        for schema, base in schemas:
            for values in (limits, dict.fromkeys(limits, MAX_EXACT_INTEGER)):
                with self.subTest(schema=schema.__name__, values=values):
                    parsed = schema.model_validate({**base, **values})
                    for key, value in values.items():
                        self.assertEqual(getattr(parsed, key), value)
            for key in limits:
                for value in (True, 0, -1, 1.5, "17", MAX_EXACT_INTEGER + 1):
                    with (
                        self.subTest(schema=schema.__name__, key=key, value=value),
                        self.assertRaises(ValidationError),
                    ):
                        schema.model_validate({**base, **limits, key: value})

    def test_larger_allowance_does_not_relax_the_predicate_count_limit(self):
        payload = {**_prepare_request_payload(), "computer_allowance": 100}
        payload["computer_predicates"] = [
            {**_predicates(web=False)[0], "predicate_ordinal": index} for index in range(1, 18)
        ]
        with self.assertRaises(ValidationError):
            SequentialRunPrepareRequestSchema.model_validate(payload)

    def test_operation_allowance_ordinal_is_independent_of_predicate_ordinal(self):
        payload = to_json_compatible(_operation_packet().plan.payload)
        for value in (17, MAX_EXACT_INTEGER):
            parsed = SequentialComputerOperationApprovalPlanResponse.model_validate(
                {
                    **payload,
                    "prospective_allowance_ordinal": value,
                }
            )
            self.assertEqual(parsed.prospective_allowance_ordinal, value)
        for key, invalid_values in (
            ("prospective_allowance_ordinal", (True, 0, -1, 1.5, MAX_EXACT_INTEGER + 1)),
            ("predicate_ordinal", (17,)),
        ):
            for value in invalid_values:
                with self.subTest(key=key, value=value), self.assertRaises(ValidationError):
                    SequentialComputerOperationApprovalPlanResponse.model_validate(
                        {
                            **payload,
                            key: value,
                        }
                    )

    def test_numeric_literals_are_strict_and_non_boolean(self) -> None:
        cancel_payload = {
            "schema_id": "agent.run.cancel_request.sequential_trusted_host.v1",
            "schema_version": 1,
            "job_id": _id(3),
            "run_id": _id(4),
            "expected_delegation_revision": 2,
        }
        for value in (True, 1.0):
            with self.subTest(schema_version=value), self.assertRaises(ValidationError):
                SequentialRunCancellationRequestSchema.model_validate(
                    {**cancel_payload, "schema_version": value}
                )

        composition = {
            "schema_id": "agent.run.sequential.composition_options.v2",
            "schema_version": 2,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "host_generation_id": _id(1),
            "agent_provider_id": "agent.example",
            "model_options": [],
            "memory_disabled_available": 1,
            "memory_bound_options": [],
            "computer_options": [],
        }
        with self.assertRaises(ValidationError):
            SequentialRunCompositionOptionsResponse.model_validate(composition)

        query = SequentialRunInspectionQuerySchema.model_validate({})
        self.assertEqual((query.after_sequence, query.page_limit), (0, 256))
        for changes in (
            {"after_sequence": True},
            {"after_sequence": "1"},
            {"page_limit": 1.0},
            {"page_limit": 257},
        ):
            with self.subTest(query_changes=changes), self.assertRaises(ValidationError):
                SequentialRunInspectionQuerySchema.model_validate(changes)

    def test_prepare_request_preserves_optional_metadata_and_exact_domain_shape(self) -> None:
        payload = _prepare_request_payload()
        request = SequentialRunPrepareRequestSchema.model_validate(payload)
        self.assertEqual(request.to_payload(), payload)
        self.assertEqual(request.to_domain().payload, SequentialRunPrepareRequest(payload).payload)

        invalid = dict(payload)
        invalid["memory_recall_provider_id"] = "memory.recall"
        with self.assertRaises(ValidationError):
            SequentialRunPrepareRequestSchema.model_validate(invalid)

        invalid = dict(payload)
        invalid["computer_allowance"] = True
        with self.assertRaises(ValidationError):
            SequentialRunPrepareRequestSchema.model_validate(invalid)

    def test_prepare_result_round_trips_the_exact_sensitive_domain_value(self) -> None:
        result = _prepare_result()
        response = SequentialRunPrepareResultResponse.from_domain(result)
        self.assertEqual(
            response.model_dump(mode="json", exclude_unset=True), result.to_transport_payload()
        )

        forged = dict(result.to_transport_payload())
        forged["fingerprint"] = "0" * 16
        with self.assertRaises(ValidationError):
            SequentialRunPrepareResultResponse.model_validate(forged)

    def test_initial_decision_enforces_cli_web_nullable_cross_products(self) -> None:
        cli = _prepare_result()
        cli_payload = {
            "schema_id": "agent.run.approval_decision.sequential_trusted_host.v1",
            "schema_version": 1,
            "challenge_packet": to_json_compatible(cli.challenge_packet.to_transport_payload()),
            "decision": "approve",
            "presenter_proof": None,
        }
        SequentialRunInitialApprovalDecisionSchema.model_validate(cli_payload)

        web = _prepare_result(web=True)
        web_payload = {
            "schema_id": "agent.run.approval_decision.sequential_trusted_host.v1",
            "schema_version": 1,
            "challenge_packet": to_json_compatible(web.challenge_packet.to_transport_payload()),
            "decision": "approve",
            "presenter_proof": _web_proof(
                target_kind="run_plan",
                target_id=web.challenge_packet.challenge_id,
                commitment=web.plan_commitment,
                fingerprint=web.fingerprint,
            ),
        }
        SequentialRunInitialApprovalDecisionSchema.model_validate(web_payload)
        SequentialRunInitialApprovalHttpRequestSchema.model_validate(web_payload)

        with self.assertRaises(ValidationError):
            SequentialRunInitialApprovalHttpRequestSchema.model_validate(cli_payload)

        for changes in (
            {"presenter_proof": None},
            {
                "presenter_proof": {
                    **web_payload["presenter_proof"],
                    "target_id": _id(99),
                }
            },
            {"approved": True},
            {"confirmed": False},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                SequentialRunInitialApprovalDecisionSchema.model_validate(
                    {**web_payload, **changes}
                )

    def test_initial_decision_result_revalidates_the_kernel_dto(self) -> None:
        result = new_sequential_run_approval_decision_result(
            challenge_id=_id(1),
            state=SequentialRunApprovalDecisionResultState.APPROVED,
        )
        response = SequentialRunInitialApprovalDecisionResultResponse.from_domain(result)
        self.assertEqual(response.state, "approved")

    def test_composition_options_revalidate_safe_descriptors_order_and_uniqueness(self) -> None:
        descriptor = _descriptor()
        projection = SequentialRunCompositionOptionsProjection(
            execution_profile="agent.run.sequential.trusted_host.v1",
            host_generation_id=_id(90),
            agent_provider_id="agent.example",
            model_options=(
                SequentialRunModelOptionProjection(
                    model_provider_id="model.example",
                    model_id="model-a",
                    model_provider_class="cloud_api",
                    model_data_egress_class="external_provider",
                ),
            ),
            memory_disabled_available=True,
            memory_bound_options=(
                SequentialRunMemoryBoundOptionProjection(
                    memory_recall_provider_id="memory.recall",
                    memory_observe_provider_id="memory.observe",
                    memory_plugin_id="plugin.memory",
                    memory_scope_id="scope.one",
                ),
            ),
            computer_options=(
                SequentialRunComputerOptionProjection(
                    computer_selection_id=_COMPUTER_SELECTION_ID,
                    resource_reference=descriptor.resource_reference,
                    descriptor=descriptor,
                ),
            ),
        )
        response = SequentialRunCompositionOptionsResponse.from_projection(projection)
        self.assertTrue(response.memory_disabled_available)
        self.assertEqual(response.schema_version, 2)
        self.assertEqual(
            response.computer_options[0].computer_selection_id,
            _COMPUTER_SELECTION_ID,
        )
        self.assertEqual(
            response.computer_options[0].resource_reference, descriptor.resource_reference
        )

        duplicate = response.model_dump(mode="json")
        duplicate["model_options"] *= 2
        with self.assertRaises(ValidationError):
            SequentialRunCompositionOptionsResponse.model_validate(duplicate)

        duplicate_computer = response.model_dump(mode="json")
        duplicate_computer["computer_options"] *= 2
        with self.assertRaises(ValidationError):
            SequentialRunCompositionOptionsResponse.model_validate(duplicate_computer)

        malformed_selection = response.model_dump(mode="json")
        malformed_selection["computer_options"][0]["computer_selection_id"] = "sha256:" + ("A" * 64)
        with self.assertRaises(ValidationError):
            SequentialRunCompositionOptionsResponse.model_validate(malformed_selection)

        for invalid_scope in (
            "invalid scope",
            "Uppercase.scope",
            "scope..gap",
            "scope-hyphen",
            "scope." + ("x" * 250),
        ):
            with self.subTest(invalid_scope=invalid_scope), self.assertRaises(ValueError):
                SequentialRunMemoryBoundOptionProjection(
                    memory_recall_provider_id="memory.recall",
                    memory_observe_provider_id="memory.observe",
                    memory_plugin_id="plugin.memory",
                    memory_scope_id=invalid_scope,
                )

    def test_operation_query_and_decision_are_closed_correlated_and_revalidated(self) -> None:
        packet = _operation_packet()
        query = SequentialComputerOperationApprovalQueryResponse.from_projection(
            SequentialComputerOperationApprovalQueryProjection(
                state=SequentialComputerOperationApprovalQueryState.PENDING,
                approval_id=packet.plan.approval_id,
                packet_payload=packet.payload,
                computer_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )
        )
        self.assertEqual(query.state, "pending")
        assert query.packet is not None

        decision_payload = {
            "schema_id": "agent.run.computer_operation_approval_decision.v1",
            "schema_version": 1,
            "approval_id": packet.plan.approval_id,
            "approval_plan_commitment": packet.approval_plan_commitment,
            "decision": "approve",
            "presenter_proof": _web_proof(
                target_kind="computer_operation",
                target_id=packet.plan.approval_id,
                commitment=packet.approval_plan_commitment,
                fingerprint=packet.fingerprint,
                presenter_nonce=_OPERATION_NONCE,
            ),
        }
        SequentialComputerOperationApprovalDecisionSchema.model_validate(decision_payload)
        SequentialComputerOperationApprovalHttpRequestSchema.model_validate(decision_payload)
        with self.assertRaises(ValidationError):
            SequentialComputerOperationApprovalHttpRequestSchema.model_validate(
                {**decision_payload, "presenter_proof": None}
            )
        for field_name in ("approved", "confirmed", "idempotency_key"):
            with self.subTest(field_name=field_name), self.assertRaises(ValidationError):
                SequentialComputerOperationApprovalDecisionSchema.model_validate(
                    {**decision_payload, field_name: True}
                )

        result = SequentialComputerOperationApprovalDecisionResultResponse.from_projection(
            SequentialComputerOperationApprovalDecisionProjection(
                approval_id=packet.plan.approval_id,
                state=SequentialComputerOperationApprovalDecisionState.APPROVED,
            )
        )
        self.assertEqual(result.state, "approved")

    def test_operation_query_nonpending_states_carry_no_packet_material(self) -> None:
        response = SequentialComputerOperationApprovalQueryResponse.from_projection(
            SequentialComputerOperationApprovalQueryProjection(
                state=SequentialComputerOperationApprovalQueryState.NONE,
                approval_id=None,
                packet_payload=None,
            )
        )
        self.assertIsNone(response.packet)
        invalid = response.model_dump(mode="json")
        invalid["approval_id"] = _id(12)
        with self.assertRaises(ValidationError):
            SequentialComputerOperationApprovalQueryResponse.model_validate(invalid)

        cli_packet = _operation_packet(web=False)
        with self.assertRaises(ValueError):
            SequentialComputerOperationApprovalQueryResponse.from_projection(
                SequentialComputerOperationApprovalQueryProjection(
                    state=SequentialComputerOperationApprovalQueryState.PENDING,
                    approval_id=cli_packet.plan.approval_id,
                    packet_payload=cli_packet.payload,
                    computer_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
                )
            )

    def test_start_and_cancel_keep_headers_outside_closed_bodies(self) -> None:
        packet = to_json_compatible(_prepare_result().challenge_packet.to_transport_payload())
        start = SequentialRunStartRequestSchema.model_validate(packet)
        self.assertEqual(start.to_payload(), packet)
        for field_name in ("idempotency_key", "authorization", "authority_scope"):
            with self.subTest(start_field=field_name), self.assertRaises(ValidationError):
                SequentialRunStartRequestSchema.model_validate({**packet, field_name: "secret"})

        cancel_payload = {
            "schema_id": "agent.run.cancel_request.sequential_trusted_host.v1",
            "schema_version": 1,
            "job_id": _id(3),
            "run_id": _id(4),
            "expected_delegation_revision": 2,
        }
        cancel = SequentialRunCancellationRequestSchema.model_validate(cancel_payload)
        self.assertEqual(cancel.to_payload(), cancel_payload)
        for changes in (
            {"expected_delegation_revision": True},
            {"idempotency_key": "secret"},
            {"presenter_session_id": _id(14)},
        ):
            with self.subTest(cancel_changes=changes), self.assertRaises(ValidationError):
                SequentialRunCancellationRequestSchema.model_validate({**cancel_payload, **changes})

    def test_command_results_revalidate_in_their_exact_route_namespace(self) -> None:
        start = parse_agent_run_sequential_command_result(
            _command_payload(namespace=AgentRunSequentialCommandNamespace.START),
            command_namespace=AgentRunSequentialCommandNamespace.START,
        )
        cancel = parse_agent_run_sequential_command_result(
            _command_payload(namespace=AgentRunSequentialCommandNamespace.CANCELLATION),
            command_namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
        )
        self.assertEqual(SequentialRunStartResultResponse.from_domain(start).state, "succeeded")
        self.assertEqual(
            SequentialRunCancellationResultResponse.from_domain(cancel).state,
            "cancelled",
        )
        with self.assertRaises(ValueError):
            SequentialRunCancellationResultResponse.from_domain(start)

    def test_profile_aware_adapter_keeps_sequential_inspection_as_exact_top_level(self) -> None:
        sequential_payload = {
            "schema_id": "agent.run.sequential.inspection.v1",
            "schema_version": 1,
            "classification": "invalid",
            "reason_code": "structural_invalid",
            "record": None,
        }
        sequential = profile_aware_agent_run_inspection_response(
            ProfileAwareAgentRunInspectionProjection(
                profile_kind=ProfileAwareAgentRunInspectionKind.SEQUENTIAL,
                execution_profile="agent.run.sequential.trusted_host.v1",
                sequential_payload=MappingProxyType(sequential_payload),
                legacy_payload=None,
            )
        )
        self.assertIsInstance(sequential, SequentialRunInspectionResponse)
        self.assertEqual(sequential.model_dump(mode="json"), sequential_payload)
        self.assertNotIn("profile_kind", sequential.model_dump(mode="json"))

        legacy_payload = {
            "app_home": "/tmp/brane",
            "job_id": _id(3),
            "inspection_state": "invalid",
            "inspection_reason": "agent_lifecycle_invalid",
            "agent_run_invocation_id": None,
            "run_id": None,
            "move_id": None,
            "child_model_invocation_id": None,
            "job_state": None,
            "run_state": None,
            "move_state": None,
            "relation_id": None,
            "outer_trace_event_id": None,
            "failure_closure_event_id": None,
            "errors": ["job row count must be exactly 1; found 0."],
        }
        legacy = profile_aware_agent_run_inspection_response(
            ProfileAwareAgentRunInspectionProjection(
                profile_kind=ProfileAwareAgentRunInspectionKind.LEGACY,
                execution_profile=None,
                sequential_payload=None,
                legacy_payload=MappingProxyType(legacy_payload),
            )
        )
        self.assertIsInstance(legacy, LegacyAgentRunInspectionResponse)

    def test_raw_approval_flags_are_absent_from_every_body_schema(self) -> None:
        body_models = (
            SequentialRunPrepareRequestSchema,
            SequentialRunInitialApprovalDecisionSchema,
            SequentialComputerOperationApprovalDecisionSchema,
            SequentialRunCancellationRequestSchema,
            SequentialRunStartRequestSchema,
        )
        for model in body_models:
            with self.subTest(model=model.__name__):
                self.assertNotIn("approved", model.model_fields)
                self.assertNotIn("confirmed", model.model_fields)
                self.assertNotIn("authorization", model.model_fields)
                self.assertNotIn("idempotency_key", model.model_fields)

    def test_sensitive_transport_models_have_content_free_representations(self) -> None:
        prepare_result = _prepare_result(web=True)
        prepare_response = SequentialRunPrepareResultResponse.from_domain(prepare_result)
        initial_decision = SequentialRunInitialApprovalHttpRequestSchema.model_validate(
            {
                "schema_id": "agent.run.approval_decision.sequential_trusted_host.v1",
                "schema_version": 1,
                "challenge_packet": to_json_compatible(
                    prepare_result.challenge_packet.to_transport_payload()
                ),
                "decision": "approve",
                "presenter_proof": _web_proof(
                    target_kind="run_plan",
                    target_id=prepare_result.challenge_packet.challenge_id,
                    commitment=prepare_result.plan_commitment,
                    fingerprint=prepare_result.fingerprint,
                ),
            }
        )
        operation_packet = _operation_packet()
        operation_query = SequentialComputerOperationApprovalQueryResponse.from_projection(
            SequentialComputerOperationApprovalQueryProjection(
                state=SequentialComputerOperationApprovalQueryState.PENDING,
                approval_id=operation_packet.plan.approval_id,
                packet_payload=operation_packet.payload,
                computer_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
            )
        )
        forbidden_material = (
            _TOKEN,
            "transport contract",
            "/bin/printf",
            "hello",
            "hmac-sha256:" + ("a" * 64),
        )
        for model in (prepare_response, initial_decision, operation_query):
            for rendered in (repr(model), str(model)):
                with self.subTest(model=type(model).__name__, rendered=rendered):
                    for material in forbidden_material:
                        self.assertNotIn(material, rendered)

        packet_payload = to_json_compatible(prepare_result.challenge_packet.to_transport_payload())
        try:
            SequentialRunStartRequestSchema.model_validate({**packet_payload, "approved": True})
        except ValidationError as exc:
            self.assertNotIn(_TOKEN, str(exc))
            self.assertNotIn(_TOKEN, repr(exc))
        else:
            self.fail("closed start packet unexpectedly accepted an approval flag.")


class FunctionToolExecutionGrantSchemaTests(unittest.TestCase):
    @staticmethod
    def _requirement(**changes):
        return {
            "requirement_id": _id(71),
            "role": "leaf_effect",
            "grant": {
                "caller_plugin_id": "fixture.agent",
                "capability_name": "example.operation",
                "risk_class": "high",
                "authority_scope_schema_id": "agent.tool.execution.authority_scope.v1",
                "authority_scope_digest": _DIGEST_1,
            },
            "grant_status": "missing",
            "grant_revision": None,
            "tool_binding_id": _id(72),
            "destination": "fixture.provider",
            "effect_class": "idempotent_write",
            "data_egress_class": "none",
            "operation_approval_class": "per_operation",
            "revocation_scope": "all_exact_grant_dependents",
            "authentication_class": "none",
            **changes,
        }

    def test_generic_execution_grants_keep_registered_effect_and_egress(self):
        for effect in (
            "read_only",
            "idempotent_write",
            "non_idempotent_write",
            "unclassified_external",
        ):
            for egress in ("none", "external_provider"):
                with self.subTest(effect=effect, egress=egress):
                    value = self._requirement(effect_class=effect, data_egress_class=egress)
                    leaf = FunctionToolGrantRequirementResponse.model_validate(value)
                    self.assertEqual(leaf.grant.capability_name, "example.operation")
                    self.assertEqual(leaf.effect_class, effect)
                    self.assertEqual(leaf.data_egress_class, egress)
                    value["role"] = "agent_use"
                    value["grant"] = {
                        **value["grant"],
                        "capability_name": "agent.run.tool_use",
                        "risk_class": "critical",
                        "authority_scope_schema_id": "agent.run.tool_use.authority_scope.v1",
                    }
                    FunctionToolGrantRequirementResponse.model_validate(value)

    def test_execution_grants_reject_unapproved_authentication_egress_and_delegation(self):
        for change in (
            {"authentication_class": "oauth_bearer"},
            {"authentication_class": "static_bearer"},
            {"data_egress_class": "local_network"},
            {"effect_class": "invented_effect"},
            {"operation_approval_class": "run_delegated"},
        ):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                FunctionToolGrantRequirementResponse.model_validate(self._requirement(**change))

    def test_legacy_read_and_mcp_scopes_cannot_adopt_generic_write_policy(self):
        for scope in ("agent.tool.read.authority_scope.v1", "mcp.tool.invoke.authority_scope.v1"):
            value = self._requirement()
            value["grant"]["authority_scope_schema_id"] = scope
            with self.subTest(scope=scope), self.assertRaises(ValidationError):
                FunctionToolGrantRequirementResponse.model_validate(value)


if __name__ == "__main__":
    unittest.main()
