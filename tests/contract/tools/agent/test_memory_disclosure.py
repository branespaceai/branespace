from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.memory.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryObserveBinding,
    MemoryRecallAuthorityScope,
    MemoryRecallBinding,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
)
from branespace.kernel.domain.tools.agent.authority.disclosure import (
    FunctionToolMemoryDisclosureEvidence,
    sequential_function_tool_context_egress_scope_v5,
)

from .test_worker_session_v2 import function_session_binding

DIGEST = "sha256:" + "1" * 64
OTHER = "sha256:" + "2" * 64


def _reference(value):
    return (
        None
        if value is None
        else {
            "schema_id": value["schema_id"],
            "digest": scoped_authority_scope_digest(value),
        }
    )


def _pair(
    *,
    active=False,
    embedding=True,
    revision="settings:event-1",
    embedding_binding=DIGEST,
    embedding_authority=DIGEST,
    retention=DIGEST,
    memory_artifact=DIGEST,
    scope_id="default",
):
    outer = function_session_binding()
    owner = {
        "plugin_id": "ai.fixture.memory",
        "activated_manifest_digest": DIGEST,
        "runtime_artifact_revision": memory_artifact,
    }
    profiles = {
        "memory_scope_id": scope_id,
        "memory_recipient_id": "agent.memory_recipient.sequential_agent.v1",
        "memory_downstream_flow_id": "agent.memory_downstream_flow.sequential_bound_model.v1",
        "memory_policy_id": "agent.memory_policy.persistence_admitted.v1",
        "memory_limits_id": "agent.memory_limits.bounded.v1",
    }
    profile_digests = {}
    for name, field in (
        ("scope", "memory_scope_id"),
        ("recipient", "recipient_id"),
        ("downstream_flow", "downstream_flow_id"),
        ("policy", "policy_id"),
        ("limits", "limits_id"),
    ):
        profile_digests["memory_scope_digest" if name == "scope" else f"{name}_digest"] = (
            scoped_authority_scope_digest(
                {
                    "schema_id": f"memory.operation.{name}_profile.v1",
                    "schema_version": 1,
                    field: profiles["memory_scope_id" if name == "scope" else f"memory_{field}"],
                }
            )
        )
    children = {}
    for purpose in ("query", "document"):
        children[purpose] = (
            {
                "schema_id": f"memory.operation.{purpose}_embedding_dependency.v1",
                "schema_version": 1,
                "role": f"{purpose}_embedding",
                "purpose": MODEL_EMBED_QUERY_PURPOSE
                if purpose == "query"
                else MODEL_EMBED_DOCUMENT_PURPOSE,
                "binding_schema_id": "model.embed.binding.v1",
                "binding_digest": embedding_binding,
                "authority_scope_schema_id": "model.embed.authority_scope.v1",
                "authority_scope_digest": embedding_authority,
            }
            if embedding and (purpose == "document" or active)
            else None
        )
    dependencies = {}
    bindings = {}
    for role, binding_type in (("recall", MemoryRecallBinding), ("observe", MemoryObserveBinding)):
        version = 2 if role == "observe" and not active and embedding else 1
        dependency = {
            "schema_id": f"memory.operation.dependency_profile.v{version}",
            "schema_version": version,
            "dependency_id": f"agent.memory_dependency.{role}.v1",
            "memory_capability_name": f"memory.{role}",
            "owner": owner,
            "retention_inference": {
                "schema_id": "memory.operation.retention_inference_dependency.structured.v1",
                "digest": retention,
            }
            if role == "observe"
            else None,
            "query_embedding": _reference(children["query"]) if role == "recall" else None,
            "document_embedding": _reference(children["document"]) if role == "observe" else None,
        }
        if version == 2:
            dependency["desired_embedding_settings_revision"] = revision
        dependencies[role] = dependency
        bindings[role] = binding_type.from_parts(
            caller_plugin_id=outer["agent_provider_plugin_id"],
            caller_activated_manifest_digest=outer["agent_manifest_digest"],
            provider_id=f"ai.fixture.memory.{role}",
            provider_plugin_id=owner["plugin_id"],
            provider_activated_manifest_digest=owner["activated_manifest_digest"],
            provider_runtime_artifact_revision=owner["runtime_artifact_revision"],
            participant_ordinal=0,
            participant_required=True,
            dependency_digest=scoped_authority_scope_digest(dependency),
            **profile_digests,
        )
    evidence = FunctionToolMemoryDisclosureEvidence(
        recall_binding=bindings["recall"],
        observe_binding=bindings["observe"],
        recall_dependency=dependencies["recall"],
        observe_dependency=dependencies["observe"],
        query_embedding_dependency=children["query"],
        document_embedding_dependency=children["document"],
    )
    outer.update(memory_mode="bound", memory_plugin_id=owner["plugin_id"], **profiles)
    outer["memory_scope_digest"] = profile_digests["memory_scope_digest"]
    for role, authority in (
        ("recall", MemoryRecallAuthorityScope),
        ("observe", MemoryObserveAuthorityScope),
    ):
        outer[f"memory_{role}_provider_id"] = bindings[role].provider_id
        outer[f"memory_{role}_binding_digest"] = bindings[role].digest
        outer[f"memory_{role}_authority_scope_digest"] = authority.from_binding(
            bindings[role]
        ).digest
        outer[f"memory_{role}_dependency_id"] = dependencies[role]["dependency_id"]
    return SequentialAgentRunBinding(outer), evidence


def _scope(pair):
    binding, evidence = pair
    return sequential_function_tool_context_egress_scope_v5(binding, memory_evidence=evidence)


class MemoryDisclosureTests(unittest.TestCase):
    def test_nominal_binding_is_revalidated_before_disclosure_projection(self):
        binding, evidence = _pair()
        object.__setattr__(binding, "payload", dict(binding.payload) | {"unknown": "field"})
        with self.assertRaises(ValueError):
            _scope((binding, evidence))
