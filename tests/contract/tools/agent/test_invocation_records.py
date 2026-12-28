from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    RunToolLimits,
    ToolInvocationReservation,
    tool_invocation_dispatch_fact,
    tool_invocation_settlement_fact,
    validate_tool_invocation_dispatch_fact,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from tests.contract.tools.agent.test_binding_authority import DIGEST

from .test_binding_authority import (
    IDENTITY,
    OTHER_IDENTITY,
    remote_binding_payload,
    typed_binding_payload,
)
from .test_run_approvals import DEADLINE, ISSUED, NOW, approval_payload


def reservation_payload(*, remote=False, authentication="none", binding_payload=None):
    binding = SavedToolBinding(
        binding_payload
        if binding_payload is not None
        else remote_binding_payload(authentication)
        if remote
        else typed_binding_payload()
    )
    bindings = SavedToolBindingSet((binding,))
    approved = ToolOperationApproval(approval_payload(bindings)).transition(
        "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
    )
    return {
        "schema_id": "agent.run.tool_invocation.reservation.v1",
        "schema_version": 1,
        "invocation_id": IDENTITY,
        "move_id": OTHER_IDENTITY,
        "approved_record": approved.payload,
        "limits": RunToolLimits.from_bindings(
            bindings, issued_at=ISSUED, deadline=DEADLINE
        ).payload,
        "argument_bytes": 45,
        "result_limit_bytes": 65536,
        "issued_at": NOW,
        "deadline": "2026-09-06T10:01:01Z",
        "nonce": OTHER_IDENTITY,
        "oauth_fences": {
            "credential_revision": 1 if authentication == "oauth_bearer" else None,
            "access_token_release_seal_digest": DIGEST
            if authentication == "oauth_bearer"
            else None,
            "credential_use_fence_digest": DIGEST if authentication == "oauth_bearer" else None,
        },
    }


def observation(reservation, *, success=False, confirmed=False, stage="response"):
    return ToolObservation(
        {
            "schema_id": "agent.run.sequential.tool_observation.v1",
            "schema_version": 1,
            "model_call_id": reservation.approval.payload["proposal_id"],
            "tool_alias": reservation.tool_alias,
            "settlement": "succeeded" if success else "failed",
            "failure_kind": None if success else "provider_failed",
            "effect_certainty": "confirmed" if confirmed else "no_effect",
            "stage": stage,
            "recovery": "stop" if confirmed and not success else "engine_may_replan",
            "diagnostic_code": None if success else "provider_failed",
        }
    )


def _settle(
    reservation, observation, *, dispatched=True, response_admission_digest=None, result_bytes=0
):
    return tool_invocation_settlement_fact(
        reservation,
        observation=observation,
        dispatched=dispatched,
        response_admission_digest=response_admission_digest,
        result_bytes=result_bytes,
        settled_at=NOW,
    )


class ToolInvocationRecordContractTests(unittest.TestCase):
    def test_changed_reservation_payload_and_substituted_reader_use_original_validation(self):
        reservation = ToolInvocationReservation(reservation_payload())
        _ = reservation.operation_seal_digest
        original = ToolOperationApproval.__post_init__
        with patch.object(
            ToolOperationApproval, "__post_init__", autospec=True, side_effect=original
        ) as reader:
            self.assertEqual(reservation.approval.payload, reservation.payload["approved_record"])
            self.assertEqual(reader.call_count, 1)
        changed = dict(reservation.payload)
        changed["approved_record"] = dict(changed["approved_record"]) | {"revision": -1}
        object.__setattr__(reservation, "payload", changed)
        with self.assertRaises(AgentToolContractValidationError):
            _ = reservation.approval
        with self.assertRaises(AgentToolContractValidationError):
            _ = reservation.operation_seal_digest

    def test_closed_reservation_and_exact_limits_reject_coercion_and_widening(self):
        raw = reservation_payload()
        for change in (
            {"schema_version": True},
            {"argument_bytes": True},
            {"argument_bytes": 65537},
            {"result_limit_bytes": 0},
            {"deadline": "2026-09-06T10:01:02Z"},
            {"arguments": {"private": "payload"}},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                ToolInvocationReservation(raw | change)
        for change in (
            {"maximum_calls": 33},
            {"maximum_argument_bytes": 2097153},
            {"maximum_result_bytes": 262145},
            {"per_tool": []},
            {"maximum_calls": 1},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                RunToolLimits(raw["limits"] | change)

    def test_dispatch_fence_commits_exact_time_reservation_and_oauth_fence(self):
        reservation = ToolInvocationReservation(reservation_payload())
        fact = tool_invocation_dispatch_fact(reservation, dispatched_at=NOW)
        with self.assertRaises(AgentToolContractValidationError):
            validate_tool_invocation_dispatch_fact(
                reservation, fact | {"dispatched_at": "2026-09-06T10:00:02Z"}
            )
        for instant in (ISSUED, reservation.payload["deadline"], DEADLINE):
            with self.subTest(instant=instant), self.assertRaises(AgentToolContractValidationError):
                tool_invocation_dispatch_fact(reservation, dispatched_at=instant)

    def test_read_only_and_failed_receipts_cannot_invent_confirmed_effect_or_material(self):
        reservation = ToolInvocationReservation(reservation_payload())
        for changes in (
            {"observation": observation(reservation, confirmed=True)},
            {"result_bytes": 1},
            {"response_admission_digest": DIGEST},
        ):
            with self.subTest(changes=changes), self.assertRaises(AgentToolContractValidationError):
                _settle(reservation, **({"observation": observation(reservation)} | changes))
