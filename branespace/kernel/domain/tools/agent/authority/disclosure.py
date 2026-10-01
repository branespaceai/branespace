"""Stable disclosure intent joined to exact, independently prepared Memory facts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_function_tool_context_egress_scope_v4,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.plugin_settings import validate_plugin_settings_revision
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
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FunctionToolContextEgressAuthorityScope,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_digest,
    require_identifier,
)

_EVIDENCE_FIELDS = frozenset(
    {
        "recall_binding",
        "observe_binding",
        "recall_dependency",
        "observe_dependency",
        "query_embedding_dependency",
        "document_embedding_dependency",
    }
)
_DEPENDENCY_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "dependency_id",
        "memory_capability_name",
        "owner",
        "retention_inference",
        "query_embedding",
        "document_embedding",
    }
)
_EMBEDDING_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "role",
        "purpose",
        "binding_schema_id",
        "binding_digest",
        "authority_scope_schema_id",
        "authority_scope_digest",
    }
)
_MEMORY_OPERATION_DIGESTS = (
    "memory_recall_binding_digest",
    "memory_recall_authority_scope_digest",
    "memory_observe_binding_digest",
    "memory_observe_authority_scope_digest",
)


def _invalid():
    raise AgentToolContractValidationError("function_tool_memory_disclosure_evidence_invalid")


def _object(value, fields):
    value = bounded_json_value(value)
    if not isinstance(value, Mapping) or set(value) != fields:
        _invalid()
    return value


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolMemoryDisclosureEvidence:
    """Detached exact facts, not an admitted scope, grant, or live preparation."""

    recall_binding: MemoryRecallBinding
    observe_binding: MemoryObserveBinding
    recall_dependency: Mapping[str, Any]
    observe_dependency: Mapping[str, Any]
    query_embedding_dependency: Mapping[str, Any] | None
    document_embedding_dependency: Mapping[str, Any] | None
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if (
            type(self.recall_binding) is not MemoryRecallBinding
            or type(self.observe_binding) is not MemoryObserveBinding
        ):
            _invalid()
        recall = MemoryRecallBinding(self.recall_binding.payload)
        observe = MemoryObserveBinding(self.observe_binding.payload)
        recall_dependency = _dependency(self.recall_dependency, recall, "recall")
        observe_dependency = _dependency(self.observe_dependency, observe, "observe")
        document = (
            None
            if self.document_embedding_dependency is None
            else _embedding(self.document_embedding_dependency, "document")
        )
        query = (
            None
            if self.query_embedding_dependency is None
            else _embedding(self.query_embedding_dependency, "query")
        )
        if observe_dependency["document_embedding"] != (
            None if document is None else _reference(document)
        ) or recall_dependency["query_embedding"] != (None if query is None else _reference(query)):
            _invalid()
        if (
            query is not None
            and document is not None
            and (
                observe_dependency["schema_version"] != 1
                or any(
                    query[key] != document[key]
                    for key in (
                        "binding_schema_id",
                        "binding_digest",
                        "authority_scope_schema_id",
                        "authority_scope_digest",
                    )
                )
            )
        ):
            _invalid()
        if query is None and document is not None and observe_dependency["schema_version"] != 2:
            _invalid()
        values = {
            "recall_binding": recall.payload,
            "observe_binding": observe.payload,
            "recall_dependency": recall_dependency,
            "observe_dependency": observe_dependency,
            "query_embedding_dependency": query,
            "document_embedding_dependency": document,
        }
        for name, value in values.items():
            if name not in {"recall_binding", "observe_binding"}:
                object.__setattr__(self, name, freeze_json_like(value))
        object.__setattr__(self, "recall_binding", recall)
        object.__setattr__(self, "observe_binding", observe)
        object.__setattr__(self, "_payload", freeze_json_like(values))

    @classmethod
    def from_payload(cls, payload):
        if cls is not FunctionToolMemoryDisclosureEvidence:
            _invalid()
        value = _object(payload, _EVIDENCE_FIELDS)
        return cls(
            recall_binding=MemoryRecallBinding(value["recall_binding"]),
            observe_binding=MemoryObserveBinding(value["observe_binding"]),
            **{key: value[key] for key in _EVIDENCE_FIELDS - {"recall_binding", "observe_binding"}},
        )

    @property
    def payload(self):
        return self._payload


def sequential_function_tool_context_egress_scope_v5(
    binding: SequentialAgentRunBinding,
    *,
    memory_evidence: FunctionToolMemoryDisclosureEvidence | None = None,
) -> FunctionToolContextEgressAuthorityScope:
    """Derive semantic consent without changing exact v2 Run or v3/v4 grant bytes."""
    if type(binding) is not SequentialAgentRunBinding:
        _invalid()
    binding = SequentialAgentRunBinding(binding.payload)
    # Validate exact Run facts; never reinterpret a supplied v4 scope as v5.
    scope = to_json_compatible(sequential_function_tool_context_egress_scope_v4(binding).payload)
    intent = None
    if binding.payload["memory_mode"] == "bound":
        if type(memory_evidence) is not FunctionToolMemoryDisclosureEvidence:
            _invalid()
        evidence = FunctionToolMemoryDisclosureEvidence.from_payload(memory_evidence.payload)
        intent = _memory_intent(binding, evidence)
    elif memory_evidence is not None:
        _invalid()
    disclosure = to_json_compatible(binding.payload)
    del disclosure["host_generation_id"]
    del disclosure["computer_binding"]["host_generation_id"]
    del disclosure["computer_binding"]["resource_reference"]
    for key in _MEMORY_OPERATION_DIGESTS:
        del disclosure[key]
    disclosure["memory_disclosure_intent"] = intent
    del scope["agent_run_disclosure_binding_v1_digest"]
    scope["schema_version"] = 5
    scope["agent_run_disclosure_binding_v2_digest"] = _disclosure_digest(disclosure)
    return FunctionToolContextEgressAuthorityScope(scope)


def _dependency(payload, binding, role):
    if not isinstance(payload, Mapping):
        _invalid()
    version = payload.get("schema_version")
    if type(version) is not int or version not in (1, 2) or role == "recall" and version != 1:
        _invalid()
    value = _object(
        payload,
        _DEPENDENCY_FIELDS | ({"desired_embedding_settings_revision"} if version == 2 else set()),
    )
    if (
        value["schema_id"] != f"memory.operation.dependency_profile.v{version}"
        or value["memory_capability_name"] != f"memory.{role}"
        or scoped_authority_scope_digest(value) != binding.payload["dependency_digest"]
    ):
        _invalid()
    require_identifier(value["dependency_id"], versioned=True)
    provider = binding.payload["provider"]
    owner = _object(
        value["owner"], {"plugin_id", "activated_manifest_digest", "runtime_artifact_revision"}
    )
    if owner != {
        "plugin_id": provider["provider_plugin_id"],
        "activated_manifest_digest": provider["activated_manifest_digest"],
        "runtime_artifact_revision": provider["runtime_artifact_revision"],
    }:
        _invalid()
    if (
        version == 2
        and validate_plugin_settings_revision(value["desired_embedding_settings_revision"]) is None
    ):
        _invalid()
    for key, schemas in (
        (
            "retention_inference",
            {
                "memory.operation.retention_inference_dependency.v1",
                "memory.operation.retention_inference_dependency.structured.v1",
            },
        ),
        ("query_embedding", {"memory.operation.query_embedding_dependency.v1"}),
        ("document_embedding", {"memory.operation.document_embedding_dependency.v1"}),
    ):
        reference = value[key]
        if reference is not None:
            reference = _object(reference, {"schema_id", "digest"})
            if reference["schema_id"] not in schemas:
                _invalid()
            require_digest(reference["digest"])
    if role == "recall":
        if value["retention_inference"] is not None or value["document_embedding"] is not None:
            _invalid()
    elif value["query_embedding"] is not None or (
        version == 2 and value["document_embedding"] is None
    ):
        _invalid()
    return value


def _embedding(payload, role):
    value = _object(payload, _EMBEDDING_FIELDS)
    if (
        value["schema_id"] != f"memory.operation.{role}_embedding_dependency.v1"
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["role"] != f"{role}_embedding"
        or value["purpose"]
        != (MODEL_EMBED_QUERY_PURPOSE if role == "query" else MODEL_EMBED_DOCUMENT_PURPOSE)
        or value["binding_schema_id"] != "model.embed.binding.v1"
        or value["authority_scope_schema_id"] != "model.embed.authority_scope.v1"
    ):
        _invalid()
    require_digest(value["binding_digest"])
    require_digest(value["authority_scope_digest"])
    return value


def _reference(payload):
    return {"schema_id": payload["schema_id"], "digest": scoped_authority_scope_digest(payload)}


def _memory_intent(binding, evidence):
    outer = binding.payload
    lanes = {}
    prospective = evidence.document_embedding_dependency is not None
    for role, memory_binding, dependency, authority_type in (
        ("recall", evidence.recall_binding, evidence.recall_dependency, MemoryRecallAuthorityScope),
        (
            "observe",
            evidence.observe_binding,
            evidence.observe_dependency,
            MemoryObserveAuthorityScope,
        ),
    ):
        value = memory_binding.payload
        if (
            memory_binding.digest != outer[f"memory_{role}_binding_digest"]
            or authority_type.from_binding(memory_binding).digest
            != outer[f"memory_{role}_authority_scope_digest"]
            or value["caller"]
            != {
                "plugin_id": outer["agent_provider_plugin_id"],
                "activated_manifest_digest": outer["agent_manifest_digest"],
            }
            or value["provider"]["provider_id"] != outer[f"memory_{role}_provider_id"]
            or value["provider"]["provider_plugin_id"] != outer["memory_plugin_id"]
            or value["memory_scope_digest"] != outer["memory_scope_digest"]
            or value["participant"] != {"ordinal": 0, "required": True}
            or dependency["dependency_id"] != outer[f"memory_{role}_dependency_id"]
        ):
            _invalid()
        for name, field_name in (
            ("scope", "memory_scope_id"),
            ("recipient", "recipient_id"),
            ("downstream_flow", "downstream_flow_id"),
            ("policy", "policy_id"),
            ("limits", "limits_id"),
        ):
            key = "memory_scope_digest" if name == "scope" else f"{name}_digest"
            outer_key = "memory_scope_id" if name == "scope" else f"memory_{field_name}"
            if value[key] != scoped_authority_scope_digest(
                {
                    "schema_id": f"memory.operation.{name}_profile.v1",
                    "schema_version": 1,
                    field_name: outer[outer_key],
                }
            ):
                _invalid()
        base = to_json_compatible(value)
        normalized_dependency = to_json_compatible(dependency)
        if prospective:
            del base["dependency_digest"]
            del normalized_dependency["schema_id"]
            del normalized_dependency["schema_version"]
            normalized_dependency.pop("desired_embedding_settings_revision", None)
        if prospective and role == "recall":
            query = dict(evidence.document_embedding_dependency)
            query.update(
                schema_id="memory.operation.query_embedding_dependency.v1",
                role="query_embedding",
                purpose=MODEL_EMBED_QUERY_PURPOSE,
            )
            normalized_dependency["query_embedding"] = _reference(query)
        lanes[role] = {"binding": base, "dependency": normalized_dependency}
    if evidence.recall_dependency["owner"] != evidence.observe_dependency["owner"]:
        _invalid()
    return {
        "schema_id": "agent.run.memory_disclosure_intent.v1",
        "schema_version": 1,
        "mode": "prospective_embedding" if prospective else "exact",
        **lanes,
    }


def _disclosure_digest(payload):
    import hashlib

    return (
        "sha256:"
        + hashlib.sha256(
            canonical_json_bytes(
                {
                    "canonical_json_protocol": "branespace.canonical_json.v1",
                    "digest_protocol": "agent.run.function_tool_disclosure_binding.v2",
                    "binding": payload,
                }
            )
        ).hexdigest()
    )
