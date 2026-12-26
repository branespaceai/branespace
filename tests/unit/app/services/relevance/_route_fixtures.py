from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import TestCase

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.runtime.facets import (
    relevance_authority_local_readiness_facets as readiness_facet_module,
)
from branespace.app.services.extensions.runtime.facets import (
    relevance_provider_facets as facet_module,
)
from branespace.app.services.extensions.runtime.facets.relevance_authority_local_readiness_facets import (
    RelevanceAuthorityLocalReadinessRuntimeFacet,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeFacet,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.app.services.relevance.sources.routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteDeclaration,
    RelevanceRouteKind,
    SemanticFacetDeclaration,
    SemanticMaterialKind,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

SOURCE_MANIFEST_DIGEST = "sha256:" + "1" * 64
SOURCE_RUNTIME_REVISION = "sha256:" + "2" * 64
PROVIDER_ARTIFACT_DIGEST = "sha256:" + "4" * 64
VECTOR_SPACE_DIGEST = "sha256:" + "a" * 64


def source(
    *,
    authority: DomainRecordAuthorityDeclaration | None = ...,
    semantic_facets: tuple[SemanticFacetDeclaration, ...] | None = None,
    routes: tuple[RelevanceRouteDeclaration, ...] | None = None,
) -> ActivatedRelevanceSource:
    selected_authority = authority_declaration() if authority is ... else authority
    return ActivatedRelevanceSource(
        source_plugin_id="example.records",
        source_plugin_version="1.2.3",
        source_manifest_digest=SOURCE_MANIFEST_DIGEST,
        source_runtime_artifact_revision=SOURCE_RUNTIME_REVISION,
        activation_lifecycle_revision=7,
        semantic_facets=facets() if semantic_facets is None else semantic_facets,
        relevance_routes=routes_for_source() if routes is None else routes,
        authority=selected_authority,
    )


def facets() -> tuple[SemanticFacetDeclaration, ...]:
    return (
        SemanticFacetDeclaration(
            facet_id="example.record.text",
            stable_brane_type="example.record",
            version_brane_type="example.record.version",
            has_version_relation_type="example.record.has_version",
            material_kind=SemanticMaterialKind.TEXT,
            material_selector="/semantic_text",
            representation_recipe_id="example.record.plain_text.v1",
            presentable_source_relation_type="example.record.presented_by",
        ),
    )


def routes_for_source(
    *,
    query_mode: RelevanceQueryMode = RelevanceQueryMode.AUTHORITY_QUERY,
) -> tuple[RelevanceRouteDeclaration, ...]:
    return (
        route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),
        route(
            "remote",
            RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
            provider_id="example.relevance",
            connection_type_id="example.database",
            query_mode=query_mode,
        ),
    )


def route(
    authority_mode_id: str,
    kind: RelevanceRouteKind,
    *,
    provider_id: str | None = None,
    connection_type_id: str | None = None,
    query_mode: RelevanceQueryMode | None = None,
) -> RelevanceRouteDeclaration:
    return RelevanceRouteDeclaration(
        authority_mode_id=authority_mode_id,
        kind=kind,
        provider_id=provider_id,
        connection_type_id=connection_type_id,
        query_mode=query_mode,
    )


def authority_declaration(
    *,
    external_record_provider_id: str = "example.records.external",
) -> DomainRecordAuthorityDeclaration:
    return DomainRecordAuthorityDeclaration(
        selector_setting="/storage_mode",
        default_mode="local",
        modes=(
            DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            DomainRecordAuthorityModeDeclaration(
                id="remote",
                kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                provider_id=external_record_provider_id,
                connection_type_id="example.database",
            ),
        ),
    )


def plugin_local_authority() -> DomainRecordAuthorityDeclaration:
    return DomainRecordAuthorityDeclaration(
        selector_setting="/storage_mode",
        default_mode="local",
        modes=(
            DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                provider_id="example.records.local",
            ),
        ),
    )


def plugin_local_routes() -> tuple[RelevanceRouteDeclaration, ...]:
    return (
        route(
            "local",
            RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
            provider_id="example.relevance",
            query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
        ),
    )


def selected(
    authority: DomainRecordAuthorityDeclaration,
    mode_id: str,
    settings_revision: str | None,
) -> ResolvedDomainRecordAuthority:
    mode = authority.mode(mode_id)
    assert mode is not None
    return ResolvedDomainRecordAuthority(
        mode=mode,
        settings_revision=settings_revision,
    )


def selection(
    *,
    provider_id: str = "example.relevance",
    query_mode: RelevanceQueryMode = RelevanceQueryMode.HOST_VECTOR,
    destination_id: str | None = None,
    data_egress_class: str = "external_provider",
    vector_space_digest: str | None = ...,
) -> RelevanceProviderSelection:
    selected_vector_space = (
        VECTOR_SPACE_DIGEST
        if vector_space_digest is ... and query_mode is RelevanceQueryMode.HOST_VECTOR
        else None
        if vector_space_digest is ...
        else vector_space_digest
    )
    return RelevanceProviderSelection(
        provider_id=provider_id,
        query_mode=query_mode,
        destination_id=provider_id if destination_id is None else destination_id,
        data_egress_class=data_egress_class,
        vector_space_digest=selected_vector_space,
    )


def runtime_support(
    *,
    provider_class: str = "local_runtime",
    authority_kind: str = "external_provider",
    route_kind: RelevanceRouteKind = RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
    query_mode: RelevanceQueryMode = RelevanceQueryMode.AUTHORITY_QUERY,
    provider_id: str = "example.relevance",
    connection_type_id: str | None | object = ...,
    vector_space_digest: str | None = None,
    data_egress_class: str | None = None,
) -> RelevanceProviderRouteSupport:
    selected_connection_type_id = (
        "example.database"
        if connection_type_id is ... and authority_kind == "external_provider"
        else None
        if connection_type_id is ...
        else connection_type_id
    )
    return RelevanceProviderRouteSupport(
        provider_class=provider_class,
        authority_kind=authority_kind,
        route_kind=route_kind,
        query_mode=query_mode,
        connection_type_id=selected_connection_type_id,
        destination_id=provider_id,
        data_egress_class=(
            data_egress_class
            or ("external_provider" if authority_kind == "external_provider" else "local_process")
        ),
        host_vector_space_digests=(() if vector_space_digest is None else (vector_space_digest,)),
    )


def _provider_handler(request: object, context: object) -> None:
    del request, context


def mount_for_test(test: TestCase, **options) -> MountedPluginRuntime:
    mounted = mounted_runtime(**options)
    test.addCleanup(lambda: asyncio.run(mounted.stop()))
    return mounted


def mounted_runtime(
    *,
    provider_id: str = "example.relevance",
    provider_plugin_id: str = "example.records",
    provider_plugin_version: str = "1.2.3",
    provider_manifest_digest: str = SOURCE_MANIFEST_DIGEST,
    provider_runtime_revision: str = SOURCE_RUNTIME_REVISION,
    provider_artifact_digest: str = PROVIDER_ARTIFACT_DIGEST,
    connection_type_id: str = "example.database",
    supports: tuple[RelevanceProviderRouteSupport, ...] | None = None,
    handler: Callable[[object, object], Any] = _provider_handler,
    readiness_handler: Callable[[object, object], Any] | None = None,
    readiness_corpus_id: str = "example.records.corpus",
    app_home: Path = Path("/tmp/branespace-relevance-route-tests"),
    source_roots: tuple[Path, ...] = (),
    storage_provider=None,
) -> MountedPluginRuntime:
    provider = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        risk_class="high",
    )
    handler = ProviderHandlerReference(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        handler=handler,
    )
    sidecar = ProviderContractSidecarResult(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        activated_manifest_digest=provider_manifest_digest,
        runtime_artifact_revision=provider_runtime_revision,
        steward_plugin_id=RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=RELEVANCE_QUERY_CONTRACT_ID,
        contract_digest=RELEVANCE_QUERY_CONTRACT_DIGEST,
    )
    runtime_supports = supports or (
        runtime_support(
            provider_id=provider_id,
            connection_type_id=connection_type_id,
        ),
    )
    facet = RelevanceProviderRuntimeFacet(
        provider=provider,
        provider_plugin_version=provider_plugin_version,
        activated_manifest_digest=provider_manifest_digest,
        runtime_artifact_revision=provider_runtime_revision,
        provider_artifact_digest=provider_artifact_digest,
        artifact_paths=("runtime.py",),
        contract_sidecar=sidecar,
        route_supports=runtime_supports,
        _guard=facet_module._RELEVANCE_PROVIDER_RUNTIME_FACET_GUARD,
    )
    readiness_facets = (
        ()
        if readiness_handler is None
        else tuple(
            RelevanceAuthorityLocalReadinessRuntimeFacet(
                provider_runtime_facet=facet,
                route_support=support,
                corpus_id=readiness_corpus_id,
                handler=readiness_handler,
                _guard=readiness_facet_module._READINESS_FACET_GUARD,
            )
            for support in facet.route_supports
            if support.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
        )
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(ActivePluginDescriptor(provider_plugin_id),),
        providers=(provider,),
    )
    registry.seal()
    load_result = PluginRuntimeLoadResult(
        plugin_id=provider_plugin_id,
        state=PluginRuntimeLoadState.LOADED,
        detail="runtime loaded",
        provider_ids=(provider_id,),
        provider_handler_ids=(provider_id,),
        provider_contract_sidecars=(sidecar,),
        _relevance_provider_runtime_facets=(facet,),
        _relevance_authority_local_readiness_runtime_facets=readiness_facets,
    )
    publication = None
    if storage_provider is not None:
        from branespace.app.services.extensions.runtime.loading.runtime_loading import (
            load_plugin_runtime_providers,
        )

        publication = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(),
            storage_provider=storage_provider,
            expected_history=storage_provider.expected_history,
        )._publication_metadata
    loading_result = PluginRuntimeLoadingResult(
        _publication_metadata=publication,
        plugin_results=(load_result,),
        active_capabilities=registry,
        activated_manifest_digests=(
            ActivatedPluginManifestDigest(
                plugin_id=provider_plugin_id,
                manifest_digest=provider_manifest_digest,
                runtime_artifact_revision=provider_runtime_revision,
            ),
        ),
        provider_handlers=(handler,),
        provider_contract_sidecars=(sidecar,),
        relevance_provider_runtime_facets=(facet,),
        relevance_authority_local_readiness_runtime_facets=readiness_facets,
    )
    return mount_plugin_runtime(
        home=app_home,
        loading_result=loading_result,
        source_roots=source_roots,
    )


def activated_record(
    *,
    authority: DomainRecordAuthorityDeclaration,
) -> ActivatedDomainRecordType:
    return ActivatedDomainRecordType(
        declaring_plugin_id="example.records",
        declaration_digest="sha256:" + "9" * 64,
        declaration=SimpleNamespace(record_type_id="example.record"),
        presentations=(),
        plugin_version="1.2.3",
        manifest_digest=SOURCE_MANIFEST_DIGEST,
        runtime_artifact_revision=SOURCE_RUNTIME_REVISION,
        authority=authority,
        authority_digest="sha256:" + "8" * 64,
    )
