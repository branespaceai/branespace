"""Private, bounded detached Profile metadata; never an authority cache.

Only the named DTO vocabulary is accepted. Operational identity leaves stay
mounted; their consumed descriptors are witnessed separately. Mounted runtime,
loading generation and artifact bytes remain the mounted checker's responsibility.
"""

from __future__ import annotations

import gc
import math
from dataclasses import fields
from functools import lru_cache
from pathlib import PosixPath
from types import BuiltinFunctionType, FunctionType, MappingProxyType, MethodType
from typing import NamedTuple

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

__all__: tuple[str, ...] = ()
_MAX_NODES = 100_000
_MAX_BYTES = 8 * 1024 * 1024
_MAX_DEPTH = 64


class _ProfileMetadataUnavailable(ValueError):
    def __init__(self):
        super().__init__("Profile metadata is unavailable.")


class _ProfileMetadataCacheIneligible(_ProfileMetadataUnavailable):
    """Capture was unsupported or over budget; the ordinary cold path may run."""


@lru_cache(maxsize=1)
def _schema():
    # Lazy imports avoid the preparation modules' existing dependency cycle.
    from branespace.app.runtime.agent_worker.recipe import (
        AgentRunSequentialWorkerLaunchRecipe,
    )
    from branespace.app.runtime.plugins.artifacts import (
        PluginRuntimeArtifactSnapshot,
    )
    from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
        PreparedSequentialNativeTool,
    )
    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
        _SequentialAgentRoleEvidence,
    )
    from branespace.app.services.agents.tools.native.provider_options import (
        ResolvedAgentToolProviderOption,
    )
    from branespace.app.services.agents.tools.preparation.agent import (
        PreparedFunctionToolAgent,
    )
    from branespace.app.services.agents.tools.preparation.model import (
        PreparedFunctionToolModel,
    )
    from branespace.app.services.agents.tools.preparation.tools import (
        ResolvedTypedToolProjection,
    )
    from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
        AgentToolProviderAuthorityDescriptor,
        AgentToolProviderOption,
        AgentToolProviderOptionsResolverReference,
        FunctionToolRuntimeContribution,
    )
    from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
        AgentRunSequentialWorkerHandlerRegistration,
        AgentRunSequentialWorkerRuntimeFacet,
    )
    from branespace.app.services.extensions.runtime.loading.dtos import (
        ActivatedPluginManifestDigest,
        PluginRuntimeLoadResult,
        PluginRuntimeLoadState,
        ProviderContractSidecarResult,
        ProviderHandlerReference,
    )
    from branespace.app.services.extensions.runtime.loading.queries import (
        PluginRuntimeLoadingResult,
    )
    from branespace.app.services.extensions.runtime.mounted.mount import (
        MountedPluginRuntime,
    )
    from branespace.app.services.models.inference.bindings import (
        ModelInferenceProviderBindingContext,
        ModelInferenceProviderBindingContextBinding,
    )
    from branespace.kernel.domain.agents.presets.composition_presets import (
        AgentRunCompositionPresetStatus,
    )
    from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
        SequentialAgentRunCompositionPresetRecord,
        SequentialAgentRunFunctionToolPresetDocument,
        SequentialAgentRunMemoryMode,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
        SequentialNativeToolBinding,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
        AgentRunSequentialRuntimeRequirementDescriptor,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
        AgentRunSequentialWorkerSettings,
    )
    from branespace.kernel.domain.capabilities.contract_declarations import (
        CapabilityContractPackage,
        CapabilityContractReference,
        CapabilityContractSchema,
        CapabilityContractSemanticProfile,
        RequiredCapabilityContractRequirement,
    )
    from branespace.kernel.domain.computer.resources.resource_selections import (
        ComputerSelectionId,
    )
    from branespace.kernel.domain.extensions.domain_record_authorities import (
        DomainRecordAuthorityDeclaration,
        DomainRecordAuthorityKind,
        DomainRecordAuthorityModeDeclaration,
    )
    from branespace.kernel.domain.extensions.domain_records import (
        DomainRecordDisplayDeclaration,
        DomainRecordPresentationControl,
        DomainRecordPresentationDeclaration,
        DomainRecordPresentationField,
        DomainRecordPresentationOperation,
        DomainRecordReferenceDeclaration,
        DomainRecordTypeDeclaration,
        DomainRecordVersionReferenceDeclaration,
    )
    from branespace.kernel.domain.extensions.plugin_views import (
        PluginViewAgentAccess,
        PluginViewFileSubject,
        PluginViewOperationDeclaration,
        PluginViewRecordAccessDeclaration,
        PluginViewResourceDeclaration,
        PluginViewSubjectAccessDeclaration,
        PluginViewToolResultAccessDeclaration,
        PluginViewTypeDeclaration,
        ViewRecordOperation,
    )
    from branespace.kernel.domain.extensions.plugins import (
        PluginCapabilities,
        PluginConnectionSecretRequirement,
        PluginConnectionType,
        PluginManifest,
        PluginMetadataFacetSchema,
        PluginSettingsAction,
        ProvidedCapability,
        ProviderRuntimeArtifactDeclaration,
    )
    from branespace.kernel.domain.extensions.relevance_declarations import (
        RelevanceQueryMode,
        RelevanceRouteDeclaration,
        RelevanceRouteKind,
        SemanticFacetDeclaration,
        SemanticMaterialKind,
    )
    from branespace.kernel.domain.extensions.skills import (
        PluginSkillDeclaration,
    )
    from branespace.kernel.domain.governance.permissions import (
        RiskClass,
    )
    from branespace.kernel.domain.model_context.budgets import ModelContextFacts
    from branespace.kernel.domain.tools.agent.authority.scopes import (
        ModelToolsAuthorityScope,
    )
    from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
    from branespace.kernel.domain.tools.agent.declarations.bindings import (
        SavedToolBinding,
        SavedToolBindingSet,
    )
    from branespace.kernel.domain.tools.agent.declarations.facets import (
        AgentToolContractFamily,
        AgentToolProjection,
        AgentToolRemoteClient,
        AgentToolRemoteSource,
        ModelToolContractCompatibility,
    )
    from branespace.kernel.domain.tools.agent.declarations.policy import (
        AgentToolContractPolicy,
        AgentToolProviderPolicy,
    )
    from branespace.kernel.domain.tools.agent.declarations.projections import (
        AgentToolRequestProjection,
        AgentToolResponseProjection,
    )
    from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
        ImageGenerationAuthorityScope,
    )
    from branespace.kernel.domain.tools.capabilities.web_search_authority import (
        WebSearchAuthorityScope,
    )
    from branespace.kernel.services.capabilities.registry import (
        ActiveCapabilityProviderDescriptor,
    )
    from branespace.kernel.services.extensions.plugins.activated_contracts import (
        ActivatedPluginManifest,
    )

    classes = (
        PreparedFunctionToolAgent,
        PreparedFunctionToolModel,
        ResolvedTypedToolProjection,
        ResolvedAgentToolProviderOption,
        PreparedSequentialNativeTool,
        _SequentialAgentRoleEvidence,
        ModelInferenceProviderBindingContext,
        ModelInferenceProviderBindingContextBinding,
        ModelContextFacts,
        AgentToolProviderAuthorityDescriptor,
        AgentToolProviderOption,
        AgentToolProviderOptionsResolverReference,
        FunctionToolRuntimeContribution,
        ActivatedPluginManifestDigest,
        ProviderContractSidecarResult,
        ProviderHandlerReference,
        PluginRuntimeLoadResult,
        AgentRunSequentialWorkerHandlerRegistration,
        ModelToolsAuthorityScope,
        SavedToolBinding,
        SavedToolBindingSet,
        AgentToolProjection,
        AgentToolContractFamily,
        ModelToolContractCompatibility,
        AgentToolRemoteSource,
        AgentToolRemoteClient,
        AgentToolContractPolicy,
        AgentToolProviderPolicy,
        AgentToolArgumentsSchema,
        AgentToolRequestProjection,
        AgentToolResponseProjection,
        SequentialAgentRunCompositionPresetRecord,
        SequentialAgentRunFunctionToolPresetDocument,
        AgentRunSequentialWorkerSettings,
        SequentialNativeToolBinding,
        ComputerSelectionId,
        ImageGenerationAuthorityScope,
        WebSearchAuthorityScope,
        PluginManifest,
        PluginCapabilities,
        ProvidedCapability,
        PluginMetadataFacetSchema,
        PluginConnectionSecretRequirement,
        PluginConnectionType,
        PluginSettingsAction,
        ProviderRuntimeArtifactDeclaration,
        DomainRecordReferenceDeclaration,
        DomainRecordVersionReferenceDeclaration,
        DomainRecordDisplayDeclaration,
        DomainRecordTypeDeclaration,
        DomainRecordPresentationField,
        DomainRecordPresentationDeclaration,
        DomainRecordAuthorityDeclaration,
        DomainRecordAuthorityModeDeclaration,
        PluginViewTypeDeclaration,
        PluginViewRecordAccessDeclaration,
        PluginViewSubjectAccessDeclaration,
        PluginViewFileSubject,
        PluginViewOperationDeclaration,
        PluginViewToolResultAccessDeclaration,
        PluginViewResourceDeclaration,
        PluginViewAgentAccess,
        SemanticFacetDeclaration,
        RelevanceRouteDeclaration,
        PluginSkillDeclaration,
        CapabilityContractPackage,
        CapabilityContractReference,
        RequiredCapabilityContractRequirement,
        CapabilityContractSemanticProfile,
        CapabilityContractSchema,
        ActivatedPluginManifest,
        ActiveCapabilityProviderDescriptor,
    )
    schemas = {cls: tuple(field.name for field in fields(cls)) for cls in classes}
    schemas[PluginRuntimeLoadResult] = (
        "plugin_id",
        "state",
        "detail",
        "provider_ids",
        "provider_handler_ids",
        "provider_contract_sidecars",
    )
    for cls in (
        AgentRunSequentialWorkerRuntimeFacet,
        AgentRunSequentialWorkerLaunchRecipe,
        AgentRunSequentialRuntimeRequirementDescriptor,
    ):
        schemas[cls] = cls.__slots__
    retained_fields = {
        _SequentialAgentRoleEvidence: frozenset(
            (
                "facet",
                "activation",
                "load_result",
                "runtime_requirement",
                "worker_recipe",
                "contract_sidecar",
                "handler_registration",
            )
        ),
        AgentRunSequentialWorkerRuntimeFacet: frozenset(
            schemas[AgentRunSequentialWorkerRuntimeFacet]
        ),
        ProviderHandlerReference: frozenset(("handler", "_runtime_artifact_snapshot")),
        AgentToolProviderOptionsResolverReference: frozenset(("resolver",)),
    }
    implicit = (ProviderHandlerReference, AgentToolProviderOptionsResolverReference)
    opaque = (
        MountedPluginRuntime,
        PluginRuntimeLoadingResult,
        PluginRuntimeArtifactSnapshot,
        FunctionType,
        BuiltinFunctionType,
        MethodType,
    )
    enums = (
        PluginRuntimeLoadState,
        SequentialAgentRunMemoryMode,
        AgentRunCompositionPresetStatus,
        DomainRecordPresentationControl,
        DomainRecordPresentationOperation,
        DomainRecordAuthorityKind,
        ViewRecordOperation,
        SemanticMaterialKind,
        RelevanceRouteKind,
        RelevanceQueryMode,
        RiskClass,
    )
    roots = (
        SequentialAgentRunCompositionPresetRecord,
        PreparedFunctionToolAgent,
        AgentRunSequentialWorkerSettings,
        str,
        PreparedSequentialNativeTool,
        PreparedSequentialNativeTool,
        ResolvedTypedToolProjection,
        ActivatedPluginManifest,
    )
    return schemas, retained_fields, implicit, opaque, enums, roots


def _exact_class(cls, classes):
    return any(cls is known for known in classes)


class _ClassShape(NamedTuple):
    cls: type
    names: tuple[str, ...] | None
    retained: frozenset[str]
    kind: str


@lru_cache(maxsize=1)
def _schema_index():
    # Only the static trusted vocabulary is indexed. Integer keys avoid invoking
    # a foreign metaclass's hash/equality, and retained class references prevent
    # class-id reuse. No caller-supplied class is ever added to this index.
    schemas, retained, implicit, opaque, enums, _ = _schema()
    indexed = {}
    for cls in (*schemas, *opaque, *enums):
        kind = (
            "opaque"
            if _exact_class(cls, opaque)
            else "identity"
            if _exact_class(cls, implicit)
            else "enum"
            if _exact_class(cls, enums)
            else "dto"
        )
        indexed[id(cls)] = _ClassShape(cls, schemas.get(cls), retained.get(cls, frozenset()), kind)
    return MappingProxyType(indexed)


class _Encoder:
    def __init__(self, leaves=None, *, limits=None):
        self.schema_index = _schema_index()
        self.leaves = [] if leaves is None else list(leaves)
        self.existing = leaves is not None
        self.indices = {id(item[0]): i for i, item in enumerate(self.leaves)}
        self.nodes = 0
        self.bytes = 0
        self.depth = 0
        self.limits = limits
        self.table = []
        self.memo = {}
        self.active = set()

    def encode(self, value, depth=0, retain=False):
        self.nodes += 1
        self.depth = max(self.depth, depth)
        if self.limits is not None and (depth > self.limits[2] or self.nodes > self.limits[0]):
            raise _ProfileMetadataUnavailable()
        cls = type(value)
        if value is None:
            return ("scalar", type(None), None)
        if cls is str or cls is int or cls is bool or cls is float or cls is bytes:
            if retain:
                raise _ProfileMetadataUnavailable()
            return self._scalar(value, cls)
        shape = self.schema_index.get(id(cls))
        if shape is not None and shape.cls is not cls:
            raise _ProfileMetadataUnavailable()
        ordinary = not retain and (shape is None or shape.kind not in ("identity", "opaque"))
        if ordinary and (
            cls is tuple
            or cls is list
            or cls is dict
            or cls is MappingProxyType
            or cls is FrozenJsonArray
            or shape is not None
            and shape.names is not None
        ):
            key = id(value)
            if key in self.active:
                raise _ProfileMetadataUnavailable()
            if key in self.memo:
                return ("node", self.memo[key][1])
            index = len(self.table)
            self.memo[key] = (value, index)
            self.table.append(None)
            self.active.add(key)
            self.table[index] = self._encode_value(value, depth, retain, shape)
            self.active.remove(key)
            return ("node", index)
        return self._encode_value(value, depth, retain, shape)

    def _scalar(self, value, cls):
        if cls is str or cls is bytes:
            self.bytes += len(value)
            if self.limits is not None and self.bytes > self.limits[1]:
                raise _ProfileMetadataUnavailable()
            if cls is str:
                self.bytes += len(value.encode("utf-8", errors="strict")) - len(value)
        elif cls is int and value.bit_length() > 256 or cls is float and not math.isfinite(value):
            raise _ProfileMetadataUnavailable()
        if self.limits is not None and self.bytes > self.limits[1]:
            raise _ProfileMetadataUnavailable()
        return ("scalar", cls, value)

    def _encode_value(self, value, depth, retain, shape):
        cls = type(value)
        if retain or shape is not None and shape.kind in ("identity", "opaque"):
            if shape is None or shape.names is None and shape.kind != "opaque":
                raise _ProfileMetadataUnavailable()
            index = self.indices.get(id(value))
            if index is None:
                if self.existing:
                    raise _ProfileMetadataUnavailable()
                index = len(self.leaves)
                self.indices[id(value)] = index
                self.leaves.append((value, None))
                witness = self.descriptor(value, depth + 1)
                self.leaves[index] = (value, witness)
            elif self.leaves[index][0] is not value:
                raise _ProfileMetadataUnavailable()
            return ("identity", index)
        if shape is not None and shape.kind == "enum":
            return ("enum", cls, self.encode(value.value, depth + 1))
        if cls is PosixPath:
            return ("path", self.encode(str(value), depth + 1))
        if cls is FrozenJsonArray:
            values = object.__getattribute__(value, "_values")
            if type(values) is not tuple:
                raise _ProfileMetadataUnavailable()
            return ("array", self.encode(values, depth + 1))
        if cls is tuple or cls is list or cls is dict or cls is MappingProxyType:
            if cls is MappingProxyType:
                backing = gc.get_referents(value)
                if len(backing) != 1 or type(backing[0]) is not dict:
                    raise _ProfileMetadataUnavailable()
            if self.limits is not None and len(value) > self.limits[0] - self.nodes:
                raise _ProfileMetadataUnavailable()
            if cls is dict or cls is MappingProxyType:
                if any(type(key) is not str for key in value):
                    raise _ProfileMetadataUnavailable()
                return (
                    "mapping",
                    cls,
                    tuple(
                        (self.encode(k, depth + 1), self.encode(v, depth + 1))
                        for k, v in value.items()
                    ),
                )
            return ("sequence", cls, tuple(self.encode(v, depth + 1) for v in value))
        if shape is not None and shape.names is not None:
            return ("dto", cls, self.descriptor(value, depth + 1))
        raise _ProfileMetadataUnavailable()

    def descriptor(self, value, depth):
        cls = type(value)
        shape = self.schema_index.get(id(cls))
        if shape is None or shape.cls is not cls:
            raise _ProfileMetadataUnavailable()
        if shape.kind == "opaque":
            return None
        if shape.names is None:
            raise _ProfileMetadataUnavailable()
        names, retained = shape.names, shape.retained
        result = tuple(
            (name, self.encode(object.__getattribute__(value, name), depth, name in retained))
            for name in names
        )
        if cls.__name__ == "AgentRunSequentialWorkerLaunchRecipe":
            from branespace.app.services.agents.runs.sequential.memory.preparation.outer_values import (
                _worker_recipe_identity,
            )

            result += (("__recipe_identity__", self.encode(_worker_recipe_identity(value), depth)),)
        return result


def _materialize(tree, leaves, nodes, memo):
    kind = tree[0]
    if kind == "node":
        index = tree[1]
        if index not in memo:
            memo[index] = _materialize(nodes[index], leaves, nodes, memo)
        return memo[index]
    if kind == "scalar":
        return tree[2]
    if kind == "identity":
        return leaves[tree[1]][0]
    if kind == "enum":
        return tree[1](_materialize(tree[2], leaves, nodes, memo))
    if kind == "path":
        return PosixPath(_materialize(tree[1], leaves, nodes, memo))
    if kind == "array":
        return FrozenJsonArray(iter(_materialize(tree[1], leaves, nodes, memo)))
    if kind == "sequence":
        values = (_materialize(v, leaves, nodes, memo) for v in tree[2])
        return tuple(values) if tree[1] is tuple else list(values)
    if kind == "mapping":
        values = {
            _materialize(k, leaves, nodes, memo): _materialize(v, leaves, nodes, memo)
            for k, v in tree[2]
        }
        return MappingProxyType(values) if tree[1] is MappingProxyType else values
    cls = tree[1]
    result = object.__new__(cls)
    # Runtime load-result snapshots intentionally omit operational contributions.
    if cls.__name__ == "PluginRuntimeLoadResult":
        for field in fields(cls):
            if field.name.startswith("_"):
                object.__setattr__(result, field.name, ())
    for name, value in tree[2]:
        if name != "__recipe_identity__":
            object.__setattr__(result, name, _materialize(value, leaves, nodes, memo))
    return result


def _same_tree(left, left_nodes, right, right_nodes):
    pending = [(left, right)]
    visited = set()
    while pending:
        left, right = pending.pop()
        if left[0] == "node" and right[0] == "node":
            pair = (left[1], right[1])
            if pair in visited:
                continue
            visited.add(pair)
        if left[0] == "node":
            left = left_nodes[left[1]]
        if right[0] == "node":
            right = right_nodes[right[1]]
        if left[0] != right[0]:
            return False
        kind = left[0]
        if kind in ("scalar", "identity"):
            if left != right:
                return False
        elif kind in ("path", "array"):
            pending.append((left[1], right[1]))
        elif kind == "enum":
            if left[1] is not right[1]:
                return False
            pending.append((left[2], right[2]))
        else:
            if left[1] is not right[1] or len(left[2]) != len(right[2]):
                return False
            if kind == "dto":
                for (name, value), (other_name, other) in zip(left[2], right[2], strict=True):
                    if name != other_name:
                        return False
                    pending.append((value, other))
            elif kind == "mapping":
                for (key, value), (other_key, other) in zip(left[2], right[2], strict=True):
                    pending.extend(((key, other_key), (value, other)))
            else:
                pending.extend(zip(left[2], right[2], strict=True))
    return True


class _Matcher(_Encoder):
    """Compare one live graph without allocating another encoded snapshot.

    The witness supplies the closed vocabulary. Each call still traverses the
    caller's values, checks exact types and operational identities, and accounts
    for the same unique-object, byte and depth budgets as the encoder. Nothing
    is retained between comparisons.
    """

    def __init__(self, leaves, nodes, *, limits):
        super().__init__(leaves, limits=limits)
        self.witness_nodes = nodes

    def matches(self, tree, value, depth=0):
        self.nodes += 1
        self.depth = max(self.depth, depth)
        if depth > self.limits[2] or self.nodes > self.limits[0]:
            raise _ProfileMetadataUnavailable()
        if tree[0] != "node":
            return self._matches_value(tree, value, depth)
        key = id(value)
        if key in self.active:
            raise _ProfileMetadataUnavailable()
        prior = self.memo.get(key)
        if prior is not None:
            return prior[0] is value and _same_tree(
                tree,
                self.witness_nodes,
                prior[1],
                self.witness_nodes,
            )
        self.memo[key] = (value, tree)
        self.active.add(key)
        try:
            return self._matches_value(self.witness_nodes[tree[1]], value, depth)
        finally:
            self.active.remove(key)

    def _matches_value(self, tree, value, depth):
        kind, cls = tree[0], type(value)
        if kind == "scalar":
            return cls is tree[1] and (value is None or self._scalar(value, cls) == tree)
        if kind == "identity":
            return value is self.leaves[tree[1]][0]
        if kind == "enum":
            return cls is tree[1] and self.matches(tree[2], value.value, depth + 1)
        if kind == "path":
            return cls is PosixPath and self.matches(tree[1], str(value), depth + 1)
        if kind == "array":
            if cls is not FrozenJsonArray:
                return False
            values = object.__getattribute__(value, "_values")
            return type(values) is tuple and self.matches(tree[1], values, depth + 1)
        if cls is not tree[1]:
            return False
        if kind == "dto":
            for name, expected in tree[2]:
                if name == "__recipe_identity__":
                    from branespace.app.services.agents.runs.sequential.memory.preparation.outer_values import (
                        _worker_recipe_identity,
                    )

                    actual = _worker_recipe_identity(value)
                else:
                    actual = object.__getattribute__(value, name)
                if not self.matches(expected, actual, depth + 1):
                    return False
            return True
        if cls is MappingProxyType:
            backing = gc.get_referents(value)
            if len(backing) != 1 or type(backing[0]) is not dict:
                return False
        if len(value) != len(tree[2]) or len(value) > self.limits[0] - self.nodes:
            return False
        if kind == "mapping":
            if any(type(key) is not str for key in value):
                return False
            return all(
                self.matches(expected_key, key, depth + 1)
                and self.matches(expected_value, item, depth + 1)
                for (expected_key, expected_value), (key, item) in zip(
                    tree[2], value.items(), strict=True
                )
            )
        return all(
            self.matches(expected, item, depth + 1)
            for expected, item in zip(tree[2], value, strict=True)
        )


def _require_roots(values):
    if len(values) != 8:
        raise _ProfileMetadataUnavailable()
    roots = _schema()[5]
    for index, (value, cls) in enumerate(zip(values, roots, strict=True)):
        if index in (4, 5) and value is None:
            continue
        if index in (6, 7):
            if type(value) is not tuple or any(type(item) is not cls for item in value):
                raise _ProfileMetadataUnavailable()
        elif type(value) is not cls:
            raise _ProfileMetadataUnavailable()


class _ProfileMetadataSnapshot(tuple):
    __slots__ = ()

    def __new__(cls, tree, leaves, nodes, limits):
        return tuple.__new__(cls, (tree, leaves, nodes, limits))

    @property
    def _tree(self):
        return self[0]

    @property
    def _leaves(self):
        return self[1]

    @property
    def _nodes(self):
        return self[2]

    def __repr__(self):
        return "<Profile metadata snapshot>"

    def require_integrity(self):
        try:
            matcher = _Matcher(self._leaves, self._nodes, limits=self[3])
            for value, witness in self._leaves:
                if witness is None:
                    continue
                # Descriptor fields were encoded at depth zero. Compare the
                # live leaves directly instead of allocating a second graph.
                if not matcher._matches_value(("dto", type(value), witness), value, -1):
                    raise _ProfileMetadataUnavailable()
        except AttributeError, KeyError, TypeError, ValueError, RecursionError:
            raise _ProfileMetadataUnavailable() from None

    def materialize(self):
        self.require_integrity()
        return _materialize(self._tree, self._leaves, self._nodes, {})

    def require_matches(
        self,
        record,
        agent,
        worker_settings,
        computer_resource_reference,
        image_generation,
        web_search,
        projections,
        manifests,
    ):
        values = (
            record,
            agent,
            worker_settings,
            computer_resource_reference,
            image_generation,
            web_search,
            projections,
            manifests,
        )
        try:
            self.require_integrity()
            _require_roots(values)
            matcher = _Matcher(self._leaves, self._nodes, limits=self[3])
            if not matcher.matches(self._tree, values):
                raise _ProfileMetadataUnavailable()
        except AttributeError, KeyError, TypeError, ValueError, RecursionError:
            raise _ProfileMetadataUnavailable() from None


def capture_profile_metadata(
    record,
    agent,
    worker_settings,
    computer_resource_reference,
    image_generation,
    web_search,
    projections,
    manifests,
    *,
    retained=True,
):
    """Capture inert metadata; only generation retention uses the cache budget.

    An uncached consumer already owns its prepared values. Its local witness is
    sized to those values and never retained by the generation's index.
    """
    values = (
        record,
        agent,
        worker_settings,
        computer_resource_reference,
        image_generation,
        web_search,
        projections,
        manifests,
    )
    try:
        _require_roots(values)
        limits = (_MAX_NODES, _MAX_BYTES, _MAX_DEPTH) if retained else None
        encoder = _Encoder(limits=limits)
        tree = encoder.encode(values)
    except AttributeError, KeyError, TypeError, ValueError, RecursionError:
        raise _ProfileMetadataCacheIneligible() from None
    snapshot = _ProfileMetadataSnapshot(
        tree,
        tuple(encoder.leaves),
        tuple(encoder.table),
        limits or (encoder.nodes, encoder.bytes, encoder.depth),
    )
    snapshot.require_integrity()
    return snapshot
