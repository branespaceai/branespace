from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    resolve_activated_domain_record_type,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime

from .catalog import (
    RelevanceSourceCatalogUnavailable,
    resolve_current_activated_relevance_source,
)
from .routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
    RelevanceRouteNoLongerCurrent,
    RelevanceRouteResolution,
    RelevanceRouteUnavailable,
    SealedRelevanceRoute,
    resolve_relevance_route,
    revalidate_relevance_route,
)


def resolve_domain_record_relevance_route(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    activated: ActivatedDomainRecordType,
    storage_session,
    mounted_runtime: MountedPluginRuntime | None = None,
    provider_selection: RelevanceProviderSelection | None = None,
) -> RelevanceRouteResolution:
    current_record, source = _resolve_current_bindings(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        activated=activated,
        storage_session=storage_session,
    )
    selected = _resolve_selected_authority(
        app_home=app_home,
        current_record=current_record,
        source=source,
        storage_session=storage_session,
    )
    return resolve_relevance_route(
        source=source,
        selected_authority=selected,
        mounted_runtime=mounted_runtime,
        provider_selection=provider_selection,
    )


def revalidate_domain_record_relevance_route(
    sealed_route: SealedRelevanceRoute,
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    activated: ActivatedDomainRecordType,
    storage_session,
    mounted_runtime: MountedPluginRuntime | None = None,
) -> None:
    try:
        current_record, source = _resolve_current_bindings(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            activated=activated,
            storage_session=storage_session,
        )
        selected = _resolve_selected_authority(
            app_home=app_home,
            current_record=current_record,
            source=source,
            storage_session=storage_session,
        )
        revalidate_relevance_route(
            sealed_route,
            source=source,
            selected_authority=selected,
            mounted_runtime=mounted_runtime,
        )
    except RelevanceRouteNoLongerCurrent:
        raise
    except (
        DomainRecordAuthorityUnavailable,
        DomainRecordCatalogUnavailable,
        RelevanceRouteUnavailable,
        RelevanceSourceCatalogUnavailable,
        AttributeError,
        TypeError,
        ValueError,
    ) as exc:
        raise RelevanceRouteNoLongerCurrent(
            "The sealed relevance route is no longer current."
        ) from exc


def _resolve_current_bindings(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    activated: ActivatedDomainRecordType,
    storage_session,
) -> tuple[ActivatedDomainRecordType, ActivatedRelevanceSource]:
    if type(activated) is not ActivatedDomainRecordType:
        raise RelevanceRouteUnavailable(
            "The activated domain-record relevance source is unavailable."
        )
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    try:
        current_record = resolve_activated_domain_record_type(
            app_home=app_home,
            storage_session=storage_session,
            plugin_source_roots=source_roots,
            declaring_plugin_id=activated.declaring_plugin_id,
            record_type_id=activated.declaration.record_type_id,
            declaration_digest=activated.declaration_digest,
        )
    except (DomainRecordCatalogUnavailable, AttributeError, TypeError, ValueError) as exc:
        raise RelevanceRouteUnavailable(
            "The exact current activated domain-record declaration is unavailable."
        ) from exc
    if current_record != activated:
        raise RelevanceRouteUnavailable(
            "The activated domain-record declaration is no longer current."
        )
    if current_record.plugin_version is None or current_record.manifest_digest is None:
        raise RelevanceRouteUnavailable(
            "The activated domain-record release coordinate is unavailable."
        )
    try:
        source = resolve_current_activated_relevance_source(
            app_home=app_home,
            storage_session=storage_session,
            plugin_source_roots=source_roots,
            source_plugin_id=current_record.declaring_plugin_id,
            source_plugin_version=current_record.plugin_version,
            source_manifest_digest=current_record.manifest_digest,
            source_runtime_artifact_revision=current_record.runtime_artifact_revision,
        )
    except RelevanceSourceCatalogUnavailable as exc:
        raise RelevanceRouteUnavailable(
            "The exact current activated relevance declaration set is unavailable."
        ) from exc
    if (
        source.source_plugin_id != current_record.declaring_plugin_id
        or source.source_plugin_version != current_record.plugin_version
        or source.source_manifest_digest != current_record.manifest_digest
        or source.source_runtime_artifact_revision != current_record.runtime_artifact_revision
        or source.authority != current_record.authority
    ):
        raise RelevanceRouteUnavailable(
            "The activated relevance declarations do not belong to the record release."
        )
    return current_record, source


def _resolve_selected_authority(
    *,
    app_home: Path,
    current_record: ActivatedDomainRecordType,
    source: ActivatedRelevanceSource,
    storage_session,
) -> ResolvedDomainRecordAuthority | None:
    if not source.semantic_facets:
        return None
    try:
        return resolve_domain_record_authority(
            app_home=app_home,
            storage_session=storage_session,
            activated=current_record,
        )
    except DomainRecordAuthorityUnavailable as exc:
        raise RelevanceRouteUnavailable(
            "The domain-record relevance authority is unavailable."
        ) from exc


__all__ = (
    "resolve_domain_record_relevance_route",
    "revalidate_domain_record_relevance_route",
)
