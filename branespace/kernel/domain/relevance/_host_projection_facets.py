from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.relevance._host_projection_common import (
    MAX_RELEVANCE_HOST_PROJECTION_FACETS,
    RELEVANCE_HOST_PROJECTION_FACET_SET_SCHEMA_ID,
    RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
    RelevanceHostProjectionValidationError,
    _canonical_digest,
    _digest,
    _exact_fields,
    _identifier,
    _object,
    _schema,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

_FACET_SET_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "source_plugin_id",
        "semantic_facet_declaration_set_digest",
        "declarations",
    }
)
_FACET_DECLARATION_FIELDS = frozenset({"facet_id", "facet_declaration_digest"})


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionFacetDeclaration:
    facet_id: str
    facet_declaration_digest: str

    def __post_init__(self) -> None:
        _identifier("facet_id", self.facet_id)
        _digest("facet_declaration_digest", self.facet_declaration_digest)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "facet_id": self.facet_id,
                "facet_declaration_digest": self.facet_declaration_digest,
            }
        )

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionFacetDeclaration:
        payload = _object(value, "facet declaration")
        _exact_fields(payload, _FACET_DECLARATION_FIELDS, "facet declaration")
        return cls(**payload)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionFacetSet:
    source_plugin_id: str
    semantic_facet_declaration_set_digest: str
    declarations: tuple[RelevanceHostProjectionFacetDeclaration, ...]

    def __post_init__(self) -> None:
        _identifier("source_plugin_id", self.source_plugin_id)
        _digest(
            "semantic_facet_declaration_set_digest",
            self.semantic_facet_declaration_set_digest,
        )
        if type(self.declarations) is not tuple or not (
            1 <= len(self.declarations) <= MAX_RELEVANCE_HOST_PROJECTION_FACETS
        ):
            raise RelevanceHostProjectionValidationError(
                "facet declarations must be a bounded non-empty tuple."
            )
        facet_ids: set[str] = set()
        for declaration in self.declarations:
            if type(declaration) is not RelevanceHostProjectionFacetDeclaration:
                raise RelevanceHostProjectionValidationError(
                    "facet declarations must contain exact declaration values."
                )
            if declaration.facet_id in facet_ids:
                raise RelevanceHostProjectionValidationError(
                    "facet declarations cannot repeat a facet id."
                )
            facet_ids.add(declaration.facet_id)
        canonical = tuple(sorted(self.declarations, key=lambda item: item.facet_id))
        object.__setattr__(self, "declarations", canonical)
        if self.semantic_facet_declaration_set_digest != _semantic_facet_set_digest(
            self.source_plugin_id,
            canonical,
        ):
            raise RelevanceHostProjectionValidationError(
                "semantic facet declaration-set digest does not match declarations."
            )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(
            {
                "schema_id": RELEVANCE_HOST_PROJECTION_FACET_SET_SCHEMA_ID,
                "schema_version": RELEVANCE_HOST_PROJECTION_SCHEMA_VERSION,
                "source_plugin_id": self.source_plugin_id,
                "semantic_facet_declaration_set_digest": (
                    self.semantic_facet_declaration_set_digest
                ),
                "declarations": [dict(declaration.payload) for declaration in self.declarations],
            }
        )

    @classmethod
    def from_declarations(
        cls,
        *,
        source_plugin_id: str,
        declarations: Sequence[RelevanceHostProjectionFacetDeclaration],
    ) -> RelevanceHostProjectionFacetSet:
        exact = tuple(declarations)
        if not all(type(item) is RelevanceHostProjectionFacetDeclaration for item in exact):
            raise RelevanceHostProjectionValidationError(
                "facet declarations must contain exact declaration values."
            )
        canonical = tuple(sorted(exact, key=lambda item: item.facet_id))
        return cls(
            source_plugin_id=source_plugin_id,
            semantic_facet_declaration_set_digest=_semantic_facet_set_digest(
                source_plugin_id,
                canonical,
            ),
            declarations=canonical,
        )

    @property
    def digest(self) -> str:
        return _canonical_digest(self.payload)

    @classmethod
    def from_payload(cls, value: Any) -> RelevanceHostProjectionFacetSet:
        payload = _object(value, "facet set")
        _exact_fields(payload, _FACET_SET_FIELDS, "facet set")
        _schema(payload, RELEVANCE_HOST_PROJECTION_FACET_SET_SCHEMA_ID, "facet set")
        declarations = payload["declarations"]
        if not isinstance(declarations, Sequence) or isinstance(
            declarations, str | bytes | bytearray
        ):
            raise RelevanceHostProjectionValidationError("facet declarations must be a list.")
        return cls(
            source_plugin_id=payload["source_plugin_id"],
            semantic_facet_declaration_set_digest=payload["semantic_facet_declaration_set_digest"],
            declarations=tuple(
                RelevanceHostProjectionFacetDeclaration.from_payload(item) for item in declarations
            ),
        )


def _semantic_facet_set_digest(
    source_plugin_id: str,
    declarations: tuple[RelevanceHostProjectionFacetDeclaration, ...],
) -> str:
    return _canonical_digest(
        {
            "protocol": "branespace.semantic_facet_declaration_set_digest.v1",
            "plugin_id": source_plugin_id,
            "declarations": [
                {
                    "facet_id": item.facet_id,
                    "declaration_digest": item.facet_declaration_digest,
                }
                for item in declarations
            ],
        }
    )
