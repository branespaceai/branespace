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
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_plugin_id,
)
from branespace.kernel.domain.substrate.events import Event

DOMAIN_RECORD_DECLARATION_DIGESTS_FIELD = "domain_record_declaration_digests"
VIEW_TYPE_DECLARATION_DIGESTS_FIELD = "view_type_declaration_digests"


class DeclarationIdentityHistoryError(ValueError):
    """Raised when activation declaration identity history cannot be proven."""


def activation_declaration_identity_payload(
    manifest: PluginManifest,
) -> dict[str, list[dict[str, str]]]:
    payload: dict[str, list[dict[str, str]]] = {}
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
    return payload


def activation_declaration_identity_drifted(
    *,
    events: Sequence[Event],
    manifest: PluginManifest,
) -> bool:
    proposed_plugin_id = validate_runtime_artifact_plugin_id(manifest.id)
    historical_records: dict[str, tuple[str, str]] = {}
    historical_views: dict[tuple[str, str], str] = {}
    for event in events:
        plugin_id = _event_plugin_id(event)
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
    return False


def _event_plugin_id(event: Event) -> str:
    try:
        return validate_runtime_artifact_plugin_id(event.payload["plugin_id"])
    except (KeyError, ValueError) as exc:
        raise DeclarationIdentityHistoryError(
            "Activation declaration identity history has no valid plugin identity."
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
