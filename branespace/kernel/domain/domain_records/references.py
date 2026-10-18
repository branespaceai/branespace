"""Inert stable-record and exact-version references in bounded record documents."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    _bounded_schema_property_name,
    _closed_mapping,
    _domain_identifier,
    _string_schema_is_bounded,
    validate_domain_record_declaration_identity,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray


def _identities(reference):
    object.__setattr__(
        reference,
        "target_record_type_id",
        validate_domain_record_declaration_identity(reference.target_record_type_id),
    )
    object.__setattr__(
        reference,
        "relation_type",
        _domain_identifier("record reference relation_type", reference.relation_type),
    )


@dataclass(frozen=True, slots=True)
class DomainRecordReferenceDeclaration:
    field: str
    target_record_type_id: str
    relation_type: str

    def __post_init__(self):
        object.__setattr__(
            self,
            "field",
            _bounded_schema_property_name(
                "record reference field", self.field, maximum_utf8_bytes=128
            ),
        )
        _identities(self)


@dataclass(frozen=True, slots=True)
class DomainRecordVersionReferenceDeclaration:
    record_id_path: tuple[str | None, ...]
    revision_path: tuple[str | None, ...]
    target_record_type_id: str
    relation_type: str

    def __post_init__(self):
        for name in ("record_id_path", "revision_path"):
            value = getattr(self, name)
            if type(value) not in (list, tuple, FrozenJsonArray) or not 1 <= len(value) <= 16:
                raise DomainRecordValidationError(
                    "Historical reference paths require 1..16 components."
                )
            parts = tuple(
                None
                if part is None
                else _bounded_schema_property_name(name, part, maximum_utf8_bytes=128)
                for part in value
            )
            if parts[-1] is None:
                raise DomainRecordValidationError(
                    "Historical reference leaves must be object fields."
                )
            object.__setattr__(self, name, parts)
        if (
            self.record_id_path[:-1] != self.revision_path[:-1]
            or self.record_id_path == self.revision_path
        ):
            raise DomainRecordValidationError(
                "Historical reference ID and revision must be distinct fields in one object."
            )
        _identities(self)


REFERENCE_TYPES = (DomainRecordReferenceDeclaration, DomainRecordVersionReferenceDeclaration)


def reference_identity(reference):
    return (
        reference.field
        if type(reference) is DomainRecordReferenceDeclaration
        else reference.record_id_path
    )


def reference_manifest_value(reference):
    value = dict(
        target_record_type_id=reference.target_record_type_id, relation_type=reference.relation_type
    )
    if type(reference) is DomainRecordReferenceDeclaration:
        return {"field": reference.field, **value}
    return {
        "record_id_path": list(reference.record_id_path),
        "revision_path": list(reference.revision_path),
        **value,
    }


def parse_reference(value):
    historical = isinstance(value, Mapping) and "record_id_path" in value
    fields = {"target_record_type_id", "relation_type"} | (
        {"record_id_path", "revision_path"} if historical else {"field"}
    )
    mapping = _closed_mapping("domain_record_types.record_references item", value, expected=fields)
    return (
        DomainRecordVersionReferenceDeclaration if historical else DomainRecordReferenceDeclaration
    )(**mapping)


def validate_reference_schema(reference, schema, selected_fields):
    path = (
        (reference.field,)
        if type(reference) is DomainRecordReferenceDeclaration
        else reference.record_id_path
    )
    parent = schema
    for part in path[:-1]:
        if part is None:
            if parent.get("type") != "array" or "maxItems" not in parent:
                raise DomainRecordValidationError("Historical array paths require a bounded array.")
            parent = parent["items"]
        else:
            if parent.get("type") != "object" or part not in parent["properties"]:
                raise DomainRecordValidationError(
                    "Reference path must name declared object fields."
                )
            parent = parent["properties"][part]
    if parent.get("type") != "object" or path[-1] not in parent["properties"]:
        raise DomainRecordValidationError("Reference leaf must name a declared object field.")
    leaf = parent["properties"][path[-1]]
    if leaf.get("type") != "string" or not _string_schema_is_bounded(leaf):
        raise DomainRecordValidationError("Record reference fields must be bounded strings.")
    if None not in path:
        selector = "/" + "/".join(part.replace("~", "~0").replace("/", "~1") for part in path)
        if selector in selected_fields:
            raise DomainRecordValidationError(
                "Record references cannot be display or semantic selectors."
            )
    if type(reference) is DomainRecordVersionReferenceDeclaration:
        revision_name = reference.revision_path[-1]
        revision = parent["properties"].get(revision_name, {})
        if (
            revision.get("type") != "integer"
            or revision.get("minimum", 0) < 1
            or revision.get("maximum", 2**63 - 1) > 2**63 - 1
        ):
            raise DomainRecordValidationError(
                "Historical references require a positive 64-bit revision field."
            )
        if not {path[-1], revision_name}.issubset(parent["required"]):
            raise DomainRecordValidationError(
                "Historical ID and revision must both be required in their object."
            )


def reference_values(reference, document):
    """Return exact coordinates with source array ordinals; never query a target."""
    if type(reference) is DomainRecordReferenceDeclaration:
        if reference.field not in document:
            return ()
        record_id = document[reference.field]
        validate_domain_record_uuid("record reference", record_id)
        return (((), record_id, None),)
    parents = [((), document)]
    for part in reference.record_id_path[:-1]:
        next_parents = []
        for positions, value in parents:
            if part is None:
                next_parents.extend(((*positions, index), item) for index, item in enumerate(value))
            elif part in value:
                next_parents.append((positions, value[part]))
        parents = next_parents
    result = []
    for positions, value in parents:
        record_id, revision = (
            value[reference.record_id_path[-1]],
            value[reference.revision_path[-1]],
        )
        validate_domain_record_uuid("historical record reference", record_id)
        validate_domain_record_revision(revision)
        result.append((positions, record_id, revision))
    return tuple(result)
