from __future__ import annotations

import unittest

from branespace.kernel.domain.tools.agent.authority.approvals import (
    ToolOperationApproval,
    replay_tool_approval_transition,
    tool_approval_transition_fact,
)
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

from .test_binding_authority import (
    DIGEST,
    IDENTITY,
    OTHER_DIGEST,
    OTHER_IDENTITY,
    model_scope,
    tool_scope,
    typed_binding_payload,
)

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


def _local_approval_pair():
    prepared = ToolOperationApproval(approval_payload())
    approved = prepared.transition(
        "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
    )
    return prepared, approved


class RunToolApprovalContractTests(unittest.TestCase):
    def test_replay_rejects_forged_metadata_and_changed_predecessors(self):
        prepared, approved = _local_approval_pair()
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
