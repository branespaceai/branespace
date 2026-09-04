from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.extensions.domain_records import (
    MAX_ACTIVATED_DOMAIN_RECORD_TYPES,
    MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES,
    domain_record_declaration_digest,
    domain_record_declaration_manifest_value,
    domain_record_presentation_manifest_value,
)
from branespace.kernel.domain.extensions.plugin_views import (
    MAX_ACTIVATED_PLUGIN_VIEW_TYPES,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.relevance_declarations import (
    activated_relevance_source_catalog_capacity_exceeded,
    activated_relevance_source_catalog_entry_value,
)


@dataclass(frozen=True, slots=True)
class ActivationDeclarationCatalogManifest:
    plugin_id: str
    manifest: PluginManifest
    manifest_digest: str
    runtime_artifact_revision: str | None
    activation_lifecycle_revision: int


def declaration_catalog_capacity_exceeded(
    manifests: Iterable[ActivationDeclarationCatalogManifest],
) -> bool:
    """Measure the exact proposed declaration catalogs against every bound."""

    record_types: list[dict[str, object]] = []
    relevance_sources: list[dict[str, object]] = []
    view_type_count = 0
    for item in manifests:
        manifest = item.manifest
        view_type_count += len(manifest.view_types)
        presentations_by_type = {
            declaration.record_type_id: tuple(
                presentation
                for presentation in manifest.domain_record_presentations
                if presentation.domain_record_type_id == declaration.record_type_id
            )
            for declaration in manifest.domain_record_types
        }
        for declaration in manifest.domain_record_types:
            record_types.append(
                {
                    "declaring_plugin_id": item.plugin_id,
                    "declaration_digest": domain_record_declaration_digest(
                        item.plugin_id,
                        declaration,
                    ),
                    **domain_record_declaration_manifest_value(declaration),
                    "presentations": [
                        domain_record_presentation_manifest_value(presentation)
                        for presentation in presentations_by_type[declaration.record_type_id]
                    ],
                }
            )
        if manifest.semantic_facets or manifest.domain_record_types:
            relevance_sources.append(
                activated_relevance_source_catalog_entry_value(
                    source_plugin_id=item.plugin_id,
                    source_plugin_version=manifest.version,
                    source_manifest_digest=item.manifest_digest,
                    source_runtime_artifact_revision=item.runtime_artifact_revision,
                    activation_lifecycle_revision=item.activation_lifecycle_revision,
                    semantic_facets=manifest.semantic_facets,
                    relevance_routes=manifest.relevance_routes,
                    authority=manifest.domain_record_authority,
                )
            )
    if (
        len(record_types) > MAX_ACTIVATED_DOMAIN_RECORD_TYPES
        or view_type_count > MAX_ACTIVATED_PLUGIN_VIEW_TYPES
    ):
        return True
    encoded_record_catalog = json.dumps(
        {"schema_version": 1, "record_types": record_types},
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return (
        len(encoded_record_catalog) > MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES
        or activated_relevance_source_catalog_capacity_exceeded(relevance_sources)
    )


__all__ = (
    "ActivationDeclarationCatalogManifest",
    "declaration_catalog_capacity_exceeded",
)
