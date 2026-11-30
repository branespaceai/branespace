from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.kernel.domain.agents.sequential.contracts import sequential_session_metadata
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_function_tool_context_egress_scope,
    sequential_function_tool_context_egress_scope_v4,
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
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.disclosure import (
    FunctionToolMemoryDisclosureEvidence,
    sequential_function_tool_context_egress_scope_v5,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FunctionToolContextEgressAuthorityScope,
    ModelToolsAuthorityScope,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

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
    def test_empty_to_active_preserves_v5_but_changes_exact_execution_and_v4(self):
        empty, active = _pair(), _pair(active=True)
        self.assertNotEqual(empty[0].digest, active[0].digest)
        self.assertNotEqual(
            sequential_function_tool_context_egress_scope_v4(empty[0]).digest,
            sequential_function_tool_context_egress_scope_v4(active[0]).digest,
        )
        self.assertEqual(_scope(empty), _scope(active))
        self.assertEqual(
            _scope(empty).schema_id, "agent.run.conversation_context_egress_authority_scope.v5"
        )
        self.assertIsNone(empty[1].query_embedding_dependency)

    def test_metadata_revision_and_target_change_back_only_preserve_semantic_consent(self):
        original = _pair()
        changed_revision = _pair(revision="settings:event-2")
        changed_target = _pair(embedding_binding=OTHER)
        returned_target = _pair(revision="settings:event-3")
        self.assertNotEqual(original[0].digest, changed_revision[0].digest)
        self.assertEqual(_scope(original), _scope(changed_revision))
        self.assertNotEqual(_scope(original), _scope(changed_target))
        self.assertEqual(_scope(original), _scope(returned_target))

    def test_embedding_retention_artifact_and_memory_scope_changes_stay_distinct(self):
        original = _scope(_pair())
        for changes in (
            {"embedding_binding": OTHER},
            {"embedding_authority": OTHER},
            {"retention": OTHER},
            {"memory_artifact": OTHER},
            {"scope_id": "other"},
        ):
            with self.subTest(changes=changes):
                self.assertNotEqual(original, _scope(_pair(**changes)))

    def test_non_memory_semantic_facts_remain_exact(self):
        binding, evidence = _pair()
        original = _scope((binding, evidence))
        for path, replacement in (
            (("agent_settings_revision",), "changed"),
            (("agent_runtime_artifact_revision",), OTHER),
            (("model_runtime_artifact_revision",), OTHER),
            (("computer_binding", "policy_digest"), OTHER),
            (("computer_binding", "limits_digest"), OTHER),
            (("computer_binding", "principal_digest"), OTHER),
            (("computer_binding", "runtime_artifact_revision"), OTHER),
        ):
            with self.subTest(path=path):
                value = to_json_compatible(binding.payload)
                target = value if len(path) == 1 else value[path[0]]
                target[path[-1]] = "sha256:" + "f" * 64 if replacement == OTHER else replacement
                self.assertNotEqual(original, _scope((SequentialAgentRunBinding(value), evidence)))
        value = to_json_compatible(binding.payload)
        value["model_id"] = value["model_tools_authority_scope"]["model"]["model_id"] = (
            "changed-model"
        )
        value["model_authority_scope_digest"] = ModelToolsAuthorityScope(
            value["model_authority_scope_schema_id"], value["model_tools_authority_scope"]
        ).digest
        self.assertNotEqual(original, _scope((SequentialAgentRunBinding(value), evidence)))

    def test_historical_scope_payloads_remain_exact_and_never_become_v5(self):
        binding, evidence = _pair()
        for derive in (
            sequential_function_tool_context_egress_scope,
            sequential_function_tool_context_egress_scope_v4,
        ):
            before = derive(binding)
            value = to_json_compatible(before.payload)
            self.assertEqual(before, FunctionToolContextEgressAuthorityScope(value))
            _scope((binding, evidence))
            self.assertEqual(derive(binding), before)
            value["schema_version"] = 5
            with self.assertRaises(AgentToolContractValidationError):
                FunctionToolContextEgressAuthorityScope(value)

    def test_disabled_memory_needs_no_evidence_and_rejects_supplied_evidence(self):
        binding = SequentialAgentRunBinding(function_session_binding())
        scope = sequential_function_tool_context_egress_scope_v5(binding)
        self.assertEqual(scope.payload["schema_version"], 5)
        with self.assertRaises(AgentToolContractValidationError):
            sequential_function_tool_context_egress_scope_v5(binding, memory_evidence=_pair()[1])
        with self.assertRaises(AgentToolContractValidationError):
            sequential_function_tool_context_egress_scope_v5(_pair()[0])

    def test_non_embedding_memory_uses_conservative_exact_intent(self):
        original = _pair(embedding=False)
        self.assertEqual(_scope(original), _scope(_pair(embedding=False, active=True)))
        self.assertNotEqual(_scope(original), _scope(_pair(embedding=False, retention=OTHER)))
        self.assertNotEqual(_scope(original), _scope(_pair()))

    def test_evidence_round_trips_and_detaches_the_complete_closed_shape(self):
        original = _pair()
        payload = to_json_compatible(original[1].payload)
        evidence = FunctionToolMemoryDisclosureEvidence.from_payload(payload)
        self.assertEqual(_scope(original), _scope((original[0], evidence)))
        payload["observe_dependency"]["owner"]["plugin_id"] = "changed"
        self.assertEqual(_scope(original), _scope((original[0], evidence)))
        with self.assertRaises(AgentToolContractValidationError):
            FunctionToolMemoryDisclosureEvidence.from_payload(payload)
        with self.assertRaises(AgentToolContractValidationError):
            FunctionToolMemoryDisclosureEvidence.from_payload(
                dict(original[1].payload) | {"scope": {}}
            )

    def test_mixed_outer_or_child_evidence_and_forged_join_fail_closed(self):
        binding, evidence = _pair()
        with self.assertRaises(AgentToolContractValidationError):
            _scope((binding, _pair(active=True)[1]))
        with self.assertRaises(AgentToolContractValidationError):
            replace(evidence, document_embedding_dependency=None)
        with self.assertRaises(AgentToolContractValidationError):
            replace(
                evidence,
                document_embedding_dependency=dict(evidence.document_embedding_dependency)
                | {"binding_digest": OTHER},
            )
        for field, value in (
            ("memory_scope_id", "other"),
            ("memory_recipient_id", "changed"),
            ("memory_policy_id", "changed"),
            ("memory_limits_id", "changed"),
            ("memory_recall_provider_id", "changed"),
            ("memory_observe_authority_scope_digest", OTHER),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                _scope(
                    (SequentialAgentRunBinding(dict(binding.payload) | {field: value}), evidence)
                )

    def test_active_pair_cannot_bind_different_embedding_targets(self):
        _binding, evidence = _pair(active=True)
        query = dict(evidence.query_embedding_dependency) | {"binding_digest": OTHER}
        dependency = dict(evidence.recall_dependency) | {"query_embedding": _reference(query)}
        recall = MemoryRecallBinding(
            dict(evidence.recall_binding.payload)
            | {"dependency_digest": scoped_authority_scope_digest(dependency)}
        )
        with self.assertRaises(AgentToolContractValidationError):
            replace(
                evidence,
                recall_binding=recall,
                recall_dependency=dependency,
                query_embedding_dependency=query,
            )

    def test_mixed_empty_recall_and_active_observe_do_not_fabricate_prospective_target(self):
        _, empty = _pair()
        _, active = _pair(active=True)
        with self.assertRaises(AgentToolContractValidationError):
            replace(
                empty,
                observe_binding=active.observe_binding,
                observe_dependency=active.observe_dependency,
            )
        with self.assertRaises(AgentToolContractValidationError):
            replace(
                active,
                observe_binding=empty.observe_binding,
                observe_dependency=empty.observe_dependency,
            )

    def test_unknown_child_fields_and_boolean_versions_are_rejected(self):
        _, evidence = _pair()
        for change in ({"schema_version": True}, {"unknown": "ignored"}, {"purpose": "query"}):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                replace(
                    evidence,
                    document_embedding_dependency=dict(evidence.document_embedding_dependency)
                    | change,
                )

    def test_only_existing_transient_mount_fields_remain_excluded(self):
        binding, evidence = _pair()
        value = to_json_compatible(binding.payload)
        value["host_generation_id"] = value["computer_binding"]["host_generation_id"] = (
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        )
        value["computer_binding"]["resource_reference"] = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        changed = SequentialAgentRunBinding(value)
        self.assertNotEqual(binding.digest, changed.digest)
        self.assertEqual(_scope((binding, evidence)), _scope((changed, evidence)))

    def test_nominal_binding_is_revalidated_before_disclosure_projection(self):
        binding, evidence = _pair()
        object.__setattr__(binding, "payload", dict(binding.payload) | {"unknown": "field"})
        with self.assertRaises(ValueError):
            _scope((binding, evidence))

    def test_disclosure_derives_one_validated_binding_and_preserves_existing_grant_digests(self):
        binding, evidence = _pair(active=True)
        validate = sequential_session_metadata._validated_run_binding_object
        for derive, digest, binding_field, prerelease_binding, prerelease_digest in (
            (
                lambda: sequential_function_tool_context_egress_scope(binding),
                "sha256:e2cfa9a313170971de94b46b9c8df3b5947350f1553dac36e8dad7120d6c3688",
                "agent_run_binding_v2_digest",
                "sha256:b04282d6dc83d7e49884404fcf3f589d6e0f682d47f98062463fcaba61067c85",
                "sha256:891bfe3e2928f1f805d787d3df81a29250c7c02f26fe4df079c7923a65ec80ad",
            ),
            (
                lambda: sequential_function_tool_context_egress_scope_v4(binding),
                "sha256:ef432d2c2ba9dc183495eec4e30310075788a443d40d9c572498685d99cc1b97",
                "agent_run_disclosure_binding_v1_digest",
                "sha256:a298ce90eed949394c6f4ef59d172315d47387f14815b3d5ab9e6d24885ed884",
                "sha256:0c6b2b0c955f2526f1ac36e5fe356d2ea7e90e124fe19ee4f5432f3d81a072eb",
            ),
            (
                lambda: _scope((binding, evidence)),
                "sha256:034ecfa14ba503a9d75a83251f2537d7175d83e102793d430ad0182e16995c78",
                "agent_run_disclosure_binding_v2_digest",
                "sha256:f49b31cb5d7513671016e80b3ed38af46a759d361e4ed30f6b85ec58c484ef7b",
                "sha256:b321fa960955e40ca37f7fc78575001cd1337f9ff0d6fd8fe443f788b2df2a04",
            ),
        ):
            with (
                self.subTest(digest=digest),
                patch.object(
                    sequential_session_metadata,
                    "_validated_run_binding_object",
                    wraps=validate,
                ) as checked,
            ):
                scope = derive()
                checked.assert_called_once_with(binding.payload)
                self.assertEqual(scope.digest, digest)
                prerelease = FunctionToolContextEgressAuthorityScope(
                    dict(scope.payload) | {binding_field: prerelease_binding}
                )
                self.assertEqual(prerelease.digest, prerelease_digest)
                self.assertNotEqual(prerelease.digest, scope.digest)

    def test_generated_scopes_require_the_current_history_contract(self):
        pair = _pair()
        for scope in (
            sequential_function_tool_context_egress_scope(pair[0]),
            sequential_function_tool_context_egress_scope_v4(pair[0]),
            _scope(pair),
        ):
            self.assertEqual(FunctionToolContextEgressAuthorityScope(scope.payload), scope)
            for change in (
                {
                    "history_disclosure": {
                        "class": "completed_conversation_text_and_selected_artifacts"
                    }
                },
                {
                    "selection_contract": dict(scope.payload["selection_contract"])
                    | {"schema_id": "conversation.turn.context_selection.v1"}
                },
                {
                    "selection_contract": dict(scope.payload["selection_contract"])
                    | {"digest": OTHER}
                },
            ):
                with (
                    self.subTest(schema=scope.schema_id, change=change),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    FunctionToolContextEgressAuthorityScope(dict(scope.payload) | change)
