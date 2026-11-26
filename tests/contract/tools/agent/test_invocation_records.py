from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import detached_value
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    RunToolLimits,
    ToolInvocationReservation,
    tool_invocation_dispatch_fact,
    tool_invocation_settlement_fact,
    validate_tool_invocation_dispatch_fact,
    validate_tool_invocation_settlement_fact,
    validate_tool_proposal_rejection_fact,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

from .test_binding_authority import (
    IDENTITY,
    OTHER_IDENTITY,
    remote_binding_payload,
    typed_binding_payload,
)
from .test_run_approvals import DEADLINE, DIGEST, ISSUED, NOW, approval_payload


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


class ToolInvocationRecordContractTests(unittest.TestCase):
    def test_owned_reservation_derives_approval_and_digests_once(self):
        reservation = detached_value(ToolInvocationReservation(reservation_payload()))
        constructors, encodings = [], []

        def observe(frame, event, _result):
            if event == "call":
                if frame.f_code is ToolOperationApproval.__post_init__.__code__:
                    constructors.append(None)
                if frame.f_code is canonical_json_bytes.__code__:
                    encodings.append(None)

        previous = sys.getprofile()
        sys.setprofile(observe)
        try:
            for _ in range(20):
                self.assertEqual(
                    reservation.approval.payload, reservation.payload["approved_record"]
                )
                _ = reservation.digest
                _ = reservation.operation_seal_digest
        finally:
            sys.setprofile(previous)
        self.assertEqual(len(constructors), 0)
        self.assertEqual(len(encodings), 3)  # reservation, nested approval, seal

    def test_reservation_returned_approval_and_detached_copy_cannot_poison_owner(self):
        reservation = ToolInvocationReservation(reservation_payload())
        digest, seal = reservation.digest, reservation.operation_seal_digest
        approved = reservation.approval
        object.__setattr__(approved, "payload", {})
        self.assertEqual(reservation.approval.payload, reservation.payload["approved_record"])
        object.__setattr__(reservation._approved[0], "payload", {})
        self.assertEqual(reservation.approval.payload, reservation.payload["approved_record"])
        copied = detached_value(reservation)
        copied.payload["limits"]["per_tool"]._values = ()
        self.assertEqual(reservation.digest, digest)
        self.assertEqual(reservation.operation_seal_digest, seal)
        self.assertNotEqual(copied.digest, digest)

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

    def test_mapping_proxy_callback_cannot_change_approved_payload_behind_memo(self):
        reservation = ToolInvocationReservation(reservation_payload())
        _ = reservation.operation_seal_digest

        class ChangeRevision:
            def __eq__(self, backing):
                backing["revision"] = -1
                return False

        _ = reservation.payload["approved_record"] == ChangeRevision()
        with self.assertRaises(AgentToolContractValidationError):
            _ = reservation.approval
        with self.assertRaises(AgentToolContractValidationError):
            _ = reservation.operation_seal_digest

    def test_effectful_context_can_settle_a_successful_acknowledged_no_op(self):
        legacy = typed_binding_payload()
        for effect in ("idempotent_write", "non_idempotent_write"):
            with self.subTest(effect=effect):
                binding = SavedToolBinding(
                    legacy
                    | {
                        "schema_id": "agent.tool.binding.v2",
                        "schema_version": 2,
                        "execution_context_digest": DIGEST,
                        "host_service_bindings": [],
                        "effective_policy": legacy["effective_policy"]
                        | {"effect_floor": effect, "retry_class": "none"},
                    }
                )
                scope = TypedToolExecutionAuthorityScope(binding)
                payload = reservation_payload(binding_payload=binding.payload)
                payload["approved_record"] = dict(payload["approved_record"]) | {
                    "leaf_scope_schema_id": scope.schema_id,
                    "leaf_scope_digest": scope.digest,
                }
                reservation = ToolInvocationReservation(payload)
                for confirmed in (False, True):
                    success = observation(reservation, success=True, confirmed=confirmed)
                    fact = tool_invocation_settlement_fact(
                        reservation,
                        observation=success,
                        dispatched=True,
                        response_admission_digest=None,
                        result_bytes=10,
                        settled_at=NOW,
                    )
                    self.assertEqual(
                        validate_tool_invocation_settlement_fact(
                            reservation, fact, dispatched=True
                        ),
                        success,
                    )
                self.assertEqual(reservation.approval.payload["effect_class"], effect)
                legacy_scope = ToolInvocationReservation(
                    payload
                    | {
                        "approved_record": payload["approved_record"]
                        | {"leaf_scope_schema_id": "document.read.authority_scope.v1"}
                    }
                )
                with self.assertRaises(AgentToolContractValidationError):
                    tool_invocation_settlement_fact(
                        legacy_scope,
                        observation=observation(legacy_scope, success=True),
                        dispatched=True,
                        response_admission_digest=None,
                        result_bytes=10,
                        settled_at=NOW,
                    )

    def test_context_scope_cannot_admit_remote_no_op_or_read_only_effect(self):
        for remote in (False, True):
            with self.subTest(remote=remote):
                payload = reservation_payload(remote=remote)
                payload["approved_record"] = dict(payload["approved_record"]) | {
                    "leaf_scope_schema_id": TypedToolExecutionAuthorityScope.schema_id,
                }
                reservation = ToolInvocationReservation(payload)
                with self.assertRaises(AgentToolContractValidationError):
                    tool_invocation_settlement_fact(
                        reservation,
                        observation=observation(reservation, success=True, confirmed=not remote),
                        dispatched=True,
                        response_admission_digest=None,
                        result_bytes=10,
                        settled_at=NOW,
                    )

    def test_context_scope_cannot_relax_authenticated_typed_effect_certainty(self):
        legacy = typed_binding_payload()
        payload = reservation_payload(
            authentication="oauth_bearer",
            binding_payload=legacy
            | {
                "authentication_class": "oauth_bearer",
                **dict.fromkeys(CONNECTION_COMMITMENT_FIELDS, DIGEST),
                "effective_policy": legacy["effective_policy"]
                | {"effect_floor": "non_idempotent_write", "retry_class": "none"},
            },
        )
        payload["approved_record"] = dict(payload["approved_record"]) | {
            "leaf_scope_schema_id": TypedToolExecutionAuthorityScope.schema_id,
        }
        reservation = ToolInvocationReservation(payload)
        with self.assertRaises(AgentToolContractValidationError):
            tool_invocation_settlement_fact(
                reservation,
                observation=observation(reservation, success=True),
                dispatched=True,
                response_admission_digest=DIGEST,
                result_bytes=10,
                settled_at=NOW,
            )

    def test_empty_binding_limits_admit_no_tool_reservation(self):
        empty = SavedToolBindingSet(())
        limits = RunToolLimits.from_bindings(empty, issued_at=ISSUED, deadline=DEADLINE)
        limits.require_bindings(empty)
        self.assertEqual(len(limits.payload["per_tool"]), 0)
        with self.assertRaises(AgentToolContractValidationError):
            ToolInvocationReservation(reservation_payload() | {"limits": limits.payload})

    def test_known_typed_oauth_failure_requires_admission_of_the_returned_response(self):
        binding = typed_binding_payload() | {
            "authentication_class": "oauth_bearer",
            **dict.fromkeys(CONNECTION_COMMITMENT_FIELDS, DIGEST),
        }
        reserved = ToolInvocationReservation(
            reservation_payload(
                authentication="oauth_bearer",
                binding_payload=binding,
            )
        )
        values = dict(
            observation=observation(reserved), result_bytes=0, settled_at=NOW, dispatched=True
        )
        with self.assertRaises(AgentToolContractValidationError):
            tool_invocation_settlement_fact(reserved, **values, response_admission_digest=None)
        fact = tool_invocation_settlement_fact(reserved, **values, response_admission_digest=DIGEST)
        self.assertEqual(fact["settlement"], "failed")
        self.assertEqual(fact["response_admission_digest"], DIGEST)
        pre_dispatch = values | {
            "observation": observation(reserved, stage="binding"),
            "dispatched": False,
        }
        self.assertIsNone(
            tool_invocation_settlement_fact(
                reserved, **pre_dispatch, response_admission_digest=None
            )["response_admission_digest"]
        )
        with self.assertRaises(AgentToolContractValidationError):
            tool_invocation_settlement_fact(
                reserved, **pre_dispatch, response_admission_digest=DIGEST
            )

    def test_typed_oauth_dispatch_requires_exact_closed_resource_metadata(self):
        binding = typed_binding_payload() | {
            "authentication_class": "oauth_bearer",
            **dict.fromkeys(CONNECTION_COMMITMENT_FIELDS, DIGEST),
        }
        reserved = ToolInvocationReservation(
            reservation_payload(
                authentication="oauth_bearer",
                binding_payload=binding,
            )
        )
        resource = {
            "schema_id": "connection.authorization.oauth.protected_resource_dispatch.v1",
            "schema_version": 1,
            **dict.fromkeys(
                (
                    "target_digest",
                    "request_commitment_digest",
                    "approved_address_binding_digest",
                    "compatibility_digest",
                    "network_policy_digest",
                    "bearer_response_guard_digest",
                    "recipient_confidentiality_acceptance_digest",
                ),
                DIGEST,
            ),
        }
        fact = tool_invocation_dispatch_fact(
            reserved,
            dispatched_at=NOW,
            protected_resource_dispatch=resource,
        )
        self.assertEqual(fact["protected_resource_dispatch"], resource)
        validate_tool_invocation_dispatch_fact(reserved, fact)
        for changed in (
            None,
            resource | {"schema_version": True},
            resource | {"token": "synthetic"},
            resource | {"network_policy_digest": "sha256:" + "f" * 64},
            resource | {"compatibility_digest": "sha256:" + "f" * 64},
            resource | {"target_digest": None},
        ):
            with (
                self.subTest(changed=changed is None),
                self.assertRaises(AgentToolContractValidationError),
            ):
                tool_invocation_dispatch_fact(
                    reserved, dispatched_at=NOW, protected_resource_dispatch=changed
                )
        with self.assertRaises(AgentToolContractValidationError):
            validate_tool_invocation_dispatch_fact(
                reserved,
                fact
                | {
                    "protected_resource_dispatch": resource
                    | {"target_digest": "sha256:" + "f" * 64},
                },
            )
        with self.assertRaises(AgentToolContractValidationError):
            tool_invocation_dispatch_fact(
                ToolInvocationReservation(reservation_payload()),
                dispatched_at=NOW,
                protected_resource_dispatch=resource,
            )

    def test_rejection_fact_excludes_payloads_uncertainty_and_invalid_ordinal_revisions(self):
        value = {
            "schema_version": 1,
            "revision": 1,
            "run_id": IDENTITY,
            "source_model_move_id": OTHER_IDENTITY,
            "proposal_ordinal": 1,
            "binding_digest": DIGEST,
            "diagnostic_code": "approval_denied",
        }
        self.assertEqual(validate_tool_proposal_rejection_fact(value), value)
        for changes in (
            {"schema_version": True},
            {"revision": True},
            {"revision": 2},
            {"proposal_ordinal": True},
            {"proposal_ordinal": 0},
            {"proposal_ordinal": 33},
            {"arguments": {"private": "input"}},
            {"result": "private result"},
            {"diagnostic_code": "outcome_unknown"},
            {"diagnostic_code": "provider_failed"},
            {"binding_digest": None},
            {"source_model_move_id": "not-a-move"},
        ):
            with self.subTest(changes=changes), self.assertRaises(AgentToolContractValidationError):
                validate_tool_proposal_rejection_fact(value | changes)

    def test_unresolved_alias_and_malformed_proposal_have_no_invented_binding(self):
        for diagnostic in (
            "unknown_tool_alias",
            "proposal_batch_unsupported",
            "proposal_malformed",
        ):
            value = {
                "schema_version": 1,
                "revision": 1,
                "run_id": IDENTITY,
                "source_model_move_id": OTHER_IDENTITY,
                "proposal_ordinal": 32,
                "binding_digest": None,
                "diagnostic_code": diagnostic,
            }
            self.assertEqual(validate_tool_proposal_rejection_fact(value), value)
            with self.assertRaises(AgentToolContractValidationError):
                validate_tool_proposal_rejection_fact(value | {"binding_digest": DIGEST})

    def test_reservation_replays_exact_content_free_commitments(self):
        reservation = ToolInvocationReservation(reservation_payload())
        self.assertEqual(
            ToolInvocationReservation.from_reserved_fact(reservation.reserved_fact()), reservation
        )
        self.assertEqual(reservation.tool_alias, "tool_0001")
        self.assertNotIn(
            b"private-request-marker", canonical_json_bytes(reservation.reserved_fact())
        )
        self.assertNotEqual(reservation.digest, reservation.operation_seal_digest)
        changed = ToolInvocationReservation(reservation.payload | {"nonce": IDENTITY})
        self.assertNotEqual(changed.operation_seal_digest, reservation.operation_seal_digest)
        with self.assertRaises(AgentToolContractValidationError):
            ToolInvocationReservation.from_reserved_fact(
                reservation.reserved_fact() | {"record": changed.payload}
            )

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

    def test_fact_replay_distinguishes_booleans_from_integer_revisions(self):
        reservation = ToolInvocationReservation(reservation_payload())
        for key in ("schema_version", "revision", "call_ordinal"):
            with self.subTest(key=key), self.assertRaises(AgentToolContractValidationError):
                ToolInvocationReservation.from_reserved_fact(
                    reservation.reserved_fact() | {key: True}
                )
        fact = tool_invocation_dispatch_fact(reservation, dispatched_at=NOW)
        validate_tool_invocation_dispatch_fact(reservation, fact)
        with self.assertRaises(AgentToolContractValidationError):
            validate_tool_invocation_dispatch_fact(reservation, fact | {"expected_revision": True})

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

    def test_oauth_fence_presence_cannot_be_substituted_by_static_or_no_auth(self):
        oauth = ToolInvocationReservation(
            reservation_payload(remote=True, authentication="oauth_bearer")
        )
        self.assertEqual(
            tool_invocation_dispatch_fact(oauth, dispatched_at=NOW)["credential_use_fence_digest"],
            DIGEST,
        )
        for field in oauth.payload["oauth_fences"]:
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                ToolInvocationReservation(
                    oauth.payload | {"oauth_fences": oauth.payload["oauth_fences"] | {field: None}}
                )
        for authentication in ("none", "static_bearer"):
            with (
                self.subTest(authentication=authentication),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ToolInvocationReservation(
                    reservation_payload(remote=True, authentication=authentication)
                    | {"oauth_fences": oauth.payload["oauth_fences"]}
                )

    def test_remote_post_dispatch_failure_has_no_known_settlement(self):
        reservation = ToolInvocationReservation(reservation_payload(remote=True))
        for confirmed in (False, True):
            with (
                self.subTest(confirmed=confirmed),
                self.assertRaises(AgentToolContractValidationError),
            ):
                tool_invocation_settlement_fact(
                    reservation,
                    observation=observation(reservation, confirmed=confirmed),
                    dispatched=True,
                    response_admission_digest=None,
                    result_bytes=0,
                    settled_at=NOW,
                )
        fact = tool_invocation_settlement_fact(
            reservation,
            observation=observation(reservation, stage="dispatch"),
            dispatched=False,
            response_admission_digest=None,
            result_bytes=0,
            settled_at=NOW,
        )
        self.assertEqual(fact["revision"], 2)
        self.assertEqual(fact["effect_certainty"], "no_effect")

    def test_bearer_success_requires_admission_and_result_bytes_stay_bounded(self):
        reservation = ToolInvocationReservation(
            reservation_payload(remote=True, authentication="static_bearer")
        )
        success = observation(reservation, success=True, confirmed=True)
        for changes in (
            {"response_admission_digest": None},
            {"result_bytes": 65537},
            {"dispatched": False},
        ):
            with self.subTest(changes=changes), self.assertRaises(AgentToolContractValidationError):
                tool_invocation_settlement_fact(
                    reservation,
                    **(
                        {
                            "observation": success,
                            "dispatched": True,
                            "response_admission_digest": DIGEST,
                            "result_bytes": 10,
                            "settled_at": NOW,
                        }
                        | changes
                    ),
                )
        fact = tool_invocation_settlement_fact(
            reservation,
            observation=success,
            dispatched=True,
            response_admission_digest=DIGEST,
            result_bytes=10,
            settled_at=NOW,
        )
        self.assertEqual(
            validate_tool_invocation_settlement_fact(reservation, fact, dispatched=True), success
        )

    def test_read_only_and_failed_receipts_cannot_invent_confirmed_effect_or_material(self):
        reservation = ToolInvocationReservation(reservation_payload())
        for changes in (
            {"observation": observation(reservation, confirmed=True)},
            {"result_bytes": 1},
            {"response_admission_digest": DIGEST},
        ):
            with self.subTest(changes=changes), self.assertRaises(AgentToolContractValidationError):
                tool_invocation_settlement_fact(
                    reservation,
                    **(
                        {
                            "observation": observation(reservation),
                            "dispatched": True,
                            "response_admission_digest": None,
                            "result_bytes": 0,
                            "settled_at": NOW,
                        }
                        | changes
                    ),
                )
