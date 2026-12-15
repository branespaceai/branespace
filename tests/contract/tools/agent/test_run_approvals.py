from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
    ToolDelegationAllowance,
    ToolOperationApproval,
    replay_tool_approval_transition,
    tool_approval_transition_fact,
)
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.policy import (
    AgentToolContractPolicy,
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

from .test_binding_authority import (
    DIGEST,
    IDENTITY,
    OTHER_DIGEST,
    OTHER_IDENTITY,
    model_scope,
    remote_binding_payload,
    tool_scope,
    typed_binding_payload,
)
from .test_policy_and_projections import contract_policy, provider_policy

ISSUED = "2026-09-06T10:00:00Z"
NOW = "2026-09-06T10:00:01Z"
DEADLINE = "2026-09-06T10:02:00Z"


def agent_release():
    return {
        "agent_provider_id": "ai.branespace.fixture.agent.default",
        "agent_provider_plugin_id": "ai.branespace.fixture.agent",
        "agent_plugin_version": "1.0.0",
        "agent_activated_manifest_digest": DIGEST,
        "agent_runtime_artifact_revision": DIGEST,
        "agent_worker_facet_digest": DIGEST,
    }


def leaf_requirement(bindings):
    return ToolLeafConsumerRequirement.from_bound_run(
        bindings=bindings,
        binding_id=IDENTITY,
        execution_profile=FUNCTION_TOOLS_PROFILE,
        job_id=IDENTITY,
        run_id=OTHER_IDENTITY,
        worker_generation=IDENTITY,
        agent_release=agent_release(),
    )


def approval_payload(bindings=None, origin="local.http"):
    bindings = bindings or SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
    binding = bindings.bindings[0]
    model = model_scope(bindings)
    return {
        "schema_id": "agent.run.tool_operation_approval.v1",
        "schema_version": 1,
        "approval_id": IDENTITY,
        "challenge_id": IDENTITY,
        "state": "prepared",
        "revision": 1,
        "job_id": IDENTITY,
        "run_id": OTHER_IDENTITY,
        "worker_generation": IDENTITY,
        "source_model_move_id": IDENTITY,
        "proposal_id": OTHER_IDENTITY,
        "call_ordinal": 1,
        "execution_profile": FUNCTION_TOOLS_PROFILE,
        "saved_profile_tool_binding_set_digest": bindings.digest,
        "saved_profile_tool_binding_digest": binding.digest,
        "agent_use_scope_digest": tool_scope(bindings).digest,
        "leaf_scope_schema_id": "document.read.authority_scope.v1",
        "leaf_scope_digest": DIGEST,
        "leaf_consumer_requirement_digest": leaf_requirement(bindings).digest,
        "provider": {
            key: binding.payload[key]
            for key in (
                "provider_id",
                "provider_plugin_id",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "capability_name",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
            )
        },
        "destination_model": {
            "provider_id": model.payload["provider"]["provider_id"],
            "provider_plugin_id": model.payload["provider"]["provider_plugin_id"],
            "model_id": model.payload["model"]["model_id"],
            "authority_scope_schema_id": model.schema_id,
            "authority_scope_digest": model.digest,
        },
        "source_class": binding.payload["source_class"],
        "authentication_class": binding.payload["authentication_class"],
        **{key: binding.payload[key] for key in CONNECTION_COMMITMENT_FIELDS},
        "endpoint_digest": binding.payload["endpoint_digest"],
        "canonical_request_digest": binding.request_commitment(
            {"document_id": "private-request-marker"}
        ),
        "trusted_rendering_digest": DIGEST,
        "effect_class": binding.payload["effective_policy"]["effect_floor"],
        "data_egress_class": binding.payload["effective_policy"]["data_egress_floor"],
        "result_disclosure_class": "untrusted_tool_results",
        "presenter_origin": origin,
        "presenter_session_id": IDENTITY,
        "presenter_decision_proof_digest": None,
        "issued_at": ISSUED,
        "deadline": DEADLINE,
        "nonce": IDENTITY,
    }


class RunToolApprovalContractTests(unittest.TestCase):
    def test_replay_snapshots_the_incoming_event_only_once(self):
        prepared = ToolOperationApproval(approval_payload())
        approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=NOW,
            presenter_decision_proof_digest=DIGEST,
        )
        consumed = approved.transition("consumed", expected_revision=2, now=NOW)
        for previous, incoming, instant, expected_snapshots in (
            (None, prepared, ISSUED, 2),
            (prepared, approved, NOW, 3),
            (approved, consumed, NOW, 3),
        ):
            fact = tool_approval_transition_fact(previous, incoming, transitioned_at=instant)
            calls = []

            def observe(frame, event, arg, calls=calls):
                if event == "call" and frame.f_code is bounded_json_value.__code__:
                    calls.append(frame.f_locals["maximum_bytes"])

            old_profile = sys.getprofile()
            try:
                sys.setprofile(observe)
                replayed = replay_tool_approval_transition(previous, fact)
            finally:
                sys.setprofile(old_profile)
            self.assertEqual(replayed, incoming)
            self.assertEqual(calls.count(32_768), 1)
            self.assertEqual(len(calls), expected_snapshots)

    def test_replay_rejects_forged_metadata_and_changed_predecessors(self):
        prepared = ToolOperationApproval(approval_payload())
        approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=NOW,
            presenter_decision_proof_digest=DIGEST,
        )
        fact = tool_approval_transition_fact(prepared, approved, transitioned_at=NOW)
        for mutation in (
            {"schema_version": True},
            {"revision": True},
            {"expected_revision": True},
            {"schema_version": 2},
            {"revision": 3},
            {"expected_revision": 0},
            {"approval_id": OTHER_IDENTITY},
            {"from_state": "approved"},
            {"to_state": "consumed"},
            {"record_digest": OTHER_DIGEST},
            {"run_id": IDENTITY},
            {"source_model_move_id": OTHER_IDENTITY},
            {"transitioned_at": DEADLINE},
            {"unexpected": None},
            {"record": dict(approved.payload) | {"revision": True}},
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                replay_tool_approval_transition(prepared, dict(fact) | mutation)
        for mutation in (
            {"schema_version": True},
            {"canonical_request_digest": OTHER_DIGEST},
            {"presenter_session_id": OTHER_IDENTITY},
        ):
            predecessor = object.__new__(ToolOperationApproval)
            object.__setattr__(predecessor, "payload", dict(prepared.payload) | mutation)
            with (
                self.subTest(predecessor=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                replay_tool_approval_transition(predecessor, fact)
        with self.assertRaises(AgentToolContractValidationError):
            replay_tool_approval_transition(approved, fact)

    def test_replay_keeps_substituted_approval_and_transition_validators(self):
        prepared = ToolOperationApproval(approval_payload())
        approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=NOW,
            presenter_decision_proof_digest=DIGEST,
        )
        fact = tool_approval_transition_fact(prepared, approved, transitioned_at=NOW)
        for method in ("__post_init__", "transition", "require_successor"):
            with (
                self.subTest(method=method),
                patch.object(
                    ToolOperationApproval,
                    method,
                    side_effect=AgentToolContractValidationError("substituted"),
                ),
                self.assertRaisesRegex(AgentToolContractValidationError, "substituted"),
            ):
                replay_tool_approval_transition(prepared, fact)

    def test_remote_format_is_distinct_and_cannot_inherit_local_or_remembered_authority(self):
        route = RemoteRouteBinding(
            IDENTITY,
            2,
            OTHER_IDENTITY,
            "channel.example",
            DIGEST,
            "private-account",
            "private-chat",
            "private-participant",
            IDENTITY,
            "profile.example",
            DIGEST,
        )
        payload = approval_payload(origin="remote.channel") | {
            "schema_id": TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
            "remote_channel": route.approval_context(OTHER_IDENTITY),
        }
        prepared = ToolOperationApproval(payload)
        self.assertTrue(prepared.remote)
        self.assertFalse(prepared.derived)
        self.assertEqual(prepared.actor_id, route.actor_id)
        self.assertNotIn("private-participant", canonical_json_bytes(prepared.payload).decode())
        with self.assertRaises(AgentToolContractValidationError):
            prepared.transition("approved", expected_revision=1, now=NOW)
        approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=NOW,
            presenter_decision_proof_digest=DIGEST,
        )
        prepared.require_successor(approved, now=NOW)
        for mutation in (
            {"presenter_origin": "local.cli"},
            {"schema_id": "agent.run.tool_operation_approval.v1"},
            {"remembered_approval_id": IDENTITY},
            {"remote_channel": {**payload["remote_channel"], "route_revision": True}},
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ToolOperationApproval(payload | mutation)
        other = ToolOperationApproval(
            {
                **approved.payload,
                "remote_channel": {
                    **payload["remote_channel"],
                    "turn_id": IDENTITY,
                },
            }
        )
        with self.assertRaises(AgentToolContractValidationError):
            prepared.require_successor(other, now=NOW)
        with self.assertRaises(AgentToolContractValidationError):
            ToolOperationApproval(approval_payload(origin="remote.channel"))

    def test_optional_profile_leaf_and_operation_keep_their_exact_model_scope(self):
        for profile in (
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
            with self.subTest(profile=profile):
                bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
                scope = model_scope(bindings, profile)
                leaf = ToolLeafConsumerRequirement.from_bound_run(
                    bindings=bindings,
                    binding_id=IDENTITY,
                    execution_profile=profile,
                    job_id=IDENTITY,
                    run_id=OTHER_IDENTITY,
                    worker_generation=IDENTITY,
                    agent_release=agent_release(),
                )
                self.assertEqual(leaf.payload["execution_profile"], profile)
                value = approval_payload(bindings)
                value["execution_profile"] = profile
                value["leaf_consumer_requirement_digest"] = leaf.digest
                value["destination_model"].update(
                    authority_scope_schema_id=scope.schema_id, authority_scope_digest=scope.digest
                )
                self.assertEqual(ToolOperationApproval(value).payload["execution_profile"], profile)
                value["destination_model"]["authority_scope_schema_id"] = (
                    "model.infer.contextual_tools.authority_scope.v1"
                )
                with self.assertRaises(AgentToolContractValidationError):
                    ToolOperationApproval(value)

    def test_leaf_requirement_precedes_proposal_and_never_contains_dispatch_authority(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        root = bindings.digest
        requirement = leaf_requirement(bindings)
        requirement.require_same_run(
            job_id=IDENTITY,
            run_id=OTHER_IDENTITY,
            worker_generation=IDENTITY,
            caller_plugin_id=agent_release()["agent_provider_plugin_id"],
            bindings=bindings,
            execution_profile=FUNCTION_TOOLS_PROFILE,
            agent_release=agent_release(),
        )
        self.assertEqual(root, bindings.digest)
        for field in (
            "grant",
            "provider_id",
            "handler",
            "arguments",
            "approval_id",
            "move_id",
            "invocation_seal",
            "canonical_request_digest",
            "alternate_contract_id",
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                ToolLeafConsumerRequirement(dict(requirement.payload) | {field: DIGEST})
        changed = dict(requirement.payload) | {"contract_digest": OTHER_DIGEST}
        with self.assertRaises(AgentToolContractValidationError):
            ToolLeafConsumerRequirement(changed).require_same_run(
                job_id=IDENTITY,
                run_id=OTHER_IDENTITY,
                worker_generation=IDENTITY,
                caller_plugin_id=agent_release()["agent_provider_plugin_id"],
                bindings=bindings,
                execution_profile=FUNCTION_TOOLS_PROFILE,
                agent_release=agent_release(),
            )

    def test_leaf_requirement_is_run_worker_caller_release_and_profile_affine(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        requirement = leaf_requirement(bindings)
        current = dict(
            job_id=IDENTITY,
            run_id=OTHER_IDENTITY,
            worker_generation=IDENTITY,
            caller_plugin_id=agent_release()["agent_provider_plugin_id"],
            bindings=bindings,
            execution_profile=FUNCTION_TOOLS_PROFILE,
            agent_release=agent_release(),
        )
        for mutation in (
            {"job_id": OTHER_IDENTITY},
            {"run_id": IDENTITY},
            {"worker_generation": OTHER_IDENTITY},
            {"caller_plugin_id": "ai.branespace.fixture.substitute"},
            {"execution_profile": "agent.run.sequential.trusted_host.v1"},
            {"agent_release": agent_release() | {"agent_runtime_artifact_revision": OTHER_DIGEST}},
            {"agent_release": agent_release() | {"agent_worker_facet_digest": OTHER_DIGEST}},
            {"bindings": SavedToolBindingSet(())},
        ):
            with (
                self.subTest(mutation=tuple(mutation)),
                self.assertRaises(AgentToolContractValidationError),
            ):
                requirement.require_same_run(**(current | mutation))

    def test_approval_has_exact_revisioned_transitions_and_cannot_be_reused(self):
        prepared = ToolOperationApproval(approval_payload())
        approved = prepared.transition(
            "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
        )
        consumed = approved.transition("consumed", expected_revision=2, now=NOW)
        self.assertEqual((approved.payload["revision"], consumed.payload["revision"]), (2, 3))
        self.assertNotEqual(prepared.digest, approved.digest)
        prepared.require_successor(approved, now=NOW)
        approved.require_successor(consumed, now=NOW)
        terminal = (
            consumed,
            prepared.transition(
                "denied", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
            ),
            prepared.transition("expired", expected_revision=1, now=DEADLINE),
            approved.transition("invalidated", expected_revision=2, now=NOW),
        )
        for record in terminal:
            for target in ("approved", "consumed", "denied", "expired", "invalidated"):
                with (
                    self.subTest(state=record.payload["state"], target=target),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    record.transition(
                        target, expected_revision=record.payload["revision"], now=DEADLINE
                    )
        for target, revision in (("consumed", 1), ("approved", 2), ("approved", True)):
            with (
                self.subTest(target=target, revision=revision),
                self.assertRaises(AgentToolContractValidationError),
            ):
                prepared.transition(
                    target,
                    expected_revision=revision,
                    now=NOW,
                    presenter_decision_proof_digest=DIGEST,
                )

    def test_presenter_branch_and_deadline_fail_closed(self):
        web = ToolOperationApproval(approval_payload())
        with self.assertRaises(AgentToolContractValidationError):
            web.transition("approved", expected_revision=1, now=NOW)
        with self.assertRaises(AgentToolContractValidationError):
            web.transition(
                "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=True
            )
        cli = ToolOperationApproval(approval_payload(origin="local.cli"))
        self.assertEqual(
            cli.transition("approved", expected_revision=1, now=NOW).payload["state"], "approved"
        )
        with self.assertRaises(AgentToolContractValidationError):
            cli.transition(
                "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
            )
        for target, now in (
            ("expired", NOW),
            ("approved", DEADLINE),
            ("denied", DEADLINE),
            ("approved", "2026-09-06T09:59:59Z"),
        ):
            with (
                self.subTest(target=target, now=now),
                self.assertRaises(AgentToolContractValidationError),
            ):
                web.transition(
                    target,
                    expected_revision=1,
                    now=now,
                    presenter_decision_proof_digest=DIGEST
                    if target in ("approved", "denied")
                    else None,
                )
        for deadline in (ISSUED, "2026-09-06T22:00:01Z", "2026-09-06T10:01:00+00:00"):
            with (
                self.subTest(deadline=deadline),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ToolOperationApproval(approval_payload() | {"deadline": deadline})

    def test_web_wait_has_no_execution_authority_and_approval_only_shortens_the_deadline(self):
        end = "2026-09-06T22:00:00Z"
        pending = ToolOperationApproval(approval_payload() | {"deadline": end})
        with self.assertRaises(AgentToolContractValidationError):
            ToolOperationApproval(
                approval_payload(origin="local.cli") | {"deadline": "2026-09-06T10:02:01Z"}
            )
        for now, expected in (
            ("2026-09-06T10:12:00Z", "2026-09-06T10:14:00Z"),
            ("2026-09-06T21:59:59Z", end),
        ):
            approved = pending.transition(
                "approved", expected_revision=1, now=now, presenter_decision_proof_digest=DIGEST
            )
            self.assertEqual(approved.payload["issued_at"], now)
            self.assertEqual(approved.payload["deadline"], expected)
            fact = tool_approval_transition_fact(pending, approved, transitioned_at=now)
            self.assertEqual(replay_tool_approval_transition(pending, fact), approved)
            with self.assertRaises(AgentToolContractValidationError):
                approved.transition("consumed", expected_revision=2, now=expected)
            with self.assertRaises(AgentToolContractValidationError):
                ToolOperationApproval(approved.payload | {"issued_at": ISSUED})
        self.assertEqual(
            pending.transition("expired", expected_revision=1, now=end).payload["state"], "expired"
        )

    def test_transition_cannot_rebind_commitments_or_change_presenter(self):
        prepared = ToolOperationApproval(approval_payload())
        approved = prepared.transition(
            "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
        )
        for field, substitute in (
            ("canonical_request_digest", OTHER_DIGEST),
            ("trusted_rendering_digest", OTHER_DIGEST),
            ("leaf_scope_digest", OTHER_DIGEST),
            ("presenter_session_id", OTHER_IDENTITY),
            ("worker_generation", OTHER_IDENTITY),
            ("approval_id", OTHER_IDENTITY),
        ):
            replacement = ToolOperationApproval(dict(approved.payload) | {field: substitute})
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                prepared.require_successor(replacement, now=NOW)
        encoded = canonical_json_bytes(approved.payload)
        self.assertNotIn(b"private-request-marker", encoded)
        self.assertNotIn(b"document_id", encoded)
        for field in (
            "arguments",
            "result",
            "provider_body",
            "credential",
            "secret",
            "connection_settings",
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                ToolOperationApproval(dict(prepared.payload) | {field: "not admitted"})

    def test_operation_approval_cannot_mint_or_substitute_leaf_and_model_authority(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        binding = bindings.bindings[0]
        approval = ToolOperationApproval(approval_payload(bindings))
        evidence = dict(
            bindings=bindings,
            requirement=leaf_requirement(bindings),
            agent_use=tool_scope(bindings),
            model=model_scope(bindings),
            leaf_scope_schema_id="document.read.authority_scope.v1",
            leaf_scope_digest=DIGEST,
            canonical_request_digest=binding.request_commitment(
                {"document_id": "private-request-marker"}
            ),
        )
        approval.require_context(**evidence)
        for mutation in (
            {"leaf_scope_schema_id": "document.write.authority_scope.v1"},
            {"leaf_scope_digest": OTHER_DIGEST},
            {"canonical_request_digest": binding.request_commitment({"document_id": "another"})},
            {"bindings": SavedToolBindingSet(())},
        ):
            with (
                self.subTest(mutation=tuple(mutation)),
                self.assertRaises(AgentToolContractValidationError),
            ):
                approval.require_context(**(evidence | mutation))
        altered = ToolOperationApproval(
            dict(approval.payload)
            | {
                "destination_model": dict(approval.payload["destination_model"])
                | {"provider_plugin_id": "ai.branespace.fixture.foreign_model"},
            }
        )
        with self.assertRaises(AgentToolContractValidationError):
            altered.require_context(**evidence)

    def test_approval_replay_rejects_impossible_proof_history(self):
        prepared = approval_payload()
        for mutation in (
            {"state": "consumed", "revision": 2, "presenter_decision_proof_digest": DIGEST},
            {"state": "prepared", "revision": 1, "presenter_decision_proof_digest": DIGEST},
            {"state": "invalidated", "revision": 3},
            {"state": "expired", "revision": 2, "presenter_decision_proof_digest": DIGEST},
            {"state": "approved", "revision": True, "presenter_decision_proof_digest": DIGEST},
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ToolOperationApproval(prepared | mutation)

    def test_delegation_matches_only_exact_requests_under_read_only_binding_and_budget(self):
        base = contract_policy()
        contract = AgentToolContractPolicy(
            dict(base.payload) | {"operation_approval_class": "run_delegated"}
        )
        policy = AgentToolProviderPolicy(provider_policy(contract))
        selected = typed_binding_payload() | {
            "agent_tool_contract_policy_digest": contract.digest,
            "agent_tool_policy_digest": policy.digest,
            "effective_policy": dict(
                combine_agent_tool_policy(policy, active_provider_risk="low", contract=contract)
            ),
        }
        binding = SavedToolBinding(selected)
        bindings = SavedToolBindingSet((binding,))
        commitments = [
            binding.request_commitment({"document_id": "one"}),
            binding.request_commitment({"document_id": "two"}),
        ]
        payload = {
            "schema_id": "agent.run.tool_delegation_allowance.v1",
            "schema_version": 1,
            "execution_profile": FUNCTION_TOOLS_PROFILE,
            "saved_profile_tool_binding_set_digest": bindings.digest,
            "saved_profile_tool_binding_digest": binding.digest,
            "destination_digest": binding.digest,
            "effect_class": "read_only",
            "data_egress_class": selected["effective_policy"]["data_egress_floor"],
            "request_commitments": commitments,
            "rendered_request_digests": [DIGEST, OTHER_DIGEST],
            "maximum_call_count": 2,
            "presenter_origin": "local.http",
            "presenter_session_id": IDENTITY,
            "presenter_decision_proof_digest": DIGEST,
            "issued_at": ISSUED,
            "deadline": DEADLINE,
            "nonce": IDENTITY,
        }
        allowance = ToolDelegationAllowance(payload)
        allowance.require_binding(bindings, binding_id=IDENTITY)
        self.assertEqual(
            allowance.request_ordinal(commitments[1], now=NOW, consumed_call_count=1), 2
        )
        for commitment, now, used in (
            (binding.request_commitment({"document_id": "three"}), NOW, 0),
            (commitments[0], DEADLINE, 0),
            (commitments[0], NOW, 2),
            (commitments[0], NOW, True),
        ):
            with (
                self.subTest(now=now, used=used),
                self.assertRaises(AgentToolContractValidationError),
            ):
                allowance.request_ordinal(commitment, now=now, consumed_call_count=used)
        for mutation in (
            {"request_commitments": ["*"]},
            {"request_commitments": commitments * 2},
            {"rendered_request_digests": [DIGEST]},
            {"maximum_call_count": 33},
            {"effect_class": "idempotent_write"},
            {"predicate": "safe"},
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ToolDelegationAllowance(payload | mutation)
        for unselected in (
            SavedToolBinding(typed_binding_payload()),
            SavedToolBinding(remote_binding_payload()),
        ):
            with self.assertRaises(AgentToolContractValidationError):
                allowance.require_binding(SavedToolBindingSet((unselected,)), binding_id=IDENTITY)
