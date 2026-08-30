from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    canonical_json_bytes,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.capabilities.contract_validation import (
    _validate_digest,
    _validate_identifier,
    _validate_versioned_identifier,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordPresentationDeclaration,
    DomainRecordPresentationOperation,
    DomainRecordTypeDeclaration,
    validate_domain_record_declaration_identity,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
    validate_runtime_artifact_path,
    validate_runtime_artifact_paths,
)

MAX_PLUGIN_VIEW_TYPES = 16
MAX_ACTIVATED_PLUGIN_VIEW_TYPES = 512
MAX_PLUGIN_VIEW_TYPE_CATALOG_BYTES = 8 * 1_024 * 1_024
MAX_PLUGIN_VIEW_RECORD_ACCESS = 8
MAX_PLUGIN_VIEW_TITLE_BYTES = 128
MAX_PLUGIN_VIEW_DESCRIPTION_BYTES = 1_024
MAX_PLUGIN_VIEW_SCRIPT_BYTES = 4_194_304
MAX_PLUGIN_VIEW_STYLE_BYTES = 1_048_576

PLUGIN_VIEW_TYPE_REQUIRED_FIELDS = frozenset(
    {
        "view_type_id",
        "title",
        "description",
        "script_path",
        "record_access",
    }
)
PLUGIN_VIEW_TYPE_FIELDS = PLUGIN_VIEW_TYPE_REQUIRED_FIELDS | frozenset({"style_path"})
PLUGIN_VIEW_RECORD_ACCESS_FIELDS = frozenset({"record_type_id", "operations"})


class ViewTypeValidationError(ValueError):
    """Raised when an installed-plugin view declaration is malformed."""


class ViewRecordOperation(StrEnum):
    QUERY = "query"
    READ = "read"
    PRESENT_CREATE = "present_create"
    PRESENT_UPDATE = "present_update"
    PRESENT_DELETE = "present_delete"


_VIEW_RECORD_OPERATION_ORDER = {
    operation: index for index, operation in enumerate(ViewRecordOperation)
}


@dataclass(frozen=True, slots=True)
class PluginViewRecordAccessDeclaration:
    record_type_id: str
    operations: tuple[ViewRecordOperation, ...]

    def __post_init__(self) -> None:
        try:
            record_type_id = validate_domain_record_declaration_identity(self.record_type_id)
        except ValueError as exc:
            raise ViewTypeValidationError(str(exc)) from exc
        operations = _bounded_sequence(
            "view_types.record_access.operations",
            self.operations,
            maximum_items=len(ViewRecordOperation),
            require_non_empty=True,
        )
        parsed_operations = tuple(
            validate_view_record_operation(operation) for operation in operations
        )
        _reject_duplicates(
            "view_types.record_access.operations",
            tuple(operation.value for operation in parsed_operations),
        )
        object.__setattr__(self, "record_type_id", record_type_id)
        object.__setattr__(
            self,
            "operations",
            tuple(
                sorted(
                    parsed_operations,
                    key=_VIEW_RECORD_OPERATION_ORDER.__getitem__,
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class PluginViewTypeDeclaration:
    view_type_id: str
    title: str
    description: str
    script_path: str
    record_access: tuple[PluginViewRecordAccessDeclaration, ...]
    style_path: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "view_type_id",
            validate_view_type_declaration_identity(self.view_type_id),
        )
        object.__setattr__(
            self,
            "title",
            _bounded_plain_text(
                "view_types.title",
                self.title,
                maximum_utf8_bytes=MAX_PLUGIN_VIEW_TITLE_BYTES,
            ),
        )
        object.__setattr__(
            self,
            "description",
            _bounded_plain_text(
                "view_types.description",
                self.description,
                maximum_utf8_bytes=MAX_PLUGIN_VIEW_DESCRIPTION_BYTES,
            ),
        )
        script_path = _view_asset_path(
            "view_types.script_path",
            self.script_path,
        )
        style_path = (
            _view_asset_path(
                "view_types.style_path",
                self.style_path,
            )
            if self.style_path is not None
            else None
        )
        if style_path == script_path:
            raise ViewTypeValidationError(
                "view_types script_path and style_path must name different artifacts."
            )

        record_access = _bounded_sequence(
            "view_types.record_access",
            self.record_access,
            maximum_items=MAX_PLUGIN_VIEW_RECORD_ACCESS,
        )
        if not all(type(access) is PluginViewRecordAccessDeclaration for access in record_access):
            raise ViewTypeValidationError(
                "view_types.record_access must contain record-access declarations."
            )
        _reject_duplicates(
            "view_types.record_access record_type_id",
            tuple(access.record_type_id for access in record_access),
        )

        object.__setattr__(self, "script_path", script_path)
        object.__setattr__(self, "style_path", style_path)
        object.__setattr__(
            self,
            "record_access",
            tuple(sorted(record_access, key=lambda access: access.record_type_id)),
        )


def parse_view_type_declarations(
    value: Any,
    *,
    domain_record_types: Sequence[DomainRecordTypeDeclaration],
    domain_record_presentations: Sequence[DomainRecordPresentationDeclaration],
    runtime_artifacts: Sequence[str],
) -> tuple[PluginViewTypeDeclaration, ...]:
    items = _bounded_sequence(
        "view_types",
        value,
        maximum_items=MAX_PLUGIN_VIEW_TYPES,
    )
    declarations = tuple(_parse_view_type_declaration(item) for item in items)
    _reject_duplicates(
        "view_types view_type_id",
        tuple(declaration.view_type_id for declaration in declarations),
    )

    record_type_ids = {declaration.record_type_id for declaration in domain_record_types}
    presentation_pairs = {
        (presentation.domain_record_type_id, presentation.operation)
        for presentation in domain_record_presentations
    }
    try:
        artifact_paths = set(validate_runtime_artifact_paths(runtime_artifacts))
    except RuntimeArtifactValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc

    for declaration in declarations:
        for access in declaration.record_access:
            if access.record_type_id not in record_type_ids:
                raise ViewTypeValidationError(
                    "view_types.record_access.record_type_id must reference a "
                    "domain_record_types identity in the same manifest."
                )
            for operation in access.operations:
                presentation_operation = _presentation_operation_for(operation)
                if (
                    presentation_operation is not None
                    and (access.record_type_id, presentation_operation) not in presentation_pairs
                ):
                    raise ViewTypeValidationError(
                        f"view_types {operation.value} access requires the matching "
                        "same-manifest domain_record_presentations declaration."
                    )
        selected_paths = (declaration.script_path,) + (
            (declaration.style_path,) if declaration.style_path is not None else ()
        )
        if not set(selected_paths).issubset(artifact_paths):
            raise ViewTypeValidationError(
                "view_types asset paths must also appear in runtime_artifacts."
            )
    return declarations


def view_type_declaration_manifest_value(
    declaration: PluginViewTypeDeclaration,
) -> dict[str, Any]:
    if type(declaration) is not PluginViewTypeDeclaration:
        raise ViewTypeValidationError("declaration must be a PluginViewTypeDeclaration.")
    value: dict[str, Any] = {
        "view_type_id": declaration.view_type_id,
        "title": declaration.title,
        "description": declaration.description,
        "script_path": declaration.script_path,
        "record_access": [
            {
                "record_type_id": access.record_type_id,
                "operations": [operation.value for operation in access.operations],
            }
            for access in declaration.record_access
        ],
    }
    if declaration.style_path is not None:
        value["style_path"] = declaration.style_path
    return value


def view_type_declaration_digest(
    plugin_id: str,
    declaration: PluginViewTypeDeclaration,
) -> str:
    plugin_id = _view_identifier("plugin_id", plugin_id)
    if type(declaration) is not PluginViewTypeDeclaration:
        raise ViewTypeValidationError("declaration must be a PluginViewTypeDeclaration.")
    envelope = {
        "protocol": "branespace.view_type_declaration_digest.v1",
        "plugin_id": plugin_id,
        "declaration": view_type_declaration_manifest_value(declaration),
    }
    try:
        encoded = canonical_json_bytes(envelope)
    except CapabilityContractDeclarationValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def validate_view_type_declaration_identity(value: Any) -> str:
    try:
        return _validate_versioned_identifier("view_type_id", value)
    except CapabilityContractDeclarationValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc


def validate_view_type_declaration_digest(value: Any) -> str:
    try:
        return _validate_digest("view type declaration digest", value)
    except CapabilityContractDeclarationValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc


def validate_view_record_operation(value: Any) -> ViewRecordOperation:
    if isinstance(value, ViewRecordOperation):
        return value
    if type(value) is str:
        try:
            return ViewRecordOperation(value)
        except ValueError as exc:
            raise ViewTypeValidationError(
                "view_types.record_access.operations contains an unsupported operation."
            ) from exc
    raise ViewTypeValidationError("view_types.record_access.operations items must be strings.")


def _presentation_operation_for(
    operation: ViewRecordOperation,
) -> DomainRecordPresentationOperation | None:
    return {
        ViewRecordOperation.PRESENT_CREATE: DomainRecordPresentationOperation.CREATE,
        ViewRecordOperation.PRESENT_UPDATE: DomainRecordPresentationOperation.UPDATE,
        ViewRecordOperation.PRESENT_DELETE: DomainRecordPresentationOperation.DELETE,
    }.get(operation)


def _parse_view_type_declaration(value: Any) -> PluginViewTypeDeclaration:
    mapping = _closed_mapping(
        "view_types item",
        value,
        required=PLUGIN_VIEW_TYPE_REQUIRED_FIELDS,
        allowed=PLUGIN_VIEW_TYPE_FIELDS,
    )
    if "style_path" in mapping and mapping["style_path"] is None:
        raise ViewTypeValidationError("view_types.style_path must be omitted rather than null.")
    return PluginViewTypeDeclaration(
        view_type_id=mapping["view_type_id"],
        title=mapping["title"],
        description=mapping["description"],
        script_path=mapping["script_path"],
        style_path=mapping.get("style_path"),
        record_access=tuple(
            _parse_view_record_access(item)
            for item in _bounded_sequence(
                "view_types.record_access",
                mapping["record_access"],
                maximum_items=MAX_PLUGIN_VIEW_RECORD_ACCESS,
            )
        ),
    )


def _parse_view_record_access(value: Any) -> PluginViewRecordAccessDeclaration:
    mapping = _closed_mapping(
        "view_types.record_access item",
        value,
        required=PLUGIN_VIEW_RECORD_ACCESS_FIELDS,
        allowed=PLUGIN_VIEW_RECORD_ACCESS_FIELDS,
    )
    return PluginViewRecordAccessDeclaration(
        record_type_id=mapping["record_type_id"],
        operations=tuple(
            _bounded_sequence(
                "view_types.record_access.operations",
                mapping["operations"],
                maximum_items=len(ViewRecordOperation),
                require_non_empty=True,
            )
        ),
    )


def _view_asset_path(field_name: str, value: Any) -> str:
    try:
        return validate_runtime_artifact_path(value)
    except RuntimeArtifactValidationError as exc:
        raise ViewTypeValidationError(f"{field_name} is invalid: {exc}") from exc


def _bounded_plain_text(field_name: str, value: Any, *, maximum_utf8_bytes: int) -> str:
    if type(value) is not str or not value or not is_capability_contract_unpadded(value):
        raise ViewTypeValidationError(f"{field_name} must be non-empty unpadded text.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise ViewTypeValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_utf8_bytes:
        raise ViewTypeValidationError(
            f"{field_name} must not exceed {maximum_utf8_bytes} UTF-8 bytes."
        )
    if unicodedata.normalize("NFC", value) != value or any(
        not character.isprintable() for character in value
    ):
        raise ViewTypeValidationError(f"{field_name} must contain NFC-normalized printable text.")
    return value


def _bounded_sequence(
    field_name: str,
    value: Any,
    *,
    maximum_items: int,
    require_non_empty: bool = False,
) -> tuple[Any, ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise ViewTypeValidationError(f"{field_name} must be a list.")
    items: list[Any] = []
    for item in value:
        if len(items) >= maximum_items:
            raise ViewTypeValidationError(
                f"{field_name} must not contain more than {maximum_items} items."
            )
        items.append(item)
    if require_non_empty and not items:
        raise ViewTypeValidationError(f"{field_name} must not be empty.")
    return tuple(items)


def _closed_mapping(
    field_name: str,
    value: Any,
    *,
    required: frozenset[str],
    allowed: frozenset[str],
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ViewTypeValidationError(f"{field_name} must be an object.")
    keys: set[str] = set()
    for index, key in enumerate(value, start=1):
        if type(key) is not str or index > len(allowed) or key not in allowed:
            raise ViewTypeValidationError(f"{field_name} contains unknown fields.")
        if key in keys:
            raise ViewTypeValidationError(f"{field_name} contains duplicate fields.")
        keys.add(key)
    missing = required - keys
    if missing:
        raise ViewTypeValidationError(
            f"{field_name} is missing fields: {', '.join(sorted(missing))}."
        )
    return value


def _reject_duplicates(field_name: str, values: tuple[str, ...]) -> None:
    if len(set(values)) != len(values):
        raise ViewTypeValidationError(f"{field_name} must not contain duplicates.")


def _view_identifier(field_name: str, value: Any) -> str:
    try:
        return _validate_identifier(field_name, value)
    except CapabilityContractDeclarationValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc


__all__ = [
    "MAX_ACTIVATED_PLUGIN_VIEW_TYPES",
    "MAX_PLUGIN_VIEW_DESCRIPTION_BYTES",
    "MAX_PLUGIN_VIEW_RECORD_ACCESS",
    "MAX_PLUGIN_VIEW_SCRIPT_BYTES",
    "MAX_PLUGIN_VIEW_STYLE_BYTES",
    "MAX_PLUGIN_VIEW_TITLE_BYTES",
    "MAX_PLUGIN_VIEW_TYPES",
    "MAX_PLUGIN_VIEW_TYPE_CATALOG_BYTES",
    "PLUGIN_VIEW_RECORD_ACCESS_FIELDS",
    "PLUGIN_VIEW_TYPE_FIELDS",
    "PLUGIN_VIEW_TYPE_REQUIRED_FIELDS",
    "PluginViewRecordAccessDeclaration",
    "PluginViewTypeDeclaration",
    "ViewRecordOperation",
    "ViewTypeValidationError",
    "parse_view_type_declarations",
    "validate_view_record_operation",
    "validate_view_type_declaration_digest",
    "validate_view_type_declaration_identity",
    "view_type_declaration_digest",
    "view_type_declaration_manifest_value",
]
