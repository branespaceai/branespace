"""Exact child-model authority derivation for one bound sequential Memory pair."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from branespace.app.services.agents.tools.preparation.changes import (
    ProfilePreparationChangeTracker,
)
from branespace.app.services.extensions.runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadingResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
)
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory.operation_contracts.dtos import MemoryScopeProfile
from branespace.app.services.memory.operation_coordination.plans.currentness import (
    _capture_memory_provider_runtime_currentness,
    _capture_memory_retention_inference_currentness,
    _revalidate_memory_provider_runtime_currentness,
    _revalidate_memory_retention_inference_currentness,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    _observe_contract_identity,
    _recall_contract_identity,
)
from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
    _exact_activation,
    _memory_model_selector,
    _resolve_memory_retention_dependency_from_settings,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _MemorySourceEvidence,
    _resolve_memory_provider_prebinding_runtime_evidence,
    _source_evidence,
)
from branespace.app.services.models.embedding.bindings import (
    _resolve_compatible_profile_scoped_model_embedding_operation_binding,
    _resolve_profile_scoped_model_embedding_operation_binding,
    _revalidate_profile_scoped_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)


class SequentialMemoryChildAuthorityUnavailable(RuntimeError):
    """Raised when exact bound-Memory child authority cannot be derived."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialMemoryChildAuthorityRequirement:
    kind: str
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str
    authority_scope: Mapping[str, Any]
    authority_scope_digest: str
    provider_id: str
    provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None


@dataclass(frozen=True, slots=True, repr=False)
class PreparedSequentialMemoryChildAuthority:
    memory_plugin_id: str
    requirements: tuple[PreparedSequentialMemoryChildAuthorityRequirement, ...]


def _captured_memory_child_requirements(*, memory_plugin_id, recall, observe):
    """Copy complete admitted child targets for initial capture, never authority.

    Legacy plans without both targets retain ordinary configured derivation.
    The capture owner still validates the live pair and its exact canonical
    child grants. Grant review must construct its independent currentness owner.
    """
    from branespace.app.services.memory.operation_coordination.plans.models import (
        PreparedMemoryObservePlan,
        PreparedMemoryRecallPlan,
    )

    if (
        type(recall) is not PreparedMemoryRecallPlan
        or type(observe) is not PreparedMemoryObservePlan
    ):
        raise SequentialMemoryChildAuthorityUnavailable("Memory child plans are unavailable.")
    recall.__post_init__()
    observe.__post_init__()
    if len(recall.participants) != 1 or len(observe.participants) != 1:
        raise SequentialMemoryChildAuthorityUnavailable("Memory child plans are unavailable.")
    dependency = observe.participants[0].selection.dependency
    retention = dependency.retention_inference
    embedding = (
        dependency.document_embedding or recall.participants[0].selection.dependency.query_embedding
    )
    if retention is None or embedding is None:
        return None
    requirements = (_retention_requirement(retention), _embedding_requirement(embedding))
    if any(child.caller_plugin_id != memory_plugin_id for child in requirements):
        raise SequentialMemoryChildAuthorityUnavailable("Memory child caller changed.")
    return PreparedSequentialMemoryChildAuthority(memory_plugin_id, requirements)


def prepare_sequential_memory_child_authority(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    memory_plugin_id: str,
    memory_recall_provider_id: str,
    memory_observe_provider_id: str,
    memory_scope_id: str,
) -> PreparedSequentialMemoryChildAuthority:
    """Derive exact current child scopes without creating a semantic operation pin."""

    return _prepare_child_authority(
        app_home=app_home,
        source_roots=source_roots,
        runtime_snapshot=runtime_snapshot,
        memory_plugin_id=memory_plugin_id,
        memory_recall_provider_id=memory_recall_provider_id,
        memory_observe_provider_id=memory_observe_provider_id,
        memory_scope_id=memory_scope_id,
    )


def _prepare_sequential_memory_child_authority_currentness(*, preset_id, **inputs):
    """Observe child metadata before a writer; retain only exact host-side checks."""
    publication = inputs["runtime_snapshot"]._publication_metadata
    if publication is None:
        raise SequentialMemoryChildAuthorityUnavailable(
            "Memory runtime publication is unavailable."
        )
    provider = publication.storage_provider
    tracker = ProfilePreparationChangeTracker(inputs["app_home"], storage_provider=provider)
    try:
        cursor = tracker.acquire_snapshot()
        prepared = _prepare_child_authority(
            **inputs, _retained=(tracker, cursor, preset_id, provider)
        )
        prepared.require_current(prepared.authority)
        return prepared
    except BaseException:
        tracker.close()
        raise


def _prepare_child_authority(
    *,
    app_home,
    source_roots,
    runtime_snapshot,
    memory_plugin_id,
    memory_recall_provider_id,
    memory_observe_provider_id,
    memory_scope_id,
    _retained=None,
    _operation_embedding=None,
):

    try:
        if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
            raise ValueError
        MemoryScopeProfile(memory_scope_id)
        memory_activation = _exact_activation(runtime_snapshot, memory_plugin_id)
        publication = _capture_published_runtime_participant(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            selected_plugin_ids=(memory_plugin_id,),
        )
        if _retained is not None and publication is None:
            # A retained observation must never fall back to plugin work in a writer.
            raise ValueError

        def require_memory_current() -> None:
            if publication is not None:
                publication._require_current(
                    runtime_snapshot=runtime_snapshot,
                    home=app_home,
                    plugin_source_roots=source_roots,
                )

        source = _source_evidence(
            home=app_home,
            source_roots=source_roots,
            _source_discovery=None if publication is None else publication._source_discovery(),
        )
        recall = _resolve_memory_provider_prebinding_runtime_evidence(
            runtime_snapshot=runtime_snapshot,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
            provider_id=memory_recall_provider_id,
            source=source,
        )
        observe = _resolve_memory_provider_prebinding_runtime_evidence(
            runtime_snapshot=runtime_snapshot,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
            provider_id=memory_observe_provider_id,
            source=source,
        )
        if (
            recall.provider.provider_plugin_id != memory_plugin_id
            or observe.provider.provider_plugin_id != memory_plugin_id
            or recall.provider_activation != memory_activation
            or observe.provider_activation != memory_activation
            or not runtime_snapshot.active_capabilities.plugin_requires(
                memory_plugin_id,
                MODEL_EMBED_CAPABILITY_NAME,
            )
        ):
            raise ValueError

        retention_references = None
        if _retained is not None:
            retention_selector = _memory_model_selector(
                home=app_home,
                source_roots=source_roots,
                memory_activation=memory_activation,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                runtime_snapshot=runtime_snapshot,
            )
            retention_references = _retention_references(
                runtime_snapshot, retention_selector.provider_id
            )
            embedding_selector = _memory_model_selector(
                home=app_home,
                source_roots=source_roots,
                memory_activation=memory_activation,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                runtime_snapshot=runtime_snapshot,
            )
            selected_plugins = {
                memory_plugin_id,
                recall.provider_contract.steward_plugin_id,
                observe.provider_contract.steward_plugin_id,
            }
            for sidecar in runtime_snapshot.provider_contract_sidecars:
                if sidecar.provider_id in {
                    retention_selector.provider_id,
                    embedding_selector.provider_id,
                }:
                    selected_plugins.update((sidecar.provider_plugin_id, sidecar.steward_plugin_id))
            records = tuple(
                record for record in source.records if record.manifest.id in selected_plugins
            )
            selected_source = _MemorySourceEvidence(
                app_home=source.app_home,
                records=records,
                catalog=DeclaredCapabilityContractCatalog.from_source_records(records),
            )
            routes = tuple(
                _capture_memory_provider_runtime_currentness(
                    home=app_home,
                    plugin_source_roots=source_roots,
                    runtime_snapshot=runtime_snapshot,
                    source=selected_source,
                    evidence=evidence,
                )
                for evidence in (recall, observe)
            )
        retention = _resolve_memory_retention_dependency_from_settings(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            memory_observe_provider_id=memory_observe_provider_id,
        )
        if retention is None or retention.caller_activation != memory_activation:
            raise ValueError
        if _retained is not None:
            if retention.provider.provider_id != retention_selector.provider_id:
                raise ValueError
            _require_retention_references(
                runtime_snapshot, retention.provider.provider_id, retention_references
            )

        if _retained is None:
            embedding_selector = _memory_model_selector(
                home=app_home,
                source_roots=source_roots,
                memory_activation=memory_activation,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                runtime_snapshot=runtime_snapshot,
            )
        binding_inputs = dict(
            home=app_home,
            plugin_source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            caller_plugin_id=memory_plugin_id,
            provider_id=embedding_selector.provider_id,
            model_id=embedding_selector.model_id,
        )
        if publication is None:
            embedding_binding = resolve_model_embedding_operation_binding(**binding_inputs)
        else:
            embedding_binding, embedding_currentness = (
                _resolve_profile_scoped_model_embedding_operation_binding(
                    **binding_inputs,
                    host_revalidate=require_memory_current,
                )
            )
        if _operation_embedding is not None:
            if _retained is None or type(_operation_embedding) not in (
                MemoryDocumentEmbeddingDependency,
                MemoryQueryEmbeddingDependency,
            ):
                raise ValueError
            expected = _operation_embedding.binding
            if (
                expected.caller_plugin_id,
                expected.provider_id,
                expected.provider_plugin_id,
                expected.model_id,
            ) != (
                embedding_binding.caller_plugin_id,
                embedding_binding.provider_id,
                embedding_binding.provider_plugin_id,
                embedding_binding.model_id,
            ):
                raise ValueError
            if embedding_binding.vector_space_digest != expected.vector_space_digest:
                # Active Memory keeps its proven stored vector space across a
                # compatible provider release. Review must use that same space
                # with current executable provenance, not invent a new target.
                embedding_binding, embedding_currentness = (
                    _resolve_compatible_profile_scoped_model_embedding_operation_binding(
                        plugin_source_roots=source_roots,
                        runtime_snapshot=runtime_snapshot,
                        binding=embedding_binding,
                        seal=embedding_currentness,
                        expected_vector_space_digest=expected.vector_space_digest,
                    )
                )
        embedding = MemoryDocumentEmbeddingDependency(embedding_binding)
        if _operation_embedding is not None and _embedding_requirement(
            embedding
        ) != _embedding_requirement(_operation_embedding):
            raise ValueError
        requirements = (
            _retention_requirement(retention),
            _embedding_requirement(embedding),
        )
        require_memory_current()
        authority = PreparedSequentialMemoryChildAuthority(
            memory_plugin_id=memory_plugin_id,
            requirements=requirements,
        )
        if _retained is None:
            return authority
        tracker, cursor, preset_id, provider = _retained
        if selected_plugins != {
            memory_plugin_id,
            recall.provider_contract.steward_plugin_id,
            observe.provider_contract.steward_plugin_id,
            retention.provider.provider_plugin_id,
            retention.provider_contract.steward_plugin_id,
            embedding_binding.provider_plugin_id,
            embedding_currentness._route._static.sidecar.steward_plugin_id,
        }:
            raise ValueError
        retention_currentness = _capture_memory_retention_inference_currentness(
            runtime_snapshot=runtime_snapshot,
            provider_currentness=routes[1],
            owner_activation=memory_activation,
            dependency=retention,
        )
        return _PreparedMemoryChildCurrentness(
            authority,
            runtime_snapshot,
            source_roots,
            memory_activation,
            routes,
            retention,
            retention_currentness,
            retention_references,
            embedding,
            embedding_currentness,
            tracker,
            cursor,
            _child_dependency_keys(provider, preset_id, selected_plugins, requirements),
        )
    except SequentialMemoryChildAuthorityUnavailable:
        raise
    except Exception:
        raise SequentialMemoryChildAuthorityUnavailable(
            "sequential bound-Memory child authority is unavailable."
        ) from None


@dataclass(slots=True, repr=False)
class _PreparedMemoryChildCurrentness:
    """One review's metadata and seals; no permission or Memory operation custody."""

    authority: PreparedSequentialMemoryChildAuthority
    runtime: object
    roots: tuple[Path, ...]
    activation: object
    routes: tuple
    retention: MemoryRetentionInferenceDependency
    retention_currentness: object
    retention_references: tuple
    embedding: MemoryDocumentEmbeddingDependency
    embedding_currentness: object
    tracker: ProfilePreparationChangeTracker
    cursor: object
    dependencies: frozenset
    closed: bool = False

    def require_current(self, authority, *, storage_session=None, transaction_scope=None):
        try:
            if self.closed or authority is not self.authority:
                raise ValueError
            if storage_session is None:
                publication = self.runtime._publication_metadata
                with (
                    publication.storage_provider.phase_session(
                        readonly=True,
                        expected_history=publication.history,
                    ) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    self.require_current(authority, storage_session=session)
                cleanup = getattr(session, "_fact_cleanup_receipt", None)
                if cleanup is None or cleanup.confirmed is not True:
                    raise ValueError
                return
            if storage_session.preparation_changes.read(
                cursor=self.cursor,
                scope=transaction_scope,
            ).affects(self.dependencies):
                raise ValueError
            publications = (
                *(route._published[0] for route in self.routes),
                self.embedding_currentness._route._publication,
            )
            with observe_runtime_publications(
                publications,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            ) as observation:
                self._require_routes(authority, observation)
        except Exception:
            raise SequentialMemoryChildAuthorityUnavailable(
                "sequential bound-Memory child authority is unavailable."
            ) from None

    def _require_routes(self, authority, observation):
        for route in self.routes:
            _revalidate_memory_provider_runtime_currentness(
                runtime_snapshot=self.runtime,
                currentness=route,
                runtime_observation=observation,
            )
        _require_retention_references(
            self.runtime, self.retention.provider.provider_id, self.retention_references
        )
        _revalidate_memory_retention_inference_currentness(
            runtime_snapshot=self.runtime,
            provider_currentness=self.routes[1],
            owner_activation=self.activation,
            dependency=self.retention,
            currentness=self.retention_currentness,
            runtime_observation=observation,
        )
        _revalidate_profile_scoped_model_embedding_operation_binding(
            plugin_source_roots=self.roots,
            runtime_snapshot=self.runtime,
            seal=self.embedding_currentness,
            runtime_observation=observation,
        )
        if authority != PreparedSequentialMemoryChildAuthority(
            self.activation.plugin_id,
            (_retention_requirement(self.retention), _embedding_requirement(self.embedding)),
        ):
            raise ValueError

    def close(self):
        if not self.closed:
            self.closed = True
            self.tracker.close()


def _retention_references(runtime, provider_id):
    """Capture exact retention references before any metadata callback can replace them."""
    groups = []
    for entries, expected_type, callable_field in (
        (runtime.provider_handlers, ProviderHandlerReference, "handler"),
        (
            runtime.model_provider_option_resolvers,
            ModelProviderOptionsResolverReference,
            "resolver",
        ),
        (runtime.model_inference_authorities, ModelInferenceProviderAuthorityDescriptor, None),
    ):
        selected = tuple(item for item in entries if item.provider_id == provider_id)
        if len(selected) > 1 or any(type(item) is not expected_type for item in selected):
            raise ValueError
        groups.append(
            tuple(
                (
                    item,
                    replace(item),
                    None
                    if callable_field is None
                    else object.__getattribute__(item, callable_field),
                )
                for item in selected
            )
        )
    return tuple(groups)


def _require_retention_references(runtime, provider_id, expected):
    current = _retention_references(runtime, provider_id)
    for actual_group, expected_group in zip(current, expected, strict=True):
        if len(actual_group) != len(expected_group):
            raise ValueError
        for actual, previous in zip(actual_group, expected_group, strict=True):
            if (
                actual[0] is not previous[0]
                or actual[1] != previous[1]
                or actual[2] is not previous[2]
            ):
                raise ValueError


def _child_dependency_keys(provider, preset_id, plugin_ids, requirements):
    dependencies = {("profile", preset_id), *(("plugin", item) for item in plugin_ids)}
    connection_types = {item.connection_type_id for item in requirements} - {None}
    with provider.session(readonly=True) as session, session.read_snapshot():
        store = session.connections
        for connection_type in connection_types:
            dependencies.add(("connection_type", connection_type))
            selected = store.get_global_default(connection_type)
            if selected is not None:
                record = store.get(selected.connection_id)
                if record is None:
                    raise ValueError
                dependencies.add(("connection", record.connection_id))
                dependencies.add(("plugin", record.declaring_plugin_id))
    return frozenset(dependencies)


def _retention_requirement(
    dependency: MemoryRetentionInferenceDependency,
) -> PreparedSequentialMemoryChildAuthorityRequirement:
    scope = ModelInferenceAuthorityScope.from_payload(dependency.authority_scope.payload)
    provider = scope.payload["provider"]
    model = scope.payload["model"]
    return PreparedSequentialMemoryChildAuthorityRequirement(
        kind="memory_retention",
        caller_plugin_id=dependency.caller_activation.plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=dependency.provider.risk_class,
        authority_scope_schema_id=scope.schema_id,
        authority_scope=scope.payload,
        authority_scope_digest=scope.digest,
        provider_id=provider["provider_id"],
        provider_plugin_id=provider["provider_plugin_id"],
        model_id=model["model_id"],
        provider_class=provider["provider_class"],
        data_egress_class=scope.payload["data_egress"]["class"],
        connection_type_id=scope.payload["connection"]["connection_type_id"],
    )


def _embedding_requirement(
    dependency: MemoryDocumentEmbeddingDependency | MemoryQueryEmbeddingDependency,
) -> PreparedSequentialMemoryChildAuthorityRequirement:
    scope = ModelEmbeddingAuthorityScope.from_payload(dependency.authority_scope.payload)
    binding = dependency.binding
    return PreparedSequentialMemoryChildAuthorityRequirement(
        kind="memory_embedding",
        caller_plugin_id=binding.caller_plugin_id,
        capability_name=MODEL_EMBED_CAPABILITY_NAME,
        risk_class=RiskClass(binding.risk_class),
        authority_scope_schema_id=scope.schema_id,
        authority_scope=scope.payload,
        authority_scope_digest=scope.digest,
        provider_id=binding.provider_id,
        provider_plugin_id=binding.provider_plugin_id,
        model_id=binding.model_id,
        provider_class=binding.provider_class,
        data_egress_class=binding.data_egress_class,
        connection_type_id=binding.connection_type_id,
    )


__all__ = (
    "PreparedSequentialMemoryChildAuthority",
    "PreparedSequentialMemoryChildAuthorityRequirement",
    "SequentialMemoryChildAuthorityUnavailable",
    "prepare_sequential_memory_child_authority",
)
