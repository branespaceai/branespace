from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractSchema,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    _require_canonical_json_byte_limit,
    canonical_json_bytes,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    normalize_capability_contract_schema,
)
from branespace.kernel.domain.extensions._domain_record_validation import (
    MAX_DOMAIN_RECORD_SELECTOR_UTF8_BYTES as MAX_DOMAIN_RECORD_SELECTOR_UTF8_BYTES,
)
from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    _bounded_plain_text,
    _bounded_schema_property_name,
    _bounded_sequence,
    _closed_mapping,
    _domain_identifier,
    _domain_versioned_identifier,
    _mapping,
    _projected_selector_text,
    _reject_duplicate_member,
    _schema_contains_secret_like_property_name,
    _schema_node_for_selector,
    _string_schema_is_bounded,
    _string_schema_requires_non_empty,
    _validate_selector_sequence,
    validate_domain_record_action_id,
    validate_domain_record_declaration_digest,
    validate_domain_record_declaration_identity,
    validate_domain_record_revision,
    validate_domain_record_selector,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MAX_DOMAIN_RECORD_TYPES = 32
MAX_ACTIVATED_DOMAIN_RECORD_TYPES = 32
MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES = 1_048_576
MAX_DOMAIN_RECORD_SUMMARY_FIELDS = 8
MAX_DOMAIN_RECORD_SEMANTIC_FIELDS = 16
MAX_DOMAIN_RECORD_REFERENCES = 16
MAX_DOMAIN_RECORD_DOCUMENT_BYTES = 65_536
MAX_DOMAIN_RECORD_DISPLAY_BYTES = 4_096
MAX_DOMAIN_RECORD_SEMANTIC_TEXT_BYTES = 2_048
MIN_DOMAIN_RECORD_PRESENTED_INTEGER = -(2**53) + 1
MAX_DOMAIN_RECORD_PRESENTED_INTEGER = 2**53 - 1

MAX_DOMAIN_RECORD_PRESENTATIONS = 128
MAX_DOMAIN_RECORD_PRESENTATION_FIELDS = 32
MAX_DOMAIN_RECORD_PRESENTATION_TITLE_BYTES = 128
MAX_DOMAIN_RECORD_PRESENTATION_DESCRIPTION_BYTES = 1_024
MAX_DOMAIN_RECORD_PRESENTATION_LABEL_BYTES = 128
MAX_DOMAIN_RECORD_PRESENTATION_ACTION_LABEL_BYTES = 128
MAX_DOMAIN_RECORD_PRESENTATION_CONFIRMATION_BYTES = 1_024

DOMAIN_RECORD_TYPE_FIELDS = frozenset(
    {
        "record_type_id",
        "stable_brane_type",
        "version_brane_type",
        "has_version_relation_type",
        "version_content_relation_type",
        "created_event_type",
        "replaced_event_type",
        "tombstoned_event_type",
        "record_schema_id",
        "record_schema",
        "display",
        "semantic_fields",
        "record_references",
    }
)
DOMAIN_RECORD_DISPLAY_FIELDS = frozenset({"label_field", "summary_fields"})
DOMAIN_RECORD_REFERENCE_FIELDS = frozenset({"field", "target_record_type_id", "relation_type"})
DOMAIN_RECORD_PRESENTATION_BASE_FIELDS = frozenset(
    {"id", "domain_record_type_id", "operation", "title", "description"}
)
DOMAIN_RECORD_PRESENTATION_FIELD_FIELDS = frozenset({"name", "label", "control"})
DOMAIN_RECORD_PRESENTATION_FORM_FIELDS = DOMAIN_RECORD_PRESENTATION_BASE_FIELDS | frozenset(
    {"fields"}
)
DOMAIN_RECORD_PRESENTATION_MUTATION_FIELDS = DOMAIN_RECORD_PRESENTATION_FORM_FIELDS | frozenset(
    {"action_label"}
)
DOMAIN_RECORD_PRESENTATION_DELETE_FIELDS = DOMAIN_RECORD_PRESENTATION_BASE_FIELDS | frozenset(
    {"action_label", "confirmation"}
)

_DOMAIN_RECORD_INSTANCE_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=65_536,
    max_depth=16,
    max_string_utf8_bytes=MAX_DOMAIN_RECORD_DOCUMENT_BYTES * 2,
    max_array_items=10_000,
    max_integer_bits=4_096,
)


class DomainRecordLifecycleState(StrEnum):
    ACTIVE = "active"
    TOMBSTONED = "tombstoned"


class DomainRecordPresentationOperation(StrEnum):
    CREATE = "create"
    READ = "read"
    UPDATE = "update"
    DELETE = "delete"


class DomainRecordPresentationControl(StrEnum):
    TEXT = "text"
    EMAIL = "email"
    TEL = "tel"
    MULTILINE_TEXT = "multiline_text"
    SELECT = "select"
    TAGS = "tags"
    INTEGER = "integer"
    RECORD_REFERENCE = "record_reference"


@dataclass(frozen=True, slots=True)
class DomainRecordReferenceDeclaration:
    field: str
    target_record_type_id: str
    relation_type: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "field",
            _bounded_schema_property_name(
                "domain_record_types.record_references.field",
                self.field,
                maximum_utf8_bytes=128,
            ),
        )
        object.__setattr__(
            self,
            "target_record_type_id",
            validate_domain_record_declaration_identity(self.target_record_type_id),
        )
        object.__setattr__(
            self,
            "relation_type",
            _domain_identifier(
                "domain_record_types.record_references.relation_type",
                self.relation_type,
            ),
        )


@dataclass(frozen=True, slots=True)
class DomainRecordDisplayDeclaration:
    label_field: str
    summary_fields: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "label_field",
            validate_domain_record_selector("display.label_field", self.label_field),
        )
        object.__setattr__(
            self,
            "summary_fields",
            _validate_selector_sequence(
                "display.summary_fields",
                self.summary_fields,
                maximum_items=MAX_DOMAIN_RECORD_SUMMARY_FIELDS,
            ),
        )


@dataclass(frozen=True, slots=True)
class DomainRecordTypeDeclaration:
    record_type_id: str
    stable_brane_type: str
    version_brane_type: str
    has_version_relation_type: str
    version_content_relation_type: str
    created_event_type: str
    replaced_event_type: str
    tombstoned_event_type: str
    record_schema_id: str
    record_schema: Mapping[str, Any]
    display: DomainRecordDisplayDeclaration
    semantic_fields: tuple[str, ...]
    record_references: tuple[DomainRecordReferenceDeclaration, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "record_type_id",
            validate_domain_record_declaration_identity(self.record_type_id),
        )
        for field_name in (
            "stable_brane_type",
            "version_brane_type",
            "has_version_relation_type",
            "version_content_relation_type",
            "created_event_type",
            "replaced_event_type",
            "tombstoned_event_type",
        ):
            object.__setattr__(
                self,
                field_name,
                _domain_identifier(field_name, getattr(self, field_name)),
            )
        if self.stable_brane_type == self.version_brane_type:
            raise DomainRecordValidationError(
                "stable_brane_type and version_brane_type must differ."
            )
        if self.has_version_relation_type == self.version_content_relation_type:
            raise DomainRecordValidationError("domain-record relation role types must differ.")
        if (
            len(
                {
                    self.created_event_type,
                    self.replaced_event_type,
                    self.tombstoned_event_type,
                }
            )
            != 3
        ):
            raise DomainRecordValidationError("domain-record lifecycle event types must differ.")

        schema_id = _domain_versioned_identifier("record_schema_id", self.record_schema_id)
        try:
            schema = CapabilityContractSchema(
                schema_id=schema_id,
                schema_language=CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
                schema=self.record_schema,
            ).schema
        except CapabilityContractDeclarationValidationError as exc:
            raise DomainRecordValidationError(str(exc)) from exc
        if schema.get("type") != "object":
            raise DomainRecordValidationError("record_schema must be a closed object schema.")
        if _schema_contains_secret_like_property_name(schema):
            raise DomainRecordValidationError(
                "record_schema must not declare secret-like property names."
            )
        if type(self.display) is not DomainRecordDisplayDeclaration:
            raise DomainRecordValidationError("display must be a DomainRecordDisplayDeclaration.")
        semantic_fields = _validate_selector_sequence(
            "semantic_fields",
            self.semantic_fields,
            maximum_items=MAX_DOMAIN_RECORD_SEMANTIC_FIELDS,
        )
        record_references = _bounded_sequence(
            "record_references",
            self.record_references,
            maximum_items=MAX_DOMAIN_RECORD_REFERENCES,
        )
        if not all(
            type(reference) is DomainRecordReferenceDeclaration for reference in record_references
        ):
            raise DomainRecordValidationError(
                "record_references must contain domain-record reference declarations."
            )
        _reject_duplicate_member(
            "record_references fields",
            tuple(reference.field for reference in record_references),
        )
        _reject_duplicate_member(
            "record_references relation types",
            tuple(reference.relation_type for reference in record_references),
        )
        selected_fields = {
            self.display.label_field,
            *self.display.summary_fields,
            *semantic_fields,
        }
        for reference in record_references:
            property_schema = schema["properties"].get(reference.field)
            if not isinstance(property_schema, Mapping):
                raise DomainRecordValidationError(
                    "record_references.field must name a top-level schema property."
                )
            if property_schema.get("type") != "string" or not _string_schema_is_bounded(
                property_schema
            ):
                raise DomainRecordValidationError(
                    "record reference fields must be bounded strings."
                )
            reference_selector = "/" + reference.field.replace("~", "~0").replace("/", "~1")
            if reference_selector in selected_fields:
                raise DomainRecordValidationError(
                    "record reference fields must not be display or semantic selectors."
                )
        label_schema, label_is_required = _schema_node_for_selector(
            schema, self.display.label_field
        )
        if label_schema.get("type") != "string" or not label_is_required:
            raise DomainRecordValidationError(
                "display.label_field must resolve to a required string leaf."
            )
        if not _string_schema_requires_non_empty(label_schema):
            raise DomainRecordValidationError(
                "display.label_field must resolve to a non-empty string leaf."
            )
        for field_name, selectors in (
            ("display.summary_fields", self.display.summary_fields),
            ("semantic_fields", semantic_fields),
        ):
            for selector in selectors:
                target, _ = _schema_node_for_selector(schema, selector)
                if target.get("type") != "string":
                    raise DomainRecordValidationError(
                        f"{field_name} selectors must resolve to string leaves."
                    )

        object.__setattr__(self, "record_schema_id", schema_id)
        object.__setattr__(self, "record_schema", schema)
        object.__setattr__(self, "semantic_fields", semantic_fields)
        object.__setattr__(self, "record_references", record_references)


@dataclass(frozen=True, slots=True)
class DomainRecordPresentationField:
    name: str
    label: str
    control: DomainRecordPresentationControl

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "name",
            _bounded_schema_property_name(
                "domain_record_presentations.fields.name",
                self.name,
                maximum_utf8_bytes=128,
            ),
        )
        object.__setattr__(
            self,
            "label",
            _bounded_plain_text(
                "domain_record_presentations.fields.label",
                self.label,
                maximum_utf8_bytes=MAX_DOMAIN_RECORD_PRESENTATION_LABEL_BYTES,
            ),
        )
        object.__setattr__(
            self,
            "control",
            validate_domain_record_presentation_control(self.control),
        )


@dataclass(frozen=True, slots=True)
class DomainRecordPresentationDeclaration:
    id: str
    domain_record_type_id: str
    operation: DomainRecordPresentationOperation
    title: str
    description: str
    fields: tuple[DomainRecordPresentationField, ...] = ()
    action_label: str | None = None
    confirmation: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _domain_versioned_identifier("presentation id", self.id))
        object.__setattr__(
            self,
            "domain_record_type_id",
            validate_domain_record_declaration_identity(self.domain_record_type_id),
        )
        operation = validate_domain_record_presentation_operation(self.operation)
        object.__setattr__(self, "operation", operation)
        object.__setattr__(
            self,
            "title",
            _bounded_plain_text(
                "domain_record_presentations.title",
                self.title,
                maximum_utf8_bytes=MAX_DOMAIN_RECORD_PRESENTATION_TITLE_BYTES,
            ),
        )
        object.__setattr__(
            self,
            "description",
            _bounded_plain_text(
                "domain_record_presentations.description",
                self.description,
                maximum_utf8_bytes=MAX_DOMAIN_RECORD_PRESENTATION_DESCRIPTION_BYTES,
            ),
        )
        fields = _bounded_sequence(
            "domain_record_presentations.fields",
            self.fields,
            maximum_items=MAX_DOMAIN_RECORD_PRESENTATION_FIELDS,
        )
        if not all(type(field) is DomainRecordPresentationField for field in fields):
            raise DomainRecordValidationError(
                "domain_record_presentations.fields must contain presentation fields."
            )
        if len({field.name for field in fields}) != len(fields):
            raise DomainRecordValidationError(
                "domain_record_presentations.fields must not contain duplicate names."
            )
        if operation is DomainRecordPresentationOperation.DELETE:
            if fields:
                raise DomainRecordValidationError(
                    "delete domain-record presentations must not declare fields."
                )
            if self.action_label is None or self.confirmation is None:
                raise DomainRecordValidationError(
                    "delete domain-record presentations require action_label and confirmation."
                )
        elif operation is DomainRecordPresentationOperation.READ:
            if self.action_label is not None or self.confirmation is not None:
                raise DomainRecordValidationError(
                    "read domain-record presentations must not declare mutation copy."
                )
        elif self.action_label is None or self.confirmation is not None:
            raise DomainRecordValidationError(
                "create and update domain-record presentations require only action_label."
            )
        if self.action_label is not None:
            object.__setattr__(
                self,
                "action_label",
                _bounded_plain_text(
                    "domain_record_presentations.action_label",
                    self.action_label,
                    maximum_utf8_bytes=MAX_DOMAIN_RECORD_PRESENTATION_ACTION_LABEL_BYTES,
                ),
            )
        if self.confirmation is not None:
            object.__setattr__(
                self,
                "confirmation",
                _bounded_plain_text(
                    "domain_record_presentations.confirmation",
                    self.confirmation,
                    maximum_utf8_bytes=MAX_DOMAIN_RECORD_PRESENTATION_CONFIRMATION_BYTES,
                ),
            )
        object.__setattr__(self, "fields", fields)


def parse_domain_record_type_declarations(
    value: Any,
    *,
    brane_types: Sequence[str],
    relation_types: Sequence[str],
    event_types: Sequence[str],
) -> tuple[DomainRecordTypeDeclaration, ...]:
    items = _bounded_sequence(
        "domain_record_types",
        value,
        maximum_items=MAX_DOMAIN_RECORD_TYPES,
    )
    declarations = tuple(_parse_domain_record_type_declaration(item) for item in items)
    _reject_duplicate_member(
        "domain_record_types record_type_id",
        tuple(item.record_type_id for item in declarations),
    )
    _reject_duplicate_member(
        "domain_record_types record_schema_id",
        tuple(item.record_schema_id for item in declarations),
    )

    declared_brane_types = set(brane_types)
    declared_relation_types = set(relation_types)
    declared_event_types = set(event_types)
    for declaration in declarations:
        if (
            declaration.stable_brane_type not in declared_brane_types
            or declaration.version_brane_type not in declared_brane_types
        ):
            raise DomainRecordValidationError(
                "domain_record_types brane roles must also appear in brane_types."
            )
        if (
            declaration.has_version_relation_type not in declared_relation_types
            or declaration.version_content_relation_type not in declared_relation_types
        ):
            raise DomainRecordValidationError(
                "domain_record_types relation roles must also appear in relation_types."
            )
        if not {
            declaration.created_event_type,
            declaration.replaced_event_type,
            declaration.tombstoned_event_type,
        }.issubset(declared_event_types):
            raise DomainRecordValidationError(
                "domain_record_types event roles must also appear in event_types."
            )

    declarations_by_id = {item.record_type_id: item for item in declarations}
    base_relation_roles = {
        relation_type
        for declaration in declarations
        for relation_type in (
            declaration.has_version_relation_type,
            declaration.version_content_relation_type,
        )
    }
    reference_relation_roles: list[str] = []
    for declaration in declarations:
        for reference in declaration.record_references:
            if reference.target_record_type_id not in declarations_by_id:
                raise DomainRecordValidationError(
                    "record_references.target_record_type_id must reference a type "
                    "declared by the same manifest."
                )
            if reference.relation_type not in declared_relation_types:
                raise DomainRecordValidationError(
                    "record_references.relation_type must also appear in relation_types."
                )
            if reference.relation_type in base_relation_roles:
                raise DomainRecordValidationError(
                    "record reference relation roles must differ from version graph roles."
                )
            reference_relation_roles.append(reference.relation_type)
    _reject_duplicate_member(
        "domain_record_types record reference relation types",
        tuple(reference_relation_roles),
    )

    for field_name in (
        "stable_brane_type",
        "version_brane_type",
        "has_version_relation_type",
        "version_content_relation_type",
        "created_event_type",
        "replaced_event_type",
        "tombstoned_event_type",
    ):
        _reject_duplicate_member(
            f"domain_record_types {field_name}",
            tuple(getattr(item, field_name) for item in declarations),
        )
    return declarations


def parse_domain_record_presentations(
    value: Any,
    *,
    domain_record_types: Sequence[DomainRecordTypeDeclaration],
) -> tuple[DomainRecordPresentationDeclaration, ...]:
    items = _bounded_sequence(
        "domain_record_presentations",
        value,
        maximum_items=MAX_DOMAIN_RECORD_PRESENTATIONS,
    )
    declarations_by_id = {item.record_type_id: item for item in domain_record_types}
    presentations = tuple(
        _parse_domain_record_presentation(item, declarations_by_id=declarations_by_id)
        for item in items
    )
    _reject_duplicate_member(
        "domain_record_presentations ids",
        tuple(item.id for item in presentations),
    )
    pairs = tuple(f"{item.domain_record_type_id}\0{item.operation.value}" for item in presentations)
    _reject_duplicate_member("domain_record_presentations type-operation pairs", pairs)
    return presentations


def validate_domain_record_document(
    declaration: DomainRecordTypeDeclaration,
    value: Any,
) -> Mapping[str, Any]:
    if type(declaration) is not DomainRecordTypeDeclaration:
        raise DomainRecordValidationError("declaration must be a DomainRecordTypeDeclaration.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise DomainRecordValidationError("domain record value must be JSON-compatible.") from exc
    if not isinstance(compatible, Mapping):
        raise DomainRecordValidationError("domain record value must be an object.")
    try:
        validate_capability_contract_instance(
            declaration.record_schema,
            compatible,
            budget=_DOMAIN_RECORD_INSTANCE_BUDGET,
        )
        _require_canonical_json_byte_limit(
            {
                "record_schema_id": declaration.record_schema_id,
                "value": compatible,
            },
            maximum=MAX_DOMAIN_RECORD_DOCUMENT_BYTES,
            field_name="domain record content envelope",
        )
    except (
        CapabilityContractDeclarationValidationError,
        CapabilityContractInstanceBudgetExceeded,
        CapabilityContractInstanceValidationError,
    ) as exc:
        raise DomainRecordValidationError(str(exc)) from exc
    try:
        frozen = freeze_json_like(compatible)
    except JsonValueValidationError as exc:
        raise DomainRecordValidationError("domain record value could not be frozen.") from exc
    if not isinstance(frozen, Mapping):
        raise DomainRecordValidationError("domain record value must be an object.")
    for reference in declaration.record_references:
        if reference.field in frozen:
            validate_domain_record_uuid(
                f"domain record reference {reference.field}",
                frozen[reference.field],
            )
    return frozen


def domain_record_declaration_digest(
    plugin_id: str,
    declaration: DomainRecordTypeDeclaration,
) -> str:
    plugin_id = _domain_identifier("plugin_id", plugin_id)
    if type(declaration) is not DomainRecordTypeDeclaration:
        raise DomainRecordValidationError("declaration must be a DomainRecordTypeDeclaration.")
    envelope = {
        "protocol": "branespace.domain_record_declaration_digest.v1",
        "plugin_id": plugin_id,
        "declaration": domain_record_declaration_manifest_value(declaration),
    }
    try:
        encoded = canonical_json_bytes(envelope)
    except CapabilityContractDeclarationValidationError as exc:
        raise DomainRecordValidationError(str(exc)) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def project_domain_record_text(
    declaration: DomainRecordTypeDeclaration,
    value: Any,
) -> tuple[str, str, str]:
    document = validate_domain_record_document(declaration, value)
    label = _projected_selector_text(
        document,
        declaration.display.label_field,
        field_name="display label",
        allow_empty=False,
    )
    summary_values = tuple(
        _projected_selector_text(
            document,
            selector,
            field_name="display summary",
            allow_empty=True,
        )
        for selector in declaration.display.summary_fields
    )
    summary = "\n".join(value for value in summary_values if value)
    semantic_values = tuple(
        _projected_selector_text(
            document,
            selector,
            field_name="semantic text",
            allow_empty=True,
        )
        for selector in declaration.semantic_fields
    )
    semantic_text = "\n".join(value for value in semantic_values if value)
    if len(label.encode("utf-8")) + len(summary.encode("utf-8")) > (
        MAX_DOMAIN_RECORD_DISPLAY_BYTES
    ):
        raise DomainRecordValidationError("domain record display text exceeds the byte limit.")
    if len(semantic_text.encode("utf-8")) > MAX_DOMAIN_RECORD_SEMANTIC_TEXT_BYTES:
        raise DomainRecordValidationError("domain record semantic text exceeds the byte limit.")
    return label, summary, semantic_text


def domain_record_declaration_manifest_value(
    declaration: DomainRecordTypeDeclaration,
) -> dict[str, Any]:
    if type(declaration) is not DomainRecordTypeDeclaration:
        raise DomainRecordValidationError("declaration must be a DomainRecordTypeDeclaration.")
    payload = {
        "record_type_id": declaration.record_type_id,
        "stable_brane_type": declaration.stable_brane_type,
        "version_brane_type": declaration.version_brane_type,
        "has_version_relation_type": declaration.has_version_relation_type,
        "version_content_relation_type": declaration.version_content_relation_type,
        "created_event_type": declaration.created_event_type,
        "replaced_event_type": declaration.replaced_event_type,
        "tombstoned_event_type": declaration.tombstoned_event_type,
        "record_schema_id": declaration.record_schema_id,
        "record_schema": normalize_capability_contract_schema(declaration.record_schema),
        "display": {
            "label_field": declaration.display.label_field,
            "summary_fields": list(declaration.display.summary_fields),
        },
        "semantic_fields": list(declaration.semantic_fields),
    }
    if declaration.record_references:
        payload["record_references"] = [
            {
                "field": reference.field,
                "target_record_type_id": reference.target_record_type_id,
                "relation_type": reference.relation_type,
            }
            for reference in declaration.record_references
        ]
    return payload


def domain_record_presentation_manifest_value(
    declaration: DomainRecordPresentationDeclaration,
) -> dict[str, Any]:
    if type(declaration) is not DomainRecordPresentationDeclaration:
        raise DomainRecordValidationError(
            "declaration must be a DomainRecordPresentationDeclaration."
        )
    payload: dict[str, Any] = {
        "id": declaration.id,
        "domain_record_type_id": declaration.domain_record_type_id,
        "operation": declaration.operation.value,
        "title": declaration.title,
        "description": declaration.description,
    }
    if declaration.operation is not DomainRecordPresentationOperation.DELETE:
        payload["fields"] = [
            {
                "name": field.name,
                "label": field.label,
                "control": field.control.value,
            }
            for field in declaration.fields
        ]
    if declaration.action_label is not None:
        payload["action_label"] = declaration.action_label
    if declaration.confirmation is not None:
        payload["confirmation"] = declaration.confirmation
    return payload


def validate_domain_record_lifecycle_state(
    value: DomainRecordLifecycleState | str,
) -> DomainRecordLifecycleState:
    if isinstance(value, DomainRecordLifecycleState):
        return value
    if type(value) is str:
        try:
            return DomainRecordLifecycleState(value)
        except ValueError as exc:
            raise DomainRecordValidationError(
                "domain record lifecycle state is not supported."
            ) from exc
    raise DomainRecordValidationError("domain record lifecycle state must be a string.")


def validate_domain_record_presentation_operation(
    value: DomainRecordPresentationOperation | str,
) -> DomainRecordPresentationOperation:
    if isinstance(value, DomainRecordPresentationOperation):
        return value
    if type(value) is str:
        try:
            return DomainRecordPresentationOperation(value)
        except ValueError as exc:
            raise DomainRecordValidationError(
                "domain_record_presentations.operation is not supported."
            ) from exc
    raise DomainRecordValidationError("domain_record_presentations.operation must be a string.")


def validate_domain_record_presentation_control(
    value: DomainRecordPresentationControl | str,
) -> DomainRecordPresentationControl:
    if isinstance(value, DomainRecordPresentationControl):
        return value
    if type(value) is str:
        try:
            return DomainRecordPresentationControl(value)
        except ValueError as exc:
            raise DomainRecordValidationError(
                "domain_record_presentations.fields.control is not supported."
            ) from exc
    raise DomainRecordValidationError(
        "domain_record_presentations.fields.control must be a string."
    )


def _parse_domain_record_type_declaration(value: Any) -> DomainRecordTypeDeclaration:
    mapping = _mapping("domain_record_types item", value)
    allowed = DOMAIN_RECORD_TYPE_FIELDS
    required = allowed - {"record_references"}
    if any(type(key) is not str or key not in allowed for key in mapping):
        raise DomainRecordValidationError("domain_record_types item contains unknown fields.")
    missing = required - set(mapping)
    if missing:
        raise DomainRecordValidationError(
            f"domain_record_types item is missing fields: {', '.join(sorted(missing))}."
        )
    display_mapping = _closed_mapping(
        "domain_record_types.display",
        mapping["display"],
        expected=DOMAIN_RECORD_DISPLAY_FIELDS,
    )
    return DomainRecordTypeDeclaration(
        record_type_id=mapping["record_type_id"],
        stable_brane_type=mapping["stable_brane_type"],
        version_brane_type=mapping["version_brane_type"],
        has_version_relation_type=mapping["has_version_relation_type"],
        version_content_relation_type=mapping["version_content_relation_type"],
        created_event_type=mapping["created_event_type"],
        replaced_event_type=mapping["replaced_event_type"],
        tombstoned_event_type=mapping["tombstoned_event_type"],
        record_schema_id=mapping["record_schema_id"],
        record_schema=mapping["record_schema"],
        display=DomainRecordDisplayDeclaration(
            label_field=display_mapping["label_field"],
            summary_fields=display_mapping["summary_fields"],
        ),
        semantic_fields=mapping["semantic_fields"],
        record_references=tuple(
            _parse_domain_record_reference(item)
            for item in _bounded_sequence(
                "domain_record_types.record_references",
                mapping.get("record_references", ()),
                maximum_items=MAX_DOMAIN_RECORD_REFERENCES,
            )
        ),
    )


def _parse_domain_record_reference(value: Any) -> DomainRecordReferenceDeclaration:
    mapping = _closed_mapping(
        "domain_record_types.record_references item",
        value,
        expected=DOMAIN_RECORD_REFERENCE_FIELDS,
    )
    return DomainRecordReferenceDeclaration(
        field=mapping["field"],
        target_record_type_id=mapping["target_record_type_id"],
        relation_type=mapping["relation_type"],
    )


def _parse_domain_record_presentation(
    value: Any,
    *,
    declarations_by_id: Mapping[str, DomainRecordTypeDeclaration],
) -> DomainRecordPresentationDeclaration:
    mapping = _mapping("domain_record_presentations item", value)
    operation = validate_domain_record_presentation_operation(mapping.get("operation"))
    if operation is DomainRecordPresentationOperation.DELETE:
        expected = DOMAIN_RECORD_PRESENTATION_DELETE_FIELDS
    elif operation is DomainRecordPresentationOperation.READ:
        expected = DOMAIN_RECORD_PRESENTATION_FORM_FIELDS
    else:
        expected = DOMAIN_RECORD_PRESENTATION_MUTATION_FIELDS
    mapping = _closed_mapping(
        "domain_record_presentations item",
        mapping,
        expected=expected,
    )
    record_type_id = validate_domain_record_declaration_identity(mapping["domain_record_type_id"])
    record_type = declarations_by_id.get(record_type_id)
    if record_type is None:
        raise DomainRecordValidationError(
            "domain_record_presentations.domain_record_type_id must reference a type "
            "declared by the same manifest."
        )
    fields: tuple[DomainRecordPresentationField, ...] = ()
    if operation is not DomainRecordPresentationOperation.DELETE:
        fields = tuple(
            _parse_domain_record_presentation_field(item)
            for item in _bounded_sequence(
                "domain_record_presentations.fields",
                mapping["fields"],
                maximum_items=MAX_DOMAIN_RECORD_PRESENTATION_FIELDS,
            )
        )
        _validate_presentation_fields(record_type, operation=operation, fields=fields)
    return DomainRecordPresentationDeclaration(
        id=mapping["id"],
        domain_record_type_id=record_type_id,
        operation=operation,
        title=mapping["title"],
        description=mapping["description"],
        fields=fields,
        action_label=mapping.get("action_label"),
        confirmation=mapping.get("confirmation"),
    )


def _parse_domain_record_presentation_field(value: Any) -> DomainRecordPresentationField:
    mapping = _closed_mapping(
        "domain_record_presentations.fields item",
        value,
        expected=DOMAIN_RECORD_PRESENTATION_FIELD_FIELDS,
    )
    return DomainRecordPresentationField(
        name=mapping["name"],
        label=mapping["label"],
        control=mapping["control"],
    )


def _validate_presentation_fields(
    declaration: DomainRecordTypeDeclaration,
    *,
    operation: DomainRecordPresentationOperation,
    fields: tuple[DomainRecordPresentationField, ...],
) -> None:
    properties = declaration.record_schema["properties"]
    if not isinstance(properties, Mapping):
        raise DomainRecordValidationError("record_schema.properties must be an object.")
    names = tuple(field.name for field in fields)
    _reject_duplicate_member("domain_record_presentations.fields names", names)
    references_by_field = {
        reference.field: reference for reference in declaration.record_references
    }
    for field in fields:
        field_schema = properties.get(field.name)
        if not isinstance(field_schema, Mapping):
            raise DomainRecordValidationError(
                "domain_record_presentations.fields.name must reference a top-level "
                "record schema property."
            )
        _validate_presentation_control_schema(field.control, field_schema)
        is_reference = field.name in references_by_field
        if (field.control is DomainRecordPresentationControl.RECORD_REFERENCE) != is_reference:
            raise DomainRecordValidationError(
                "record reference fields require record_reference controls, and those "
                "controls require declared record references."
            )
    if operation in {
        DomainRecordPresentationOperation.CREATE,
        DomainRecordPresentationOperation.UPDATE,
    }:
        required = set(declaration.record_schema["required"])
        if not required.issubset(names):
            raise DomainRecordValidationError(
                "create and update domain-record presentations must include every required "
                "record schema field."
            )


def _validate_presentation_control_schema(
    control: DomainRecordPresentationControl,
    schema: Mapping[str, Any],
) -> None:
    if control is DomainRecordPresentationControl.INTEGER:
        if schema.get("type") != "integer":
            raise DomainRecordValidationError("integer controls require integer schemas.")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if (
            type(minimum) is not int
            or type(maximum) is not int
            or minimum < MIN_DOMAIN_RECORD_PRESENTED_INTEGER
            or maximum > MAX_DOMAIN_RECORD_PRESENTED_INTEGER
            or minimum > maximum
        ):
            raise DomainRecordValidationError(
                "integer controls require explicit JavaScript-safe minimum and maximum bounds."
            )
        return
    if control is DomainRecordPresentationControl.RECORD_REFERENCE:
        if schema.get("type") != "string" or not _string_schema_is_bounded(schema):
            raise DomainRecordValidationError(
                "record_reference controls require bounded string schemas."
            )
        return
    if control is DomainRecordPresentationControl.SELECT:
        if schema.get("type") != "string" or "enum" not in schema:
            raise DomainRecordValidationError("select controls require a bounded string enum.")
        return
    if control is DomainRecordPresentationControl.TAGS:
        items = schema.get("items")
        if (
            schema.get("type") != "array"
            or "maxItems" not in schema
            or not isinstance(items, Mapping)
            or items.get("type") != "string"
            or not _string_schema_is_bounded(items)
        ):
            raise DomainRecordValidationError(
                "tags controls require a bounded array of bounded strings."
            )
        return
    if schema.get("type") != "string" or not _string_schema_is_bounded(schema):
        raise DomainRecordValidationError(f"{control.value} controls require a bounded string.")


__all__ = [
    "DOMAIN_RECORD_DISPLAY_FIELDS",
    "DOMAIN_RECORD_REFERENCE_FIELDS",
    "DOMAIN_RECORD_PRESENTATION_BASE_FIELDS",
    "DOMAIN_RECORD_PRESENTATION_DELETE_FIELDS",
    "DOMAIN_RECORD_PRESENTATION_FIELD_FIELDS",
    "DOMAIN_RECORD_PRESENTATION_FORM_FIELDS",
    "DOMAIN_RECORD_PRESENTATION_MUTATION_FIELDS",
    "DOMAIN_RECORD_TYPE_FIELDS",
    "MAX_ACTIVATED_DOMAIN_RECORD_TYPES",
    "MAX_DOMAIN_RECORD_DOCUMENT_BYTES",
    "MAX_DOMAIN_RECORD_PRESENTATIONS",
    "MAX_DOMAIN_RECORD_PRESENTED_INTEGER",
    "MAX_DOMAIN_RECORD_REFERENCES",
    "MAX_DOMAIN_RECORD_PRESENTATION_FIELDS",
    "MAX_DOMAIN_RECORD_SEMANTIC_FIELDS",
    "MAX_DOMAIN_RECORD_SUMMARY_FIELDS",
    "MAX_DOMAIN_RECORD_TYPES",
    "MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES",
    "MIN_DOMAIN_RECORD_PRESENTED_INTEGER",
    "DomainRecordDisplayDeclaration",
    "DomainRecordLifecycleState",
    "DomainRecordPresentationControl",
    "DomainRecordPresentationDeclaration",
    "DomainRecordPresentationField",
    "DomainRecordPresentationOperation",
    "DomainRecordReferenceDeclaration",
    "DomainRecordTypeDeclaration",
    "DomainRecordValidationError",
    "domain_record_declaration_digest",
    "domain_record_declaration_manifest_value",
    "domain_record_presentation_manifest_value",
    "parse_domain_record_presentations",
    "parse_domain_record_type_declarations",
    "project_domain_record_text",
    "validate_domain_record_action_id",
    "validate_domain_record_declaration_digest",
    "validate_domain_record_declaration_identity",
    "validate_domain_record_document",
    "validate_domain_record_lifecycle_state",
    "validate_domain_record_presentation_control",
    "validate_domain_record_presentation_operation",
    "validate_domain_record_revision",
    "validate_domain_record_selector",
    "validate_domain_record_uuid",
]
