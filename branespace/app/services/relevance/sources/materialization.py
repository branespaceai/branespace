from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import DomainRecordRelevanceSource
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.relevance_declarations import (
    SemanticFacetDeclaration,
    SemanticMaterialKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

TEXT_FIELD_REPRESENTATION_RECIPE_ID = "semantic.text.field_utf8_nfkc.v1"
MAX_RELEVANCE_MATERIAL_TEXT_CHARACTERS = 32_768
MAX_RELEVANCE_MATERIAL_TEXT_UTF8_BYTES = 65_536
RELEVANCE_MATERIAL_DIGEST_PROTOCOL = "branespace.relevance.material.v1"


class RelevanceMaterializationError(ValueError):
    """Raised when canonical facet material cannot be interpreted safely."""


class RelevanceMaterializationState(StrEnum):
    MATERIALIZED = "materialized"
    INELIGIBLE = "ineligible"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceMaterializedFacet:
    source_plugin_id: str
    record_type_id: str
    declaration_digest: str
    facet_id: str
    facet_declaration_digest: str
    representation_recipe_id: str
    material_kind: SemanticMaterialKind
    material_selector: str
    material_digest: str
    text: str = field(repr=False)
    target: Mapping[str, Any] = field(repr=False)
    presentable_parent: Mapping[str, Any] = field(repr=False)
    source_lineage: tuple[Mapping[str, Any], ...] = field(repr=False)
    corpus_revision: int
    changed_event_sequence: int

    def __post_init__(self) -> None:
        if self.material_kind is not SemanticMaterialKind.TEXT:
            raise RelevanceMaterializationError("materialized facet must contain text.")
        if not self.text:
            raise RelevanceMaterializationError("materialized text must not be empty.")
        for name in (
            "source_plugin_id",
            "record_type_id",
            "facet_id",
            "representation_recipe_id",
            "material_selector",
        ):
            value = getattr(self, name)
            if type(value) is not str or not value or value != value.strip():
                raise RelevanceMaterializationError(f"{name} must be an unpadded string.")
        for name in (
            "declaration_digest",
            "facet_declaration_digest",
            "material_digest",
        ):
            _require_digest(name, getattr(self, name))
        if type(self.corpus_revision) is not int or self.corpus_revision < 1:
            raise RelevanceMaterializationError("corpus_revision must be positive.")
        if type(self.changed_event_sequence) is not int or self.changed_event_sequence < 1:
            raise RelevanceMaterializationError("changed_event_sequence must be positive.")
        object.__setattr__(self, "target", freeze_json_like(self.target))
        object.__setattr__(self, "presentable_parent", freeze_json_like(self.presentable_parent))
        object.__setattr__(
            self,
            "source_lineage",
            tuple(freeze_json_like(item) for item in self.source_lineage),
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceFacetMaterialization:
    state: RelevanceMaterializationState
    material: RelevanceMaterializedFacet | None = field(default=None, repr=False)
    reason_code: str | None = None

    def __post_init__(self) -> None:
        if type(self.state) is not RelevanceMaterializationState:
            raise RelevanceMaterializationError("materialization state is invalid.")
        materialized = self.state is RelevanceMaterializationState.MATERIALIZED
        if materialized != (type(self.material) is RelevanceMaterializedFacet):
            raise RelevanceMaterializationError(
                "only a materialized result may contain facet material."
            )
        if materialized:
            if self.reason_code is not None:
                raise RelevanceMaterializationError(
                    "materialized facet cannot contain a failure reason."
                )
        elif type(self.reason_code) is not str or not self.reason_code:
            raise RelevanceMaterializationError("non-materialized facet requires a reason code.")


DomainRecordReader = Callable[[], DomainRecordRelevanceSource | None]


def materialize_domain_record_text_facet(
    *,
    activated: ActivatedDomainRecordType,
    facet: SemanticFacetDeclaration,
    read_current_record: DomainRecordReader,
) -> RelevanceFacetMaterialization:
    """Re-read and materialize one exact Core-local domain-record text facet.

    The caller owns route and read authority. This function interprets only a
    declaration-matched RFC 6901 field through the one admitted text recipe.
    It never reads a plugin database or reuses the legacy concatenated
    ``semantic_text`` projection.
    """

    try:
        _require_matching_record_facet(activated=activated, facet=facet)
    except AttributeError, TypeError, ValueError, RelevanceMaterializationError:
        return _failure(
            RelevanceMaterializationState.UNAVAILABLE,
            "facet_declaration_not_current",
        )
    if facet.material_kind is not SemanticMaterialKind.TEXT:
        return _failure(
            RelevanceMaterializationState.UNSUPPORTED,
            "material_kind_not_supported",
        )
    if facet.representation_recipe_id != TEXT_FIELD_REPRESENTATION_RECIPE_ID:
        return _failure(
            RelevanceMaterializationState.UNSUPPORTED,
            "representation_recipe_not_supported",
        )
    if not callable(read_current_record):
        return _failure(
            RelevanceMaterializationState.UNAVAILABLE,
            "canonical_record_reader_unavailable",
        )
    try:
        record = read_current_record()
    except Exception:
        return _failure(
            RelevanceMaterializationState.UNAVAILABLE,
            "canonical_record_read_failed",
        )
    try:
        if record is None:
            return _failure(
                RelevanceMaterializationState.INELIGIBLE,
                "canonical_record_missing",
            )
        _require_current_record_matches(activated=activated, record=record)
        if record.lifecycle_state != "active" or record.document is None:
            return _failure(
                RelevanceMaterializationState.INELIGIBLE,
                "canonical_record_not_active",
            )
        selected = _resolve_json_pointer(record.document, facet.material_selector)
        text = _normalize_text(selected)
    except RelevanceMaterializationError:
        return _failure(
            RelevanceMaterializationState.UNAVAILABLE,
            "canonical_facet_material_invalid",
        )
    if text is None:
        return _failure(
            RelevanceMaterializationState.INELIGIBLE,
            "canonical_facet_material_empty",
        )

    declaration = activated.declaration
    reference = {
        "authority_id": f"{activated.declaring_plugin_id}/local",
        "brane_type_id": declaration.stable_brane_type,
        "brane_id": record.record_id,
        "version_brane_type_id": declaration.version_brane_type,
        "version_brane_id": record.current_version_brane_id,
    }
    facet_digest = semantic_facet_declaration_digest(
        activated.declaring_plugin_id,
        facet,
    )
    material_digest = _material_digest(
        source_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        facet=facet,
        facet_declaration_digest=facet_digest,
        reference=reference,
        text=text,
    )
    return RelevanceFacetMaterialization(
        state=RelevanceMaterializationState.MATERIALIZED,
        material=RelevanceMaterializedFacet(
            source_plugin_id=activated.declaring_plugin_id,
            record_type_id=activated.declaration.record_type_id,
            declaration_digest=activated.declaration_digest,
            facet_id=facet.facet_id,
            facet_declaration_digest=facet_digest,
            representation_recipe_id=facet.representation_recipe_id,
            material_kind=facet.material_kind,
            material_selector=facet.material_selector,
            material_digest=material_digest,
            text=text,
            target=reference,
            presentable_parent=reference,
            source_lineage=(
                {
                    "relation_type_id": facet.presentable_source_relation_type,
                    "source": reference,
                },
            ),
            corpus_revision=record.corpus_revision,
            changed_event_sequence=record.changed_event_sequence,
        ),
    )


def _require_matching_record_facet(
    *,
    activated: ActivatedDomainRecordType,
    facet: SemanticFacetDeclaration,
) -> None:
    if type(activated) is not ActivatedDomainRecordType:
        raise RelevanceMaterializationError("activated record type is invalid.")
    if type(facet) is not SemanticFacetDeclaration:
        raise RelevanceMaterializationError("semantic facet is invalid.")
    declaration = activated.declaration
    if (
        facet.stable_brane_type != declaration.stable_brane_type
        or facet.version_brane_type != declaration.version_brane_type
        or facet.has_version_relation_type != declaration.has_version_relation_type
        or facet.presentable_source_relation_type != declaration.has_version_relation_type
    ):
        raise RelevanceMaterializationError(
            "semantic facet does not match the activated record declaration."
        )


def _require_current_record_matches(
    *,
    activated: ActivatedDomainRecordType,
    record: DomainRecordRelevanceSource,
) -> None:
    if type(record) is not DomainRecordRelevanceSource:
        raise RelevanceMaterializationError("canonical record result is invalid.")
    if (
        record.declaring_plugin_id != activated.declaring_plugin_id
        or record.record_type_id != activated.declaration.record_type_id
        or record.declaration_digest != activated.declaration_digest
        or record.revision < 1
        or not record.current_version_brane_id
        or record.changed_event_sequence < 1
        or type(record.corpus_revision) is not int
        or record.corpus_revision < 1
    ):
        raise RelevanceMaterializationError("canonical record is not declaration-current.")


def _resolve_json_pointer(document: Mapping[str, Any], pointer: str) -> object:
    if type(pointer) is not str or not pointer.startswith("/"):
        raise RelevanceMaterializationError("material selector is invalid.")
    current: object = document
    for raw_token in pointer[1:].split("/"):
        token = _decode_pointer_token(raw_token)
        if isinstance(current, Mapping):
            if token not in current:
                return None
            current = current[token]
            continue
        if isinstance(current, list):
            if not token.isdigit() or (token != "0" and token.startswith("0")):
                raise RelevanceMaterializationError("array material selector is invalid.")
            index = int(token)
            if index >= len(current):
                return None
            current = current[index]
            continue
        return None
    return current


def _decode_pointer_token(value: str) -> str:
    result: list[str] = []
    index = 0
    while index < len(value):
        character = value[index]
        if character != "~":
            result.append(character)
            index += 1
            continue
        if index + 1 >= len(value) or value[index + 1] not in {"0", "1"}:
            raise RelevanceMaterializationError("material selector escape is invalid.")
        result.append("~" if value[index + 1] == "0" else "/")
        index += 2
    return "".join(result)


def _normalize_text(value: object) -> str | None:
    if value is None:
        return None
    if type(value) is not str:
        raise RelevanceMaterializationError("text facet material must be a string.")
    normalized = unicodedata.normalize("NFKC", value).strip()
    if not normalized:
        return None
    if (
        len(normalized) > MAX_RELEVANCE_MATERIAL_TEXT_CHARACTERS
        or len(normalized.encode("utf-8", errors="strict")) > MAX_RELEVANCE_MATERIAL_TEXT_UTF8_BYTES
        or any(
            ord(character) == 0 or 0xD800 <= ord(character) <= 0xDFFF for character in normalized
        )
    ):
        raise RelevanceMaterializationError("text facet material exceeds its closed bound.")
    return normalized


def _material_digest(
    *,
    source_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    facet: SemanticFacetDeclaration,
    facet_declaration_digest: str,
    reference: Mapping[str, Any],
    text: str,
) -> str:
    payload = {
        "protocol": RELEVANCE_MATERIAL_DIGEST_PROTOCOL,
        "source_plugin_id": source_plugin_id,
        "record_type_id": record_type_id,
        "declaration_digest": declaration_digest,
        "facet_id": facet.facet_id,
        "facet_declaration_digest": facet_declaration_digest,
        "representation_recipe_id": facet.representation_recipe_id,
        "material_kind": facet.material_kind.value,
        "material_selector": facet.material_selector,
        "target": dict(reference),
        "text": text,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _failure(
    state: RelevanceMaterializationState,
    reason_code: str,
) -> RelevanceFacetMaterialization:
    return RelevanceFacetMaterialization(state=state, reason_code=reason_code)


def _require_digest(field_name: str, value: object) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise RelevanceMaterializationError(f"{field_name} must be a SHA-256 digest.")
    return value


__all__ = (
    "MAX_RELEVANCE_MATERIAL_TEXT_CHARACTERS",
    "MAX_RELEVANCE_MATERIAL_TEXT_UTF8_BYTES",
    "RELEVANCE_MATERIAL_DIGEST_PROTOCOL",
    "TEXT_FIELD_REPRESENTATION_RECIPE_ID",
    "RelevanceFacetMaterialization",
    "RelevanceMaterializationError",
    "RelevanceMaterializationState",
    "RelevanceMaterializedFacet",
    "materialize_domain_record_text_facet",
)
