from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.extensions.domain_records import (
    MAX_DOMAIN_RECORD_TYPES,
    domain_record_declaration_digest,
    validate_domain_record_declaration_digest,
    validate_domain_record_declaration_identity,
)
from branespace.kernel.domain.extensions.plugin_views import (
    MAX_PLUGIN_VIEW_TYPES,
    validate_view_type_declaration_digest,
    validate_view_type_declaration_identity,
    view_type_declaration_digest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest, validate_lifecycle_version
from branespace.kernel.domain.extensions.relevance_declarations import (
    relevance_route_declaration_set_digest,
    semantic_facet_declaration_set_digest,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_plugin_id,
)
from branespace.kernel.domain.substrate.events import Event

DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD = "domain_record_declaration_digests"
VIEW_TYPE_DECLARATION_DIGESTS_FIELD = "view_type_declaration_digests"
SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD = "semantic_facet_declaration_set_digest"
RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD = "relevance_route_declaration_set_digest"


class DeclarationIdentityHistoryError(ValueError):
    """Raised when activation declaration identity history cannot be proven."""


def activation_declaration_identity_payload(
    manifest: PluginManifest,
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if manifest.domain_record_types:
        payload[DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD] = [
            {
                "record_type_id": declaration.record_type_id,
                "declaration_digest": domain_record_declaration_digest(
                    manifest.id,
                    declaration,
                ),
            }
            for declaration in manifest.domain_record_types
        ]
    if manifest.view_types:
        payload[VIEW_TYPE_DECLARATION_DIGESTS_FIELD] = [
            {
                "view_type_id": declaration.view_type_id,
                "declaration_digest": view_type_declaration_digest(
                    manifest.id,
                    declaration,
                ),
            }
            for declaration in manifest.view_types
        ]
    if manifest.semantic_facets:
        payload[SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD] = (
            semantic_facet_declaration_set_digest(
                manifest.id,
                manifest.semantic_facets,
            )
        )
        payload[RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD] = (
            relevance_route_declaration_set_digest(
                manifest.id,
                manifest.relevance_routes,
                semantic_facets=manifest.semantic_facets,
                domain_record_authority=manifest.domain_record_authority,
            )
        )
    return payload


def activation_declaration_identity_drifted(
    *,
    events: Sequence[Event],
    manifest: PluginManifest,
) -> bool:
    proposed_plugin_id = validate_runtime_artifact_plugin_id(manifest.id)
    historical_records: dict[str, tuple[str, str]] = {}
    historical_views: dict[tuple[str, str], str] = {}
    historical_relevance_sets: dict[
        tuple[str, str],
        tuple[str | None, str | None],
    ] = {}
    for event in events:
        plugin_id = _event_plugin_id(event)
        plugin_version = _event_plugin_version(event)
        relevance_set_identity = _event_relevance_set_identity(event)
        release_identity = (plugin_id, plugin_version)
        existing_relevance_set = historical_relevance_sets.setdefault(
            release_identity,
            relevance_set_identity,
        )
        if existing_relevance_set != relevance_set_identity:
            raise DeclarationIdentityHistoryError(
                "Relevance declaration-set identity history is ambiguous."
            )
        for record_type_id, digest in _parse_digest_entries(
            event.payload.get(DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD, ()),
            identity_field="record_type_id",
            maximum_items=MAX_DOMAIN_RECORD_TYPES,
            identity_validator=validate_domain_record_declaration_identity,
            digest_validator=validate_domain_record_declaration_digest,
        ):
            identity = (plugin_id, digest)
            existing = historical_records.setdefault(record_type_id, identity)
            if existing != identity:
                raise DeclarationIdentityHistoryError(
                    "Domain-record declaration identity history is ambiguous."
                )
        for view_type_id, digest in _parse_digest_entries(
            event.payload.get(VIEW_TYPE_DECLARATION_DIGESTS_FIELD, ()),
            identity_field="view_type_id",
            maximum_items=MAX_PLUGIN_VIEW_TYPES,
            identity_validator=validate_view_type_declaration_identity,
            digest_validator=validate_view_type_declaration_digest,
        ):
            identity = (plugin_id, view_type_id)
            existing = historical_views.setdefault(identity, digest)
            if existing != digest:
                raise DeclarationIdentityHistoryError(
                    "Plugin view declaration identity history is ambiguous."
                )

    for declaration in manifest.domain_record_types:
        digest = domain_record_declaration_digest(proposed_plugin_id, declaration)
        existing = historical_records.get(declaration.record_type_id)
        if existing is not None and existing != (proposed_plugin_id, digest):
            return True
    for declaration in manifest.view_types:
        digest = view_type_declaration_digest(proposed_plugin_id, declaration)
        existing = historical_views.get((proposed_plugin_id, declaration.view_type_id))
        if existing is not None and existing != digest:
            return True
    proposed_relevance_set = _manifest_relevance_set_identity(manifest)
    historical_relevance_set = historical_relevance_sets.get((proposed_plugin_id, manifest.version))
    return bool(
        historical_relevance_set is not None and historical_relevance_set != proposed_relevance_set
    )


def _event_plugin_id(event: Event) -> str:
    try:
        return validate_runtime_artifact_plugin_id(event.payload["plugin_id"])
    except (KeyError, ValueError) as exc:
        raise DeclarationIdentityHistoryError(
            "Activation declaration identity history has no valid plugin identity."
        ) from exc


def _event_plugin_version(event: Event) -> str:
    try:
        return validate_lifecycle_version(event.payload["version"])
    except (KeyError, ValueError) as exc:
        raise DeclarationIdentityHistoryError(
            "Activation declaration identity history has no valid plugin version."
        ) from exc


def _event_relevance_set_identity(
    event: Event,
) -> tuple[str | None, str | None]:
    has_facets = SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD in event.payload
    has_routes = RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD in event.payload
    if not has_facets and not has_routes:
        return None, None
    if not has_facets or not has_routes:
        raise DeclarationIdentityHistoryError(
            "Relevance declaration-set identity history is incomplete."
        )
    return (
        _declaration_set_digest(
            SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD,
            event.payload[SEMANTIC_FACET_DECLARATION_SET_DIGEST_FIELD],
        ),
        _declaration_set_digest(
            RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD,
            event.payload[RELEVANCE_ROUTE_DECLARATION_SET_DIGEST_FIELD],
        ),
    )


def _manifest_relevance_set_identity(
    manifest: PluginManifest,
) -> tuple[str | None, str | None]:
    if not manifest.semantic_facets:
        return None, None
    return (
        semantic_facet_declaration_set_digest(
            manifest.id,
            manifest.semantic_facets,
        ),
        relevance_route_declaration_set_digest(
            manifest.id,
            manifest.relevance_routes,
            semantic_facets=manifest.semantic_facets,
            domain_record_authority=manifest.domain_record_authority,
        ),
    )


def _declaration_set_digest(field_name: str, value: Any) -> str:
    try:
        return validate_domain_record_declaration_digest(value)
    except ValueError as exc:
        raise DeclarationIdentityHistoryError(
            f"{field_name} in activation identity history is invalid."
        ) from exc


def _parse_digest_entries(
    value: Any,
    *,
    identity_field: str,
    maximum_items: int,
    identity_validator,
    digest_validator,
) -> tuple[tuple[str, str], ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise DeclarationIdentityHistoryError(
            "Activation declaration identity history must be a list."
        )
    parsed: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if len(parsed) >= maximum_items or not isinstance(item, Mapping):
            raise DeclarationIdentityHistoryError(
                "Activation declaration identity history exceeds its bound."
            )
        if set(item) != {identity_field, "declaration_digest"}:
            raise DeclarationIdentityHistoryError(
                "Activation declaration identity history has unknown fields."
            )
        try:
            identity = identity_validator(item[identity_field])
            digest = digest_validator(item["declaration_digest"])
        except ValueError as exc:
            raise DeclarationIdentityHistoryError(
                "Activation declaration identity history is invalid."
            ) from exc
        if identity in seen:
            raise DeclarationIdentityHistoryError(
                "Activation declaration identity history has duplicate identities."
            )
        seen.add(identity)
        parsed.append((identity, digest))
    return tuple(parsed)
