"""Typed domain-record presentation declarations and their local value validation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    _bounded_plain_text,
    _bounded_schema_property_name,
    _bounded_sequence,
    _domain_versioned_identifier,
    validate_domain_record_declaration_identity,
)

MAX_DOMAIN_RECORD_PRESENTATIONS = 128
MAX_DOMAIN_RECORD_PRESENTATION_FIELDS = 32
MAX_DOMAIN_RECORD_PRESENTATION_TITLE_BYTES = 128
MAX_DOMAIN_RECORD_PRESENTATION_DESCRIPTION_BYTES = 1_024
MAX_DOMAIN_RECORD_PRESENTATION_LABEL_BYTES = 128
MAX_DOMAIN_RECORD_PRESENTATION_ACTION_LABEL_BYTES = 128
MAX_DOMAIN_RECORD_PRESENTATION_CONFIRMATION_BYTES = 1_024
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
