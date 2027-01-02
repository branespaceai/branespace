from __future__ import annotations

import unittest
from types import MappingProxyType

from pydantic import ValidationError

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    build_sequential_run_prepare_result,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    ProfileAwareAgentRunInspectionKind,
    ProfileAwareAgentRunInspectionProjection,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schemas import (
    LegacyAgentRunInspectionResponse,
    SequentialComputerOperationApprovalDecisionSchema,
    SequentialRunCancellationRequestSchema,
    SequentialRunInitialApprovalDecisionSchema,
    SequentialRunInitialApprovalHttpRequestSchema,
    SequentialRunInspectionResponse,
    SequentialRunPrepareRequestSchema,
    SequentialRunStartRequestSchema,
    profile_aware_agent_run_inspection_response,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.support.agents.sequential.challenge_vectors import _id, plan_payload, prepare_payload
from tests.support.agents.sequential.http_vectors import (
    _TOKEN,
)
from tests.support.computer.resources.descriptors import _descriptor

_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_DIGEST_1 = "sha256:" + ("1" * 64)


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


def _transport_fields(*, web: bool) -> dict[str, object]:
    return {
        "memory_mode": "disabled",
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "computer_predicates": _predicates(web=web),
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "transport contract"}],
        },
    }


def _prepare_request_payload(*, web: bool = False) -> dict[str, object]:
    return {
        **prepare_payload(presenter_session_id=_id(14) if web else None),
        "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
        **_transport_fields(web=web),
    }


def _plan_payload(*, web: bool, descriptor_digest: str) -> dict[str, object]:
    return {
        **plan_payload(
            descriptor_digest=descriptor_digest,
            command_origin="local.http" if web else "local.cli",
            presenter_id=(
                SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
                if web
                else SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
            ),
            approval_method=(
                SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
                if web
                else SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
            ),
            presenter_session_id=_id(14) if web else None,
        ),
        "schema_id": "agent.run.plan.sequential_trusted_host.v1",
        **_transport_fields(web=web),
        "memory_plugin_id": None,
        "issued_at": "2026-08-02T10:00:00Z",
        "challenge_expires_at": "2026-08-02T10:05:00Z",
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


class SequentialHttpContractSchemaTests(unittest.TestCase):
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

    def test_historical_tool_grant_requires_the_saved_revision(self):
        validate = FunctionToolGrantRequirementResponse.model_validate
        row = self._requirement(grant_status="historical", grant_revision=41)
        self.assertEqual(validate(row).grant_revision, 41)
        for revision in (None, 0, -1):
            with self.subTest(revision=revision), self.assertRaises(ValidationError):
                validate({**row, "grant_revision": revision})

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


if __name__ == "__main__":
    unittest.main()
