"""Immutable metadata for one fully validated sequential Memory pair.

The original plan and participant objects are custody tokens only. Metadata is
captured into a bounded closed tuple graph; materialization produces disposable
DTOs and never installs a mutable object back into the authoritative graph.
Live handlers remain exact operational identities, not reusable permission or
provider-currentness results.
"""

from __future__ import annotations

import gc
from dataclasses import fields
from functools import lru_cache
from types import MappingProxyType

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, to_json_compatible

__all__: tuple[str, ...] = ()

_MINT = object()
_MAX_NODES = 100_000
_MAX_BYTES = 8 * 1024 * 1024
_MAX_DEPTH = 64


def _unavailable():
    return ValueError("Memory prepared metadata unavailable.")


@lru_cache(maxsize=1)
def _schema():
    # This is a closed vocabulary, not a cache of caller-supplied classes.
    from branespace.app.services.extensions.runtime import (
        ActivatedPluginManifestDigest,
        PluginRuntimeLoadResult,
        PluginRuntimeLoadState,
        ProviderContractSidecarResult,
        ProviderHandlerReference,
    )
    from branespace.app.services.memory.operation_contracts.bindings import (
        MemoryDependencyProfile,
        MemoryDocumentEmbeddingDependency,
        MemoryQueryEmbeddingDependency,
        MemoryRetentionInferenceDependency,
    )
    from branespace.app.services.memory.operation_contracts.dtos import (
        MemoryDownstreamFlowProfile,
        MemoryLimitsProfile,
        MemoryPolicyProfile,
        MemoryRecipientProfile,
        MemoryScopeProfile,
    )
    from branespace.app.services.memory.operation_coordination.plans.models import (
        MemoryObserveParticipantSelection,
        MemoryRecallParticipantSelection,
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
    )
    from branespace.app.services.models.embedding.bindings import (
        ModelEmbeddingOperationBindingContext,
    )
    from branespace.app.services.models.inference.bindings import (
        ModelInferenceProviderBindingContext,
        ModelInferenceProviderBindingContextBinding,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
        SequentialAgentRunAuthorityScope,
        SequentialAgentRunBinding,
    )
    from branespace.kernel.domain.governance.permissions import RiskClass
    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
    from branespace.kernel.domain.memory.memory_operation_authority import (
        MemoryObserveAuthorityScope,
        MemoryObserveBinding,
        MemoryRecallAuthorityScope,
        MemoryRecallBinding,
    )
    from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
    from branespace.kernel.domain.models.model_embedding_authority import (
        ModelEmbeddingAuthorityScope,
    )
    from branespace.kernel.domain.models.model_inference_authority import (
        ModelInferenceAuthorityScope,
    )
    from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

    classes = (
        MemoryDependencyProfile,
        MemoryDocumentEmbeddingDependency,
        MemoryQueryEmbeddingDependency,
        MemoryRetentionInferenceDependency,
        MemoryDownstreamFlowProfile,
        MemoryLimitsProfile,
        MemoryPolicyProfile,
        MemoryRecipientProfile,
        MemoryScopeProfile,
        MemoryObserveParticipantSelection,
        MemoryRecallParticipantSelection,
        PreparedMemoryObserveParticipant,
        PreparedMemoryObservePlan,
        PreparedMemoryRecallParticipant,
        PreparedMemoryRecallPlan,
        ModelEmbeddingOperationBindingContext,
        ModelInferenceProviderBindingContext,
        ModelInferenceProviderBindingContextBinding,
        ActivatedPluginManifestDigest,
        PluginRuntimeLoadResult,
        ProviderContractSidecarResult,
        ProviderHandlerReference,
        SequentialAgentRunAuthorityScope,
        SequentialAgentRunBinding,
        ScopedPermissionGrant,
        MemoryObserveAuthorityScope,
        MemoryObserveBinding,
        MemoryRecallAuthorityScope,
        MemoryRecallBinding,
        ModelEmbeddingVectorSpace,
        ModelEmbeddingAuthorityScope,
        ModelInferenceAuthorityScope,
        ActiveCapabilityProviderDescriptor,
    )
    result = {}
    for cls in classes:
        names = tuple(field.name for field in fields(cls))
        opaque = ()
        if cls is PluginRuntimeLoadResult:
            # Only these facets participate in the admitted Memory plan. Other
            # provider facets remain owned by the live mounted runtime.
            names = (
                "plugin_id",
                "state",
                "detail",
                "provider_ids",
                "provider_handler_ids",
                "provider_contract_sidecars",
            )
        elif cls is ProviderHandlerReference:
            opaque = ("handler", "_runtime_artifact_snapshot")
        result[id(cls)] = (cls, names, opaque)
    for cls in (RiskClass, PluginRuntimeLoadState):
        result[id(cls)] = (cls, None, ())
    return MappingProxyType(result)


class _Capture:
    def __init__(self):
        self.nodes = []
        self.memo = {}
        self.active = set()
        self.visits = 0
        self.bytes = 0

    def encode(self, value, depth=0, *, opaque=False):
        self.visits += 1
        if self.visits > _MAX_NODES or depth > _MAX_DEPTH:
            raise _unavailable()
        cls = type(value)
        if opaque:
            # Only named operational fields of an exact registered DTO reach
            # this branch. No foreign property, equality or callback is read.
            return ("opaque", value)
        if value is None or cls is bool or cls is int or cls is str:
            if cls is str:
                self.bytes += len(value.encode("utf-8"))
            elif cls is int and value.bit_length() > 256:
                raise _unavailable()
            if self.bytes > _MAX_BYTES:
                raise _unavailable()
            return ("scalar", cls, value)
        shape = _schema().get(id(cls))
        if shape is not None and shape[0] is not cls:
            raise _unavailable()
        if shape is not None and shape[1] is None:
            return ("enum", value)
        if (
            not any(
                cls is known for known in (tuple, list, dict, MappingProxyType, FrozenJsonArray)
            )
            and shape is None
        ):
            raise _unavailable()
        key = id(value)
        if key in self.active:
            raise _unavailable()
        if key in self.memo:
            return ("node", self.memo[key][1])
        index = len(self.nodes)
        self.memo[key] = (value, index)
        self.nodes.append(None)
        self.active.add(key)
        child_depth = depth + 1
        if cls is MappingProxyType:
            backing = gc.get_referents(value)
            if len(backing) != 1 or type(backing[0]) is not dict:
                raise _unavailable()
            value = backing[0]
        if cls is dict or cls is MappingProxyType:
            items = []
            for name, item in dict.items(value):
                if type(name) is not str:
                    raise _unavailable()
                items.append((self.encode(name, child_depth), self.encode(item, child_depth)))
            node = ("mapping", tuple(items))
        elif cls is tuple or cls is list or cls is FrozenJsonArray:
            values = object.__getattribute__(value, "_values") if cls is FrozenJsonArray else value
            if cls is FrozenJsonArray and type(values) is not tuple:
                raise _unavailable()
            node = ("array", cls, tuple(self.encode(item, child_depth) for item in values))
        else:
            node = (
                "dto",
                cls,
                tuple(
                    (
                        name,
                        self.encode(
                            object.__getattribute__(value, name),
                            child_depth,
                            opaque=name in shape[2],
                        ),
                    )
                    for name in shape[1]
                ),
            )
        self.active.remove(key)
        self.nodes[index] = node
        return ("node", index)


def _materialize(nodes, root, *, immutable_json=False):
    memo = {}

    def decode(encoded):
        kind = encoded[0]
        if kind == "scalar":
            return encoded[2]
        if kind == "enum" or kind == "opaque":
            return encoded[1]
        index = encoded[1]
        if index in memo:
            return memo[index]
        node = nodes[index]
        if node[0] == "mapping":
            value = MappingProxyType({decode(key): decode(item) for key, item in node[1]})
        elif node[0] == "array":
            values = tuple(decode(item) for item in node[2])
            if immutable_json or node[1] is tuple:
                value = values
            elif node[1] is FrozenJsonArray:
                value = FrozenJsonArray(values)
            else:
                value = list(values)
        else:
            cls = node[1]
            value = object.__new__(cls)
            values = {name: decode(item) for name, item in node[2]}
            for field in fields(cls):
                # The unused live-runtime facet fields all default to ().
                item = values.get(field.name, ())
                object.__setattr__(value, field.name, item)
        memo[index] = value
        return value

    return decode(root)


class _PreparedMemoryPairSnapshot(tuple):
    __slots__ = ()

    def __new__(cls, guard, tokens, nodes, roots, payloads, expectations, lanes):
        if guard is not _MINT:
            raise _unavailable()
        return tuple.__new__(cls, (tokens, nodes, roots, payloads, expectations, lanes))

    def _require_tokens(self, *, outer, binding, authority_scope, recall_plan, observe_plan):
        actual = (outer, binding, authority_scope, recall_plan, observe_plan)
        if any(value is not token for value, token in zip(actual, self[0][:5], strict=True)):
            raise _unavailable()
        self._require_plan_tokens(0)
        self._require_plan_tokens(1)

    def _require_plan_tokens(self, ordinal):
        from branespace.app.services.memory.operation_coordination.plans.models import (
            PreparedMemoryObservePlan,
            PreparedMemoryRecallPlan,
        )

        plan = self[0][3 + ordinal]
        expected = PreparedMemoryRecallPlan if ordinal == 0 else PreparedMemoryObservePlan
        if (
            type(plan) is not expected
            or plan.participants is not self[0][5 + ordinal]
            or plan.caller_activation is not self[0][7]
        ):
            raise _unavailable()

    def _plan(self, plan):
        if plan is self[0][3]:
            return _PreparedMemoryPlanSnapshot(_MINT, self, 0)
        if plan is self[0][4]:
            return _PreparedMemoryPlanSnapshot(_MINT, self, 1)
        raise _unavailable()

    def _materialize(self):
        return _materialize(self[1], self[2][0])

    @property
    def payloads(self):
        return self[3]


class _PreparedMemoryPlanSnapshot(tuple):
    __slots__ = ()

    def __new__(cls, guard, pair, ordinal):
        if guard is not _MINT or type(pair) is not _PreparedMemoryPairSnapshot:
            raise _unavailable()
        participants = tuple(
            _PreparedMemoryParticipantSnapshot(_MINT, pair, ordinal, index)
            for index in range(len(pair[0][5 + ordinal]))
        )
        by_identity = MappingProxyType({id(item.participant_token): item for item in participants})
        return tuple.__new__(cls, (pair, ordinal, participants, by_identity))

    @property
    def plan_token(self):
        return self[0][0][3 + self[1]]

    @property
    def participant_tokens(self):
        return self[0][0][5 + self[1]]

    @property
    def caller_activation_token(self):
        return self[0][0][7]

    @property
    def provider_ids(self):
        return self[0][5][self[1]][0]

    @property
    def provider_activation_values(self):
        return self[0][5][self[1]][1]

    def _require_tokens(self):
        self[0]._require_plan_tokens(self[1])

    def _participant(self, participant):
        self._require_tokens()
        snapshot = self[3].get(id(participant))
        if snapshot is None or snapshot.participant_token is not participant:
            raise _unavailable()
        return snapshot

    def _materialize(self):
        self._require_tokens()
        return _materialize(self[0][1], self[0][2][1 + self[1]])

    def _expectations(self):
        self._require_tokens()
        return _materialize(self[0][1], self[0][4][self[1]])


class _PreparedMemoryParticipantSnapshot(tuple):
    __slots__ = ()

    def __new__(cls, guard, pair, plan_ordinal, ordinal):
        if guard is not _MINT or type(pair) is not _PreparedMemoryPairSnapshot:
            raise _unavailable()
        return tuple.__new__(cls, (pair, plan_ordinal, ordinal))

    @property
    def plan_token(self):
        return self[0][0][3 + self[1]]

    @property
    def participant_token(self):
        return self[0][0][5 + self[1]][self[2]]

    @property
    def dependency_token(self):
        return self[0][0][8][self[1]][self[2]]

    def _materialize(self):
        self[0]._require_plan_tokens(self[1])
        return _materialize(self[0][1], self[0][2][3][self[1]][self[2]])


def _capture_prepared_memory_pair(*, outer, binding, authority_scope, recall_plan, observe_plan):
    """Capture only after the caller has completed the ordinary cold pair join."""
    from branespace.app.services.memory.operation_authority.authority_checks import (
        _memory_plan_grant_expectations,
    )

    encoder = _Capture()
    roots = (
        encoder.encode((binding, authority_scope, recall_plan, observe_plan)),
        encoder.encode(recall_plan),
        encoder.encode(observe_plan),
        tuple(
            tuple(encoder.encode(participant) for participant in plan.participants)
            for plan in (recall_plan, observe_plan)
        ),
    )
    payload_roots = (encoder.encode(binding.payload), encoder.encode(authority_scope.payload))
    expectations = tuple(
        encoder.encode(_memory_plan_grant_expectations(plan))
        for plan in (recall_plan, observe_plan)
    )
    nodes = tuple(encoder.nodes)
    payloads = tuple(_materialize(nodes, root, immutable_json=True) for root in payload_roots)
    plans = tuple(_materialize(nodes, root) for root in roots[1:3])
    lanes = tuple(
        (
            tuple(participant.provider.provider_id for participant in plan.participants),
            tuple(
                (
                    participant.provider_activation.plugin_id,
                    participant.provider_activation.manifest_digest,
                    participant.provider_activation.runtime_artifact_revision,
                )
                for participant in plan.participants
            ),
        )
        for plan in plans
    )
    dependency_tokens = tuple(
        tuple(
            (
                participant.selection.dependency,
                participant.selection.dependency.retention_inference,
                next(
                    (
                        child.binding
                        for child in (
                            participant.selection.dependency.query_embedding,
                            participant.selection.dependency.document_embedding,
                        )
                        if child is not None
                    ),
                    None,
                ),
            )
            for participant in plan.participants
        )
        for plan in (recall_plan, observe_plan)
    )
    tokens = (
        outer,
        binding,
        authority_scope,
        recall_plan,
        observe_plan,
        recall_plan.participants,
        observe_plan.participants,
        recall_plan.caller_activation,
        dependency_tokens,
    )
    return _PreparedMemoryPairSnapshot(_MINT, tokens, nodes, roots, payloads, expectations, lanes)


def _capture_payload_witness(record):
    # Only the cold schema normalizer can supply this graph. Arrays are the one
    # mutable backing edge in its otherwise detached mapping/scalar tree.
    root = record.payload
    if type(root) is not MappingProxyType:
        raise _unavailable()
    arrays, seen = [], set()

    def visit(value):
        if type(value) in (MappingProxyType, FrozenJsonArray):
            if id(value) in seen:
                raise _unavailable()
            seen.add(id(value))
        if type(value) is MappingProxyType:
            for key, item in value.items():
                if type(key) is not str:
                    raise _unavailable()
                visit(item)
        elif type(value) is FrozenJsonArray:
            backing = value._values
            if type(backing) is not tuple:
                raise _unavailable()
            arrays.append((value, backing))
            for item in backing:
                visit(item)
        elif value is not None and type(value) not in (str, int, bool):
            raise _unavailable()

    visit(root)
    return root, canonical_json_bytes(to_json_compatible(root)), tuple(arrays), record


def _require_payload_custody(record, witness) -> None:
    root, _, arrays, original_record = witness
    if (
        record is not original_record
        or record.payload is not root
        or any(
            type(array) is not FrozenJsonArray
            or type(array._values) is not tuple
            or array._values is not backing
            for array, backing in arrays
        )
    ):
        raise _unavailable()


def _require_payload_witness(record, witness):
    _require_payload_custody(record, witness)
    # Canonicalize the same detached snapshot that subsequent joins consume.
    # No retained JSON or historical validation result substitutes for this read.
    payload = to_json_compatible(record.payload)
    if canonical_json_bytes(payload) != witness[1]:
        raise _unavailable()
    _require_payload_custody(record, witness)
    return payload
