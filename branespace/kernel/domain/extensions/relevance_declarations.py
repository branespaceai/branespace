from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    validate_domain_record_selector,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    domain_record_authority_manifest_value,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)

MAX_SEMANTIC_FACETS = 64
MAX_RELEVANCE_ROUTES = 8
MAX_ACTIVATED_RELEVANCE_SOURCES = 512
MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES = 4_194_304
MAX_ACTIVATION_LIFECYCLE_REVISION = SIGNED_64_MAX
IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID = "local"

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_VERSIONED_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\.v[1-9][0-9]*$")
_SEMANTIC_FACET_FIELDS = frozenset(
    {
        "facet_id",
        "stable_brane_type",
        "version_brane_type",
        "has_version_relation_type",
        "material_kind",
        "material_selector",
        "representation_recipe_id",
        "presentable_source_relation_type",
    }
)
_RELEVANCE_ROUTE_BASE_FIELDS = frozenset({"authority_mode_id", "kind"})
_AUTHORITY_LOCAL_ROUTE_REQUIRED_FIELDS = _RELEVANCE_ROUTE_BASE_FIELDS | frozenset(
    {"provider_id", "query_mode"}
)
_EXTERNAL_AUTHORITY_LOCAL_ROUTE_FIELDS = _AUTHORITY_LOCAL_ROUTE_REQUIRED_FIELDS | frozenset(
    {"provider_id", "connection_type_id", "query_mode"}
)


class RelevanceDeclarationValidationError(ValueError):
    """Raised when inert relevance declarations are not closed and exact."""


class SemanticMaterialKind(StrEnum):
    TEXT = "text"
    RASTER_IMAGE = "raster_image"
    RASTER_REGION = "raster_region"


class RelevanceRouteKind(StrEnum):
    NOT_PARTICIPATING = "not_participating"
    HOST_LOCAL_PROJECTION = "host_local_projection"
    AUTHORITY_LOCAL_PROVIDER = "authority_local_provider"


class RelevanceQueryMode(StrEnum):
    HOST_VECTOR = "host_vector"
    AUTHORITY_QUERY = "authority_query"


@dataclass(frozen=True, slots=True)
class SemanticFacetDeclaration:
    facet_id: str
    stable_brane_type: str
    version_brane_type: str
    has_version_relation_type: str | None
    material_kind: SemanticMaterialKind
    material_selector: str
    representation_recipe_id: str
    presentable_source_relation_type: str

    def __post_init__(self) -> None:
        for field_name in (
            "facet_id",
            "stable_brane_type",
            "version_brane_type",
            "presentable_source_relation_type",
        ):
            object.__setattr__(
                self,
                field_name,
                _identifier(f"semantic_facets.{field_name}", getattr(self, field_name)),
            )
        if self.has_version_relation_type is not None:
            _identifier("semantic_facets.has_version_relation_type", self.has_version_relation_type)
        if (self.stable_brane_type == self.version_brane_type) != (
            self.has_version_relation_type is None
        ):
            raise RelevanceDeclarationValidationError(
                "immutable semantic facets use the same brane type and no version relation."
            )
        object.__setattr__(self, "material_kind", _material_kind(self.material_kind))
        object.__setattr__(
            self,
            "material_selector",
            _material_selector(self.material_selector),
        )
        object.__setattr__(
            self,
            "representation_recipe_id",
            _versioned_identifier(
                "semantic_facets.representation_recipe_id",
                self.representation_recipe_id,
            ),
        )


@dataclass(frozen=True, slots=True)
class RelevanceRouteDeclaration:
    authority_mode_id: str
    kind: RelevanceRouteKind
    provider_id: str | None = None
    connection_type_id: str | None = None
    query_mode: RelevanceQueryMode | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "authority_mode_id",
            _identifier("relevance_routes.authority_mode_id", self.authority_mode_id),
        )
        object.__setattr__(self, "kind", _route_kind(self.kind))
        if self.kind is not RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
            if (
                self.provider_id is not None
                or self.connection_type_id is not None
                or self.query_mode is not None
            ):
                raise RelevanceDeclarationValidationError(
                    "only authority_local_provider relevance routes may declare provider, "
                    "connection, or query-mode fields."
                )
            return
        if self.provider_id is None or self.query_mode is None:
            raise RelevanceDeclarationValidationError(
                "authority_local_provider relevance routes require provider_id and query_mode."
            )
        object.__setattr__(
            self,
            "provider_id",
            _identifier("relevance_routes.provider_id", self.provider_id),
        )
        if self.connection_type_id is not None:
            object.__setattr__(
                self,
                "connection_type_id",
                _identifier("relevance_routes.connection_type_id", self.connection_type_id),
            )
        object.__setattr__(self, "query_mode", _query_mode(self.query_mode))


def parse_semantic_facet_declarations(
    value: Any,
    *,
    brane_types: Sequence[str],
    relation_types: Sequence[str],
) -> tuple[SemanticFacetDeclaration, ...]:
    items = _bounded_sequence(
        "semantic_facets",
        value,
        maximum_items=MAX_SEMANTIC_FACETS,
    )
    declarations = tuple(_parse_semantic_facet(item) for item in items)
    _reject_duplicates(
        "semantic_facets facet_id",
        tuple(declaration.facet_id for declaration in declarations),
    )

    declared_brane_types = set(brane_types)
    declared_relation_types = set(relation_types)
    for declaration in declarations:
        if not {
            declaration.stable_brane_type,
            declaration.version_brane_type,
        }.issubset(declared_brane_types):
            raise RelevanceDeclarationValidationError(
                "semantic_facets brane roles must also appear in brane_types."
            )
        if not {
            declaration.has_version_relation_type,
            declaration.presentable_source_relation_type,
        }.difference({None}).issubset(declared_relation_types):
            raise RelevanceDeclarationValidationError(
                "semantic_facets relation roles must also appear in relation_types."
            )
    return declarations


def parse_relevance_route_declarations(
    value: Any,
    *,
    plugin_id: str,
    semantic_facets: tuple[SemanticFacetDeclaration, ...],
    domain_record_authority: DomainRecordAuthorityDeclaration | None,
    capabilities: Any,
    provider_runtime_artifacts: Sequence[Any],
) -> tuple[RelevanceRouteDeclaration, ...]:
    items = _bounded_sequence(
        "relevance_routes",
        value,
        maximum_items=MAX_RELEVANCE_ROUTES,
    )
    routes = tuple(_parse_relevance_route(item) for item in items)
    _reject_duplicates(
        "relevance_routes authority_mode_id",
        tuple(route.authority_mode_id for route in routes),
    )

    if not semantic_facets and not routes:
        return ()
    if not semantic_facets:
        raise RelevanceDeclarationValidationError(
            "relevance_routes require same-manifest semantic_facets."
        )
    if not routes:
        raise RelevanceDeclarationValidationError(
            "semantic_facets require exhaustive same-manifest relevance_routes."
        )
    _validate_route_set(
        routes,
        authority_modes=_authority_modes(domain_record_authority),
    )
    _validate_authority_local_provider_claims(
        plugin_id=plugin_id,
        routes=routes,
        capabilities=capabilities,
        provider_runtime_artifacts=provider_runtime_artifacts,
    )
    return routes


def semantic_facet_manifest_value(declaration: SemanticFacetDeclaration) -> dict[str, Any]:
    if type(declaration) is not SemanticFacetDeclaration:
        raise RelevanceDeclarationValidationError("declaration must be a SemanticFacetDeclaration.")
    return {
        "facet_id": declaration.facet_id,
        "stable_brane_type": declaration.stable_brane_type,
        "version_brane_type": declaration.version_brane_type,
        "has_version_relation_type": declaration.has_version_relation_type,
        "material_kind": declaration.material_kind.value,
        "material_selector": declaration.material_selector,
        "representation_recipe_id": declaration.representation_recipe_id,
        "presentable_source_relation_type": declaration.presentable_source_relation_type,
    }


def relevance_route_manifest_value(declaration: RelevanceRouteDeclaration) -> dict[str, Any]:
    if type(declaration) is not RelevanceRouteDeclaration:
        raise RelevanceDeclarationValidationError(
            "declaration must be a RelevanceRouteDeclaration."
        )
    value: dict[str, Any] = {
        "authority_mode_id": declaration.authority_mode_id,
        "kind": declaration.kind.value,
    }
    if declaration.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
        value["provider_id"] = declaration.provider_id
        value["query_mode"] = declaration.query_mode.value if declaration.query_mode else None
        if declaration.connection_type_id is not None:
            value["connection_type_id"] = declaration.connection_type_id
    return value


def activated_relevance_source_catalog_entry_value(
    *,
    source_plugin_id: str,
    source_plugin_version: str,
    source_manifest_digest: str,
    source_runtime_artifact_revision: str | None,
    activation_lifecycle_revision: int,
    semantic_facets: tuple[SemanticFacetDeclaration, ...],
    relevance_routes: tuple[RelevanceRouteDeclaration, ...],
    authority: DomainRecordAuthorityDeclaration | None,
) -> dict[str, Any]:
    """Return the one canonical relevance-catalog source projection.

    Activation preflight uses ``MAX_ACTIVATION_LIFECYCLE_REVISION`` for a new
    success event because its SQLite-assigned sequence does not exist yet.  Any
    real signed-64 sequence therefore encodes to no more bytes than the admitted
    projection.
    """

    source_plugin_id = _identifier("source_plugin_id", source_plugin_id)
    if (
        type(source_plugin_version) is not str
        or source_plugin_version != source_plugin_version.strip()
        or not source_plugin_version
    ):
        raise RelevanceDeclarationValidationError(
            "source_plugin_version must be a non-empty unpadded string."
        )
    _require_sha256_digest("source_manifest_digest", source_manifest_digest)
    if source_runtime_artifact_revision is not None:
        _require_sha256_digest(
            "source_runtime_artifact_revision",
            source_runtime_artifact_revision,
        )
    if (
        type(activation_lifecycle_revision) is not int
        or not 1 <= activation_lifecycle_revision <= MAX_ACTIVATION_LIFECYCLE_REVISION
    ):
        raise RelevanceDeclarationValidationError(
            "activation_lifecycle_revision must be a positive signed-64-bit integer."
        )
    if not isinstance(semantic_facets, tuple) or not all(
        type(item) is SemanticFacetDeclaration for item in semantic_facets
    ):
        raise RelevanceDeclarationValidationError(
            "semantic_facets must be a tuple of declarations."
        )
    if not isinstance(relevance_routes, tuple) or not all(
        type(item) is RelevanceRouteDeclaration for item in relevance_routes
    ):
        raise RelevanceDeclarationValidationError(
            "relevance_routes must be a tuple of declarations."
        )
    if bool(semantic_facets) != bool(relevance_routes):
        raise RelevanceDeclarationValidationError(
            "semantic facets and relevance routes must be declared together."
        )
    if authority is not None and type(authority) is not DomainRecordAuthorityDeclaration:
        raise RelevanceDeclarationValidationError(
            "authority must be absent or a DomainRecordAuthorityDeclaration."
        )

    semantic_facet_set_digest = None
    relevance_route_set_digest = None
    if semantic_facets:
        semantic_facet_set_digest = semantic_facet_declaration_set_digest(
            source_plugin_id,
            semantic_facets,
        )
        relevance_route_set_digest = relevance_route_declaration_set_digest(
            source_plugin_id,
            relevance_routes,
            semantic_facets=semantic_facets,
            domain_record_authority=authority,
        )
    return {
        "source_plugin_id": source_plugin_id,
        "source_plugin_version": source_plugin_version,
        "source_manifest_digest": source_manifest_digest,
        "source_runtime_artifact_revision": source_runtime_artifact_revision,
        "activation_lifecycle_revision": activation_lifecycle_revision,
        "semantic_facet_set_digest": semantic_facet_set_digest,
        "relevance_route_set_digest": relevance_route_set_digest,
        "authority": (
            None if authority is None else domain_record_authority_manifest_value(authority)
        ),
        "semantic_facets": [semantic_facet_manifest_value(facet) for facet in semantic_facets],
        "relevance_routes": [relevance_route_manifest_value(route) for route in relevance_routes],
    }


def activated_relevance_source_catalog_bytes(
    entries: Sequence[Mapping[str, Any]],
) -> bytes:
    """Encode relevance-source entries in the exact bounded catalog order."""

    if isinstance(entries, str | bytes | bytearray) or not isinstance(entries, Sequence):
        raise RelevanceDeclarationValidationError(
            "activated relevance source catalog entries must be a sequence."
        )
    copied = tuple(dict(entry) for entry in entries)
    source_plugin_ids = tuple(
        _identifier("source_plugin_id", entry.get("source_plugin_id")) for entry in copied
    )
    _reject_duplicates("activated relevance source plugin_id", source_plugin_ids)
    ordered = tuple(
        entry
        for _, entry in sorted(
            zip(source_plugin_ids, copied, strict=True), key=lambda pair: pair[0]
        )
    )
    try:
        return canonical_json_bytes(
            {
                "schema_version": 1,
                "sources": list(ordered),
            }
        )
    except CapabilityContractDeclarationValidationError as exc:
        raise RelevanceDeclarationValidationError(
            "activated relevance source catalog could not be encoded."
        ) from exc


def activated_relevance_source_catalog_capacity_exceeded(
    entries: Sequence[Mapping[str, Any]],
) -> bool:
    """Return whether the canonical relevance-source catalog exceeds either bound."""

    return (
        len(entries) > MAX_ACTIVATED_RELEVANCE_SOURCES
        or len(activated_relevance_source_catalog_bytes(entries))
        > MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES
    )


def semantic_facet_declaration_digest(
    plugin_id: str,
    declaration: SemanticFacetDeclaration,
) -> str:
    plugin_id = _identifier("plugin_id", plugin_id)
    envelope = {
        "protocol": "branespace.semantic_facet_declaration_digest.v1",
        "plugin_id": plugin_id,
        "declaration": semantic_facet_manifest_value(declaration),
    }
    return _digest(envelope, field_name="semantic-facet declaration")


def semantic_facet_declaration_set_digest(
    plugin_id: str,
    declarations: tuple[SemanticFacetDeclaration, ...],
) -> str:
    plugin_id = _identifier("plugin_id", plugin_id)
    _validate_facet_tuple(declarations)
    _reject_duplicates(
        "semantic facets facet_id",
        tuple(declaration.facet_id for declaration in declarations),
    )
    envelope = {
        "protocol": "branespace.semantic_facet_declaration_set_digest.v1",
        "plugin_id": plugin_id,
        "declarations": [
            {
                "facet_id": item.facet_id,
                "declaration_digest": semantic_facet_declaration_digest(plugin_id, item),
            }
            for item in sorted(declarations, key=lambda declaration: declaration.facet_id)
        ],
    }
    return _digest(envelope, field_name="semantic-facet declaration set")


def relevance_route_declaration_digest(
    plugin_id: str,
    declaration: RelevanceRouteDeclaration,
) -> str:
    plugin_id = _identifier("plugin_id", plugin_id)
    envelope = {
        "protocol": "branespace.relevance_route_declaration_digest.v1",
        "plugin_id": plugin_id,
        "declaration": relevance_route_manifest_value(declaration),
    }
    return _digest(envelope, field_name="relevance-route declaration")


def relevance_route_declaration_set_digest(
    plugin_id: str,
    declarations: tuple[RelevanceRouteDeclaration, ...],
    *,
    semantic_facets: tuple[SemanticFacetDeclaration, ...],
    domain_record_authority: DomainRecordAuthorityDeclaration | None,
) -> str:
    plugin_id = _identifier("plugin_id", plugin_id)
    _validate_route_tuple(declarations)
    _validate_facet_tuple(semantic_facets)
    if domain_record_authority is not None and (
        type(domain_record_authority) is not DomainRecordAuthorityDeclaration
    ):
        raise RelevanceDeclarationValidationError(
            "domain_record_authority must be absent or a DomainRecordAuthorityDeclaration."
        )
    authority_modes = _authority_modes(domain_record_authority)
    _validate_route_set(declarations, authority_modes=authority_modes)
    envelope = {
        "protocol": "branespace.relevance_route_declaration_set_digest.v1",
        "plugin_id": plugin_id,
        "semantic_facet_declaration_set_digest": semantic_facet_declaration_set_digest(
            plugin_id,
            semantic_facets,
        ),
        "authority_modes": (
            domain_record_authority_manifest_value(domain_record_authority)
            if domain_record_authority is not None
            else {
                "implicit": True,
                "modes": [
                    {
                        "id": IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID,
                        "kind": DomainRecordAuthorityKind.CORE_LOCAL.value,
                    }
                ],
            }
        ),
        "declarations": [
            {
                "authority_mode_id": item.authority_mode_id,
                "declaration_digest": relevance_route_declaration_digest(plugin_id, item),
            }
            for item in sorted(
                declarations,
                key=lambda declaration: declaration.authority_mode_id,
            )
        ],
    }
    return _digest(envelope, field_name="relevance-route declaration set")


def _parse_semantic_facet(value: Any) -> SemanticFacetDeclaration:
    mapping = _closed_mapping("semantic_facets item", value, _SEMANTIC_FACET_FIELDS)
    return SemanticFacetDeclaration(
        facet_id=mapping["facet_id"],
        stable_brane_type=mapping["stable_brane_type"],
        version_brane_type=mapping["version_brane_type"],
        has_version_relation_type=mapping["has_version_relation_type"],
        material_kind=_material_kind(mapping["material_kind"]),
        material_selector=mapping["material_selector"],
        representation_recipe_id=mapping["representation_recipe_id"],
        presentable_source_relation_type=mapping["presentable_source_relation_type"],
    )


def _parse_relevance_route(value: Any) -> RelevanceRouteDeclaration:
    if not isinstance(value, Mapping):
        raise RelevanceDeclarationValidationError("relevance_routes items must be objects.")
    kind = _route_kind(value.get("kind"))
    if kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
        keys = frozenset(value)
        if keys not in {
            _AUTHORITY_LOCAL_ROUTE_REQUIRED_FIELDS,
            _EXTERNAL_AUTHORITY_LOCAL_ROUTE_FIELDS,
        }:
            raise RelevanceDeclarationValidationError("relevance_routes item fields are invalid.")
        mapping = value
    else:
        mapping = _closed_mapping(
            "relevance_routes item",
            value,
            _RELEVANCE_ROUTE_BASE_FIELDS,
        )
    return RelevanceRouteDeclaration(
        authority_mode_id=mapping["authority_mode_id"],
        kind=kind,
        provider_id=mapping.get("provider_id"),
        connection_type_id=mapping.get("connection_type_id"),
        query_mode=(
            _query_mode(mapping["query_mode"])
            if kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
            else None
        ),
    )


def _validate_route_against_authority_mode(
    route: RelevanceRouteDeclaration,
    authority_mode: DomainRecordAuthorityModeDeclaration,
) -> None:
    if authority_mode.kind is DomainRecordAuthorityKind.CORE_LOCAL:
        if route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER:
            raise RelevanceDeclarationValidationError(
                "core_local authority modes cannot use authority_local_provider relevance routes."
            )
        return
    if authority_mode.kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER and (
        route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
    ):
        raise RelevanceDeclarationValidationError(
            "external_provider authority modes cannot use host_local_projection relevance routes."
        )
    if route.kind is RelevanceRouteKind.NOT_PARTICIPATING:
        return
    if authority_mode.kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER:
        if route.connection_type_id is not None:
            raise RelevanceDeclarationValidationError(
                "plugin_local_provider authority-local relevance routes cannot declare a "
                "connection."
            )
    elif route.connection_type_id != authority_mode.connection_type_id:
        raise RelevanceDeclarationValidationError(
            "authority_local_provider relevance routes must exactly match the selected "
            "authority connection."
        )
    if route.provider_id == authority_mode.provider_id:
        raise RelevanceDeclarationValidationError(
            "authority-local relevance provider_id must be distinct from the record-authority "
            "provider_id."
        )


def _authority_modes(
    declaration: DomainRecordAuthorityDeclaration | None,
) -> tuple[DomainRecordAuthorityModeDeclaration, ...]:
    if declaration is not None:
        return declaration.modes
    return (
        DomainRecordAuthorityModeDeclaration(
            id=IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID,
            kind=DomainRecordAuthorityKind.CORE_LOCAL,
        ),
    )


def _validate_route_set(
    declarations: tuple[RelevanceRouteDeclaration, ...],
    *,
    authority_modes: tuple[DomainRecordAuthorityModeDeclaration, ...],
) -> None:
    _reject_duplicates(
        "relevance routes authority_mode_id",
        tuple(declaration.authority_mode_id for declaration in declarations),
    )
    modes_by_id = {mode.id: mode for mode in authority_modes}
    route_ids = frozenset(declaration.authority_mode_id for declaration in declarations)
    if route_ids != frozenset(modes_by_id):
        raise RelevanceDeclarationValidationError(
            "relevance routes must map every declared authority mode exactly once."
        )
    for declaration in declarations:
        _validate_route_against_authority_mode(
            declaration,
            modes_by_id[declaration.authority_mode_id],
        )


def _validate_authority_local_provider_claims(
    *,
    plugin_id: str,
    routes: tuple[RelevanceRouteDeclaration, ...],
    capabilities: Any,
    provider_runtime_artifacts: Sequence[Any],
) -> None:
    provider_ids = tuple(
        route.provider_id
        for route in routes
        if route.kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
    )
    if not provider_ids:
        return
    plugin_id = _identifier("plugin_id", plugin_id)
    if plugin_id in provider_ids:
        raise RelevanceDeclarationValidationError(
            "authority-local relevance provider_id must not collide with the plugin id."
        )
    provided = tuple(
        item
        for item in getattr(capabilities, "provides", ())
        if getattr(item, "name", None) == RELEVANCE_QUERY_CAPABILITY_NAME
    )
    if len(provided) != 1:
        raise RelevanceDeclarationValidationError(
            "authority-local routes require exactly one same-manifest relevance.query capability."
        )
    capability = provided[0]
    if getattr(capability, "risk_class", None) is not RELEVANCE_QUERY_REQUIRED_RISK_CLASS:
        raise RelevanceDeclarationValidationError(
            "authority-local relevance.query must be provided at high risk."
        )
    references = tuple(getattr(capability, "contract_references", ()))
    matching_references = tuple(
        reference
        for reference in references
        if (
            getattr(reference, "steward_plugin_id", None),
            getattr(reference, "contract_id", None),
            getattr(reference, "contract_digest", None),
        )
        == (
            RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
            RELEVANCE_QUERY_CONTRACT_ID,
            RELEVANCE_QUERY_CONTRACT_DIGEST,
        )
    )
    if len(references) != 1 or len(matching_references) != 1:
        raise RelevanceDeclarationValidationError(
            "authority-local relevance.query must reference exactly the Core v1 contract."
        )
    if RELEVANCE_QUERY_CAPABILITY_NAME in tuple(getattr(capabilities, "requires", ())):
        raise RelevanceDeclarationValidationError(
            "an authority-local relevance provider must not require its own capability."
        )
    for provider_id in provider_ids:
        matches = tuple(
            declaration
            for declaration in provider_runtime_artifacts
            if getattr(declaration, "provider_id", None) == provider_id
            and getattr(declaration, "capability_name", None) == RELEVANCE_QUERY_CAPABILITY_NAME
        )
        if len(matches) != 1:
            raise RelevanceDeclarationValidationError(
                "each authority-local relevance route requires one exact same-manifest "
                "relevance.query provider runtime artifact declaration."
            )


def _material_kind(value: Any) -> SemanticMaterialKind:
    if isinstance(value, SemanticMaterialKind):
        return value
    if type(value) is str:
        try:
            return SemanticMaterialKind(value)
        except ValueError as exc:
            raise RelevanceDeclarationValidationError(
                "semantic_facets.material_kind is unsupported."
            ) from exc
    raise RelevanceDeclarationValidationError("semantic_facets.material_kind must be a string.")


def _route_kind(value: Any) -> RelevanceRouteKind:
    if isinstance(value, RelevanceRouteKind):
        return value
    if type(value) is str:
        try:
            return RelevanceRouteKind(value)
        except ValueError as exc:
            raise RelevanceDeclarationValidationError(
                "relevance_routes.kind is unsupported."
            ) from exc
    raise RelevanceDeclarationValidationError("relevance_routes.kind must be a string.")


def _query_mode(value: Any) -> RelevanceQueryMode:
    if isinstance(value, RelevanceQueryMode):
        return value
    if type(value) is str:
        try:
            return RelevanceQueryMode(value)
        except ValueError as exc:
            raise RelevanceDeclarationValidationError(
                "relevance_routes.query_mode is unsupported."
            ) from exc
    raise RelevanceDeclarationValidationError("relevance_routes.query_mode must be a string.")


def _material_selector(value: Any) -> str:
    try:
        return validate_domain_record_selector("semantic_facets.material_selector", value)
    except DomainRecordValidationError as exc:
        raise RelevanceDeclarationValidationError(str(exc)) from exc


def _identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or value != value.strip()
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
    ):
        raise RelevanceDeclarationValidationError(
            f"{field_name} must be a lowercase dotted identifier."
        )
    if len(value.encode("utf-8")) > 255:
        raise RelevanceDeclarationValidationError(f"{field_name} exceeds the byte limit.")
    return value


def _versioned_identifier(field_name: str, value: Any) -> str:
    value = _identifier(field_name, value)
    if _VERSIONED_IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise RelevanceDeclarationValidationError(
            f"{field_name} must end in a positive .vN version."
        )
    return value


def _require_sha256_digest(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise RelevanceDeclarationValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    return value


def _bounded_sequence(
    field_name: str,
    value: Any,
    *,
    maximum_items: int,
) -> tuple[Any, ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise RelevanceDeclarationValidationError(f"{field_name} must be a list.")
    if len(value) > maximum_items:
        raise RelevanceDeclarationValidationError(
            f"{field_name} must not contain more than {maximum_items} items."
        )
    return tuple(value)


def _closed_mapping(
    field_name: str,
    value: Any,
    expected: frozenset[str],
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or frozenset(value) != expected:
        raise RelevanceDeclarationValidationError(f"{field_name} fields are invalid.")
    return value


def _reject_duplicates(field_name: str, values: tuple[str, ...]) -> None:
    if len(set(values)) != len(values):
        raise RelevanceDeclarationValidationError(f"{field_name} must not contain duplicates.")


def _validate_facet_tuple(declarations: tuple[SemanticFacetDeclaration, ...]) -> None:
    if not isinstance(declarations, tuple) or not declarations:
        raise RelevanceDeclarationValidationError("semantic facets must be a non-empty tuple.")
    if not all(type(item) is SemanticFacetDeclaration for item in declarations):
        raise RelevanceDeclarationValidationError(
            "semantic facets must contain SemanticFacetDeclaration values."
        )


def _validate_route_tuple(declarations: tuple[RelevanceRouteDeclaration, ...]) -> None:
    if not isinstance(declarations, tuple) or not declarations:
        raise RelevanceDeclarationValidationError("relevance routes must be a non-empty tuple.")
    if not all(type(item) is RelevanceRouteDeclaration for item in declarations):
        raise RelevanceDeclarationValidationError(
            "relevance routes must contain RelevanceRouteDeclaration values."
        )


def _digest(value: Mapping[str, Any], *, field_name: str) -> str:
    try:
        encoded = canonical_json_bytes(value)
    except CapabilityContractDeclarationValidationError as exc:
        raise RelevanceDeclarationValidationError(
            f"{field_name} digest could not be encoded."
        ) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


__all__ = (
    "IMPLICIT_CORE_LOCAL_AUTHORITY_MODE_ID",
    "MAX_ACTIVATED_RELEVANCE_CATALOG_BYTES",
    "MAX_ACTIVATED_RELEVANCE_SOURCES",
    "MAX_ACTIVATION_LIFECYCLE_REVISION",
    "MAX_RELEVANCE_ROUTES",
    "MAX_SEMANTIC_FACETS",
    "RelevanceDeclarationValidationError",
    "RelevanceQueryMode",
    "RelevanceRouteDeclaration",
    "RelevanceRouteKind",
    "SemanticFacetDeclaration",
    "SemanticMaterialKind",
    "activated_relevance_source_catalog_bytes",
    "activated_relevance_source_catalog_capacity_exceeded",
    "activated_relevance_source_catalog_entry_value",
    "parse_relevance_route_declarations",
    "parse_semantic_facet_declarations",
    "relevance_route_declaration_digest",
    "relevance_route_declaration_set_digest",
    "relevance_route_manifest_value",
    "semantic_facet_declaration_digest",
    "semantic_facet_declaration_set_digest",
    "semantic_facet_manifest_value",
)
