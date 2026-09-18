from __future__ import annotations

import hashlib
import re
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID,
    RelevanceRouteDeclaration,
    RelevanceRouteKind,
)

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class RelevanceRouteUnavailable(RuntimeError):
    """Raised when the one declared effective relevance route is unavailable."""


class RelevanceRouteNoLongerCurrent(RelevanceRouteUnavailable):
    """Raised when current route facts no longer match an operation seal."""


def canonical_digest(value: dict[str, object]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def authority_mode_value(mode: DomainRecordAuthorityModeDeclaration) -> dict[str, str]:
    value = {"id": mode.id, "kind": mode.kind.value}
    if mode.kind in {
        DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
        DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
    }:
        assert mode.provider_id is not None
        value["provider_id"] = mode.provider_id
    if mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
        assert mode.connection_type_id is not None
        value["connection_type_id"] = mode.connection_type_id
    return value


def identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase dotted identifier.")
    return value


def version(field_name: str, value: object) -> str:
    if type(value) is not str or _VERSION_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must use numeric x.y.z format.")
    return value


def digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a sha256 digest.")
    return value


def optional_digest(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    return digest(field_name, value)


def optional_revision(field_name: str, value: object) -> str | None:
    if value is None:
        return None
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 255
    ):
        raise ValueError(f"{field_name} must be bounded unpadded text.")
    return value


def provider_value(provider: Any) -> dict[str, str | None]:
    """Encode one validated resolved-provider route for the operation digest."""

    return {
        "provider_id": provider.provider_id,
        "provider_plugin_id": provider.provider_plugin_id,
        "provider_class": provider.provider_class,
        "provider_plugin_version": provider.provider_plugin_version,
        "provider_manifest_digest": provider.provider_manifest_digest,
        "provider_runtime_artifact_revision": provider.provider_runtime_artifact_revision,
        "provider_runtime_artifact_digest": provider.provider_runtime_artifact_digest,
        "authority_kind": provider.authority_kind.value,
        "route_kind": provider.route_kind.value,
        "query_mode": provider.query_mode.value,
        "connection_type_id": provider.connection_type_id,
        "destination_id": provider.destination_id,
        "data_egress_class": provider.data_egress_class,
        "vector_space_digest": provider.vector_space_digest,
    }


def require_selected_authority_mode(
    *,
    source: Any,
    selected: Any,
) -> DomainRecordAuthorityModeDeclaration:
    if source.authority is None:
        implicit = DomainRecordAuthorityModeDeclaration(
            id=IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID,
            kind=DomainRecordAuthorityKind.CORE_LOCAL,
        )
        if selected.mode != implicit or selected.settings_revision is not None:
            raise RelevanceRouteUnavailable(
                "The selected relevance authority does not match the source declaration."
            )
        return implicit

    matches = tuple(mode for mode in source.authority.modes if mode.id == selected.mode.id)
    if len(matches) != 1 or matches[0] != selected.mode:
        raise RelevanceRouteUnavailable(
            "The selected relevance authority does not match the source declaration."
        )
    return matches[0]


def selected_route(
    routes: tuple[RelevanceRouteDeclaration, ...],
    authority_mode_id: str,
) -> RelevanceRouteDeclaration:
    matches = tuple(route for route in routes if route.authority_mode_id == authority_mode_id)
    if len(matches) != 1:
        raise RelevanceRouteUnavailable("The selected authority has no exact relevance route.")
    return matches[0]


def require_affine_route(
    *,
    authority_mode: DomainRecordAuthorityModeDeclaration,
    route: RelevanceRouteDeclaration,
) -> None:
    if authority_mode.kind is DomainRecordAuthorityKind.CORE_LOCAL:
        if route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
            raise RelevanceRouteUnavailable(
                "A local authority cannot use an authority-local provider route."
            )
        return
    if authority_mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER and (
        route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
    ):
        raise RelevanceRouteUnavailable(
            "An external authority cannot use a host-local projection route."
        )
    if route.kind is RelevanceRouteKind.NOT_PARTICIPATING:
        return
    if (
        authority_mode.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER
        and route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
    ):
        raise RelevanceRouteUnavailable(
            "Plugin-local authority-local relevance is unavailable until its dedicated "
            "database transaction context exists."
        )
    if route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION:
        return
    connection_matches = route.connection_type_id == authority_mode.connection_type_id
    if not connection_matches or route.provider_id == authority_mode.provider_id:
        raise RelevanceRouteUnavailable(
            "The authority-local relevance route does not match its authority mode."
        )
