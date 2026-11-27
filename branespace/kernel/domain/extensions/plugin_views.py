from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractReference,
    parse_capability_contract_references,
)
from branespace.kernel.domain.capabilities.contract_encoding import (
    canonical_json_bytes,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_reference_manifest_value,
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
    MAX_RUNTIME_ARTIFACT_FILE_BYTES,
    RuntimeArtifactValidationError,
    validate_runtime_artifact_path,
    validate_runtime_artifact_paths,
)

MAX_PLUGIN_VIEW_TYPES = 16
MAX_ACTIVATED_PLUGIN_VIEW_TYPES = 512
MAX_PLUGIN_VIEW_TYPE_CATALOG_BYTES = 8 * 1_024 * 1_024
MAX_PLUGIN_VIEW_RECORD_ACCESS = 8
MAX_PLUGIN_VIEW_SUBJECT_ACCESS = 8
MAX_PLUGIN_VIEW_TITLE_BYTES = 128
MAX_PLUGIN_VIEW_DESCRIPTION_BYTES = 1_024
MAX_PLUGIN_VIEW_SCRIPT_BYTES = 4_194_304
MAX_PLUGIN_VIEW_STYLE_BYTES = 1_048_576
MAX_PLUGIN_VIEW_RESOURCES = 32
MAX_PLUGIN_VIEW_APPLICATION_SCRIPT_BYTES = MAX_RUNTIME_ARTIFACT_FILE_BYTES
MAX_PLUGIN_VIEW_RESOURCE_BYTES = MAX_RUNTIME_ARTIFACT_FILE_BYTES

PLUGIN_VIEW_RESULT_EVENT = "plugin.view_result.captured.v1"
PLUGIN_VIEW_RESULT_SOURCE = "kernel.plugin_view_results"
PLUGIN_VIEW_RESULT_BRANE_TYPE = "core.plugin_view_result.v1"
PLUGIN_VIEW_RESULT_RELATION_TYPE = "core.plugin_view_result.provenance.v1"

PLUGIN_VIEW_TYPE_REQUIRED_FIELDS = frozenset(
    {
        "view_type_id",
        "title",
        "description",
        "script_path",
        "record_access",
    }
)
PLUGIN_VIEW_TYPE_FIELDS = PLUGIN_VIEW_TYPE_REQUIRED_FIELDS | frozenset(
    {
        "style_path",
        "bridge_version",
        "placement",
        "operation_access",
        "subject_access",
        "tool_result_access",
        "file_access",
        "worker_access",
        "resources",
        "agent_access",
    }
)
PLUGIN_VIEW_RECORD_ACCESS_FIELDS = frozenset({"record_type_id", "operations"})
PLUGIN_VIEW_SUBJECT_ACCESS_FIELDS = frozenset({"kind", "record_type_id"})
MAX_PLUGIN_VIEW_OPERATION_ACCESS = 16
_OPERATION_FIELDS = frozenset(
    {"operation_id", "provider_id", "capability_name", "contract_reference"}
)


class ViewTypeValidationError(ValueError):
    """Raised when an installed-plugin view declaration is malformed."""


@dataclass(frozen=True, slots=True)
class PluginViewResourceDeclaration:
    resource_id: str
    path: str
    kind: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "resource_id", _view_identifier("resource_id", self.resource_id))
        object.__setattr__(self, "path", _view_asset_path("view_types.resources.path", self.path))
        if self.kind not in ("worker", "data"):
            raise ViewTypeValidationError("view_types.resources.kind is unsupported.")


class ViewRecordOperation(StrEnum):
    QUERY = "query"
    READ = "read"
    PRESENT_CREATE = "present_create"
    PRESENT_UPDATE = "present_update"
    PRESENT_DELETE = "present_delete"
    PROPOSE_UPDATE = "propose_update"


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
        ordered = sorted(parsed_operations, key=_VIEW_RECORD_OPERATION_ORDER.__getitem__)
        object.__setattr__(self, "operations", tuple(ordered))


@dataclass(frozen=True, slots=True)
class PluginViewSubjectAccessDeclaration:
    kind: str
    record_type_id: str

    def __post_init__(self) -> None:
        if self.kind != "domain_record":
            raise ViewTypeValidationError("view_types.subject_access.kind is unsupported.")
        try:
            record_type_id = validate_domain_record_declaration_identity(self.record_type_id)
        except ValueError as exc:
            raise ViewTypeValidationError(str(exc)) from exc
        object.__setattr__(self, "record_type_id", record_type_id)


@dataclass(frozen=True, slots=True)
class PluginViewFileSubject:
    kind: str
    media_type: str
    extensions: tuple[str, ...]
    magic: str
    max_bytes: int

    def __post_init__(self):
        if (
            self.kind != "file_version"
            or type(self.media_type) is not str
            or len(self.media_type) > 127
            or not re.fullmatch(r"[a-z0-9][a-z0-9.+_-]*/[a-z0-9][a-z0-9.+_-]*", self.media_type)
        ):
            raise ViewTypeValidationError("File previews require an exact media type.")
        extensions = _bounded_sequence(
            "preview extensions", self.extensions, maximum_items=8, require_non_empty=True
        )
        if any(
            type(ext) is not str
            or len(ext) > 64
            or not re.fullmatch(r"(?:\.[a-z0-9][a-z0-9_-]*)+", ext)
            for ext in extensions
        ):
            raise ViewTypeValidationError("File previews require literal lowercase extensions.")
        _reject_duplicates("preview extensions", tuple(extensions))
        object.__setattr__(self, "extensions", tuple(sorted(extensions)))
        if (
            type(self.magic) is not str
            or not re.fullmatch(r"[ -~]{1,64}", self.magic)
            or type(self.max_bytes) is not int
            or not len(self.magic) <= self.max_bytes <= 16 * 1024 * 1024
        ):
            raise ViewTypeValidationError("File preview prefix or size limit is invalid.")

    def manifest_value(self):
        return {
            "kind": self.kind,
            "media_type": self.media_type,
            "extensions": list(self.extensions),
            "magic": self.magic,
            "max_bytes": self.max_bytes,
        }


@dataclass(frozen=True, slots=True)
class PluginViewOperationDeclaration:
    operation_id: str
    provider_id: str
    capability_name: str
    contract_reference: CapabilityContractReference

    def __post_init__(self) -> None:
        for name in ("operation_id", "provider_id", "capability_name"):
            object.__setattr__(self, name, _view_identifier(name, getattr(self, name)))
        if type(self.contract_reference) is not CapabilityContractReference:
            raise ViewTypeValidationError("view operation requires an exact contract reference.")
        if not self.contract_reference.contract_id.startswith(self.capability_name + "."):
            raise ViewTypeValidationError("view operation contract must match its capability.")


@dataclass(frozen=True, slots=True)
class PluginViewToolResultAccessDeclaration:
    provider_id: str
    capability_name: str
    contract_reference: CapabilityContractReference
    response_field: str

    def __post_init__(self):
        for name in ("provider_id", "capability_name", "response_field"):
            object.__setattr__(self, name, _view_identifier(name, getattr(self, name)))
        if type(
            self.contract_reference
        ) is not CapabilityContractReference or not self.contract_reference.contract_id.startswith(
            self.capability_name + "."
        ):
            raise ViewTypeValidationError("tool-result view requires an exact contract.")


def tool_result_access_manifest_value(access):
    return {
        "provider_id": access.provider_id,
        "capability_name": access.capability_name,
        "response_field": access.response_field,
        "contract_reference": capability_contract_reference_manifest_value(
            access.contract_reference
        ),
    }


@dataclass(frozen=True, slots=True)
class PluginViewAgentAccess:
    """Names of the two app-owned capability contracts in this exact manifest."""

    describe: str
    propose: str

    def __post_init__(self) -> None:
        try:
            for value in (self.describe, self.propose):
                _validate_versioned_identifier("app Agent contract", value)
        except CapabilityContractDeclarationValidationError as exc:
            raise ViewTypeValidationError(str(exc)) from exc
        if self.describe == self.propose:
            raise ViewTypeValidationError("Inspection and preview require distinct contracts.")

    def manifest_value(self) -> dict[str, str]:
        return {"describe": self.describe, "propose": self.propose}

    def validate_contracts(self, packages: Sequence[CapabilityContractPackage]) -> None:
        # Only an opt-in workspace needs the model's portable, bounded schema language.
        from branespace.kernel.domain.tools.agent.declarations.arguments import (
            AgentToolArgumentsSchema,
        )
        from branespace.kernel.domain.tools.agent.values.json_values import bounded_text
        from branespace.kernel.domain.tools.agent.values.primitives import (
            AgentToolContractValidationError,
        )

        owned = {package.contract_id: package for package in packages}
        if self.describe not in owned or self.propose not in owned:
            raise ViewTypeValidationError("App Agent access requires same-manifest contracts.")
        try:
            for identity in (self.describe, self.propose):
                package = owned[identity]
                bounded_text(package.semantic_profile.document, 2048, minimum=1)
                AgentToolArgumentsSchema(package.request_schema.schema)
                response = AgentToolArgumentsSchema(package.response_schema.schema)
                if identity == self.propose:
                    response.validate_arguments({"status": "previewed"})
        except AgentToolContractValidationError as exc:
            raise ViewTypeValidationError(
                "App Agent contracts require bounded object schemas, a tool description of at most "
                "2048 UTF-8 bytes and a preview acknowledgement."
            ) from exc


@dataclass(frozen=True, slots=True)
class PluginViewTypeDeclaration:
    view_type_id: str
    title: str
    description: str
    script_path: str
    record_access: tuple[PluginViewRecordAccessDeclaration, ...]
    style_path: str | None = None
    bridge_version: int = 1
    placement: str = "workspace"
    operation_access: tuple[PluginViewOperationDeclaration, ...] = ()
    subject_access: tuple[PluginViewSubjectAccessDeclaration | PluginViewFileSubject, ...] = ()
    tool_result_access: PluginViewToolResultAccessDeclaration | None = None
    file_access: tuple[str, ...] = ()
    worker_access: bool = False
    resources: tuple[PluginViewResourceDeclaration, ...] = ()
    agent_access: PluginViewAgentAccess | None = None

    def __post_init__(self) -> None:
        if type(self.bridge_version) is not int or self.bridge_version not in (1, 2, 3, 4, 5, 6, 7):
            raise ViewTypeValidationError("view_types.bridge_version is unsupported.")
        if self.placement not in ("workspace", "system.module", "contextual"):
            raise ViewTypeValidationError("view_types.placement is unsupported.")
        if (self.bridge_version in (3, 4, 7)) != (self.placement == "contextual"):
            raise ViewTypeValidationError(
                "Contextual bridges require contextual placement exclusively."
            )
        if self.bridge_version in (5, 6) and self.placement != "workspace":
            raise ViewTypeValidationError("Application views require workspace placement.")
        if self.bridge_version == 6:
            if type(self.agent_access) is not PluginViewAgentAccess:
                raise ViewTypeValidationError("v6 requires two declared app Agent contracts.")
        elif self.agent_access is not None:
            raise ViewTypeValidationError("App Agent access requires v6.")
        files = _bounded_sequence("view_types.file_access", self.file_access, maximum_items=3)
        if any(type(item) is not str or item not in ("open", "save", "export") for item in files):
            raise ViewTypeValidationError("view_types.file_access is unsupported.")
        _reject_duplicates("view_types.file_access", files)
        if type(self.worker_access) is not bool:
            raise ViewTypeValidationError("view_types.worker_access must be a boolean.")
        resources = _bounded_sequence(
            "view_types.resources", self.resources, maximum_items=MAX_PLUGIN_VIEW_RESOURCES
        )
        if not all(type(item) is PluginViewResourceDeclaration for item in resources):
            raise ViewTypeValidationError("view_types.resources is invalid.")
        _reject_duplicates("view resource ids", tuple(item.resource_id for item in resources))
        if self.bridge_version not in (5, 6) and (files or self.worker_access or resources):
            raise ViewTypeValidationError("file_access, worker_access and resources require v5.")
        if not self.worker_access and any(item.kind == "worker" for item in resources):
            raise ViewTypeValidationError("worker resources require worker_access.")
        object.__setattr__(self, "file_access", tuple(sorted(files)))
        object.__setattr__(self, "resources", tuple(sorted(resources, key=lambda r: r.resource_id)))
        if self.bridge_version == 4:
            if (
                type(self.tool_result_access) is not PluginViewToolResultAccessDeclaration
                or self.record_access
                or self.subject_access
                or self.operation_access
            ):
                raise ViewTypeValidationError(
                    "v4 permits only one tool-result subject and no effects."
                )
        elif self.tool_result_access is not None:
            raise ViewTypeValidationError("tool_result_access requires v4.")
        if self.bridge_version == 1 and (self.placement != "workspace" or self.operation_access):
            raise ViewTypeValidationError("v1 views cannot declare module placement or operations.")
        subjects = _bounded_sequence(
            "view_types.subject_access",
            self.subject_access,
            maximum_items=MAX_PLUGIN_VIEW_SUBJECT_ACCESS,
            require_non_empty=self.bridge_version in (3, 7),
        )
        if self.bridge_version == 7:
            if (
                len(subjects) != 1
                or type(subjects[0]) is not PluginViewFileSubject
                or self.record_access
                or self.operation_access
            ):
                raise ViewTypeValidationError("v7 permits only one file subject and no effects.")
            object.__setattr__(self, "subject_access", tuple(subjects))
        elif subjects:
            if self.bridge_version != 3 or not all(
                type(item) is PluginViewSubjectAccessDeclaration for item in subjects
            ):
                raise ViewTypeValidationError("Record subjects require the v3 contextual profile.")
            _reject_duplicates(
                "view_types.subject_access record_type_id",
                tuple(item.record_type_id for item in subjects),
            )
            object.__setattr__(
                self,
                "subject_access",
                tuple(sorted(subjects, key=lambda item: item.record_type_id)),
            )
        operations = _bounded_sequence(
            "view_types.operation_access",
            self.operation_access,
            maximum_items=MAX_PLUGIN_VIEW_OPERATION_ACCESS,
        )
        if not all(type(item) is PluginViewOperationDeclaration for item in operations):
            raise ViewTypeValidationError("view_types.operation_access is invalid.")
        _reject_duplicates("view operation ids", tuple(item.operation_id for item in operations))
        object.__setattr__(
            self, "operation_access", tuple(sorted(operations, key=lambda item: item.operation_id))
        )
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
        _reject_duplicates(
            "view resource and entry asset paths",
            (script_path,)
            + ((style_path,) if style_path is not None else ())
            + tuple(resource.path for resource in resources),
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
        subject_type_ids = {
            subject.record_type_id for subject in subjects if subject.kind == "domain_record"
        }
        readable_type_ids = {
            access.record_type_id
            for access in record_access
            if ViewRecordOperation.READ in access.operations
        }
        if not subject_type_ids.issubset(readable_type_ids):
            raise ViewTypeValidationError(
                "view_types.subject_access requires matching read access."
            )
        if self.bridge_version == 3:
            if {access.record_type_id for access in record_access} != subject_type_ids:
                raise ViewTypeValidationError(
                    "contextual record_access must match subject_access exactly."
                )
            if any(
                operation not in (ViewRecordOperation.READ, ViewRecordOperation.PROPOSE_UPDATE)
                for access in record_access
                for operation in access.operations
            ):
                raise ViewTypeValidationError(
                    "contextual record_access permits only read and propose_update."
                )
        for access in record_access:
            if ViewRecordOperation.PROPOSE_UPDATE in access.operations and (
                self.bridge_version != 3 or access.record_type_id not in subject_type_ids
            ):
                raise ViewTypeValidationError(
                    "propose_update requires a matching v3 contextual subject and read access."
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
    plugin_id: str | None = None,
    provided_contracts: Mapping[str, tuple[CapabilityContractReference, ...]] | None = None,
    owned_contracts: Sequence[CapabilityContractPackage] = (),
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
        if declaration.agent_access is not None:
            declaration.agent_access.validate_contracts(owned_contracts)
        if declaration.tool_result_access is not None:
            access = declaration.tool_result_access
            if (
                plugin_id is None
                or not access.provider_id.startswith(plugin_id + ".")
                or access.contract_reference.steward_plugin_id != plugin_id
                or access.contract_reference
                not in (provided_contracts or {}).get(access.capability_name, ())
            ):
                raise ViewTypeValidationError(
                    "tool-result views require a same-plugin provided contract."
                )
        for operation in declaration.operation_access:
            if plugin_id is None or not operation.provider_id.startswith(plugin_id + "."):
                raise ViewTypeValidationError("view operations must name same-plugin providers.")
            if operation.contract_reference not in (provided_contracts or {}).get(
                operation.capability_name, ()
            ):
                raise ViewTypeValidationError(
                    "view operations must reference a same-manifest provided contract."
                )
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
        selected_paths = (
            (declaration.script_path,)
            + ((declaration.style_path,) if declaration.style_path is not None else ())
            + tuple(resource.path for resource in declaration.resources)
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
    if declaration.bridge_version >= 2:
        value.update(
            bridge_version=declaration.bridge_version,
            placement=declaration.placement,
            operation_access=[
                view_operation_manifest_value(item) for item in declaration.operation_access
            ],
        )
    if declaration.bridge_version == 4:
        value["tool_result_access"] = tool_result_access_manifest_value(
            declaration.tool_result_access
        )
    if declaration.bridge_version == 3:
        value["subject_access"] = [
            {"kind": access.kind, "record_type_id": access.record_type_id}
            for access in declaration.subject_access
        ]
    if declaration.bridge_version == 7:
        value["subject_access"] = [declaration.subject_access[0].manifest_value()]
    if declaration.agent_access is not None:
        value["agent_access"] = declaration.agent_access.manifest_value()
    if declaration.bridge_version in (5, 6):
        value.update(
            file_access=list(declaration.file_access),
            worker_access=declaration.worker_access,
            resources=[
                {"resource_id": item.resource_id, "path": item.path, "kind": item.kind}
                for item in declaration.resources
            ],
        )
    return value


def view_operation_manifest_value(operation: PluginViewOperationDeclaration) -> dict[str, Any]:
    return {
        "operation_id": operation.operation_id,
        "provider_id": operation.provider_id,
        "capability_name": operation.capability_name,
        "contract_reference": capability_contract_reference_manifest_value(
            operation.contract_reference
        ),
    }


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
    if "subject_access" in mapping and mapping.get("bridge_version", 1) not in (3, 7):
        raise ViewTypeValidationError("subject_access requires a contextual subject bridge.")
    if "agent_access" in mapping and mapping.get("bridge_version") != 6:
        raise ViewTypeValidationError("App Agent access requires v6.")
    if mapping.get("bridge_version", 1) not in (5, 6) and any(
        key in mapping for key in ("file_access", "worker_access", "resources")
    ):
        raise ViewTypeValidationError("file_access, worker_access and resources require v5.")
    if mapping.get("bridge_version", 1) == 1 and any(
        key in mapping for key in ("bridge_version", "placement", "operation_access")
    ):
        raise ViewTypeValidationError("v1 declarations must retain their original closed grammar.")
    return PluginViewTypeDeclaration(
        view_type_id=mapping["view_type_id"],
        title=mapping["title"],
        description=mapping["description"],
        script_path=mapping["script_path"],
        style_path=mapping.get("style_path"),
        bridge_version=mapping.get("bridge_version", 1),
        placement=mapping.get("placement", "workspace"),
        agent_access=(
            PluginViewAgentAccess(
                **_closed_mapping(
                    "view_types.agent_access",
                    mapping["agent_access"],
                    required={"describe", "propose"},
                    allowed={"describe", "propose"},
                )
            )
            if "agent_access" in mapping
            else None
        ),
        file_access=tuple(
            _bounded_sequence(
                "view_types.file_access", mapping.get("file_access", ()), maximum_items=3
            )
        ),
        worker_access=mapping.get("worker_access", False),
        resources=tuple(
            _parse_view_resource(item)
            for item in _bounded_sequence(
                "view_types.resources",
                mapping.get("resources", ()),
                maximum_items=MAX_PLUGIN_VIEW_RESOURCES,
            )
        ),
        tool_result_access=(
            _parse_tool_result_access(mapping["tool_result_access"])
            if "tool_result_access" in mapping
            else None
        ),
        subject_access=tuple(
            _parse_view_subject_access(item)
            for item in _bounded_sequence(
                "view_types.subject_access",
                mapping.get("subject_access", ()),
                maximum_items=MAX_PLUGIN_VIEW_SUBJECT_ACCESS,
            )
        ),
        operation_access=tuple(
            _parse_view_operation(item)
            for item in _bounded_sequence(
                "view_types.operation_access",
                mapping.get("operation_access", ()),
                maximum_items=MAX_PLUGIN_VIEW_OPERATION_ACCESS,
            )
        ),
        record_access=tuple(
            _parse_view_record_access(item)
            for item in _bounded_sequence(
                "view_types.record_access",
                mapping["record_access"],
                maximum_items=MAX_PLUGIN_VIEW_RECORD_ACCESS,
            )
        ),
    )


def _parse_view_operation(value: Any) -> PluginViewOperationDeclaration:
    mapping = _closed_mapping(
        "view operation", value, required=_OPERATION_FIELDS, allowed=_OPERATION_FIELDS
    )
    try:
        references = parse_capability_contract_references(
            [mapping["contract_reference"]],
            field_name="view operation contract",
        )
    except CapabilityContractDeclarationValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc
    return PluginViewOperationDeclaration(
        operation_id=mapping["operation_id"],
        provider_id=mapping["provider_id"],
        capability_name=mapping["capability_name"],
        contract_reference=references[0],
    )


def _parse_view_resource(value: Any) -> PluginViewResourceDeclaration:
    fields = frozenset({"resource_id", "path", "kind"})
    mapping = _closed_mapping("view resource", value, required=fields, allowed=fields)
    return PluginViewResourceDeclaration(**mapping)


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


def _parse_view_subject_access(
    value: Any,
) -> PluginViewSubjectAccessDeclaration | PluginViewFileSubject:
    if isinstance(value, Mapping) and value.get("kind") == "file_version":
        fields = {"kind", "media_type", "extensions", "magic", "max_bytes"}
        return PluginViewFileSubject(
            **_closed_mapping("file_version", value, required=fields, allowed=fields)
        )
    mapping = _closed_mapping(
        "view_types.subject_access item",
        value,
        required=PLUGIN_VIEW_SUBJECT_ACCESS_FIELDS,
        allowed=PLUGIN_VIEW_SUBJECT_ACCESS_FIELDS,
    )
    return PluginViewSubjectAccessDeclaration(
        kind=mapping["kind"], record_type_id=mapping["record_type_id"]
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
    "MAX_PLUGIN_VIEW_APPLICATION_SCRIPT_BYTES",
    "MAX_PLUGIN_VIEW_DESCRIPTION_BYTES",
    "MAX_PLUGIN_VIEW_RECORD_ACCESS",
    "MAX_PLUGIN_VIEW_RESOURCE_BYTES",
    "MAX_PLUGIN_VIEW_RESOURCES",
    "MAX_PLUGIN_VIEW_SUBJECT_ACCESS",
    "MAX_PLUGIN_VIEW_SCRIPT_BYTES",
    "MAX_PLUGIN_VIEW_STYLE_BYTES",
    "MAX_PLUGIN_VIEW_TITLE_BYTES",
    "MAX_PLUGIN_VIEW_TYPES",
    "MAX_PLUGIN_VIEW_TYPE_CATALOG_BYTES",
    "PLUGIN_VIEW_RECORD_ACCESS_FIELDS",
    "PLUGIN_VIEW_SUBJECT_ACCESS_FIELDS",
    "PLUGIN_VIEW_TYPE_FIELDS",
    "PLUGIN_VIEW_TYPE_REQUIRED_FIELDS",
    "PluginViewRecordAccessDeclaration",
    "PluginViewResourceDeclaration",
    "PluginViewSubjectAccessDeclaration",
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


def _parse_tool_result_access(value):
    fields = frozenset({"provider_id", "capability_name", "contract_reference", "response_field"})
    mapping = _closed_mapping("tool_result_access", value, required=fields, allowed=fields)
    try:
        references = parse_capability_contract_references(
            [mapping["contract_reference"]], field_name="tool-result view contract"
        )
    except CapabilityContractDeclarationValidationError as exc:
        raise ViewTypeValidationError(str(exc)) from exc
    return PluginViewToolResultAccessDeclaration(
        provider_id=mapping["provider_id"],
        capability_name=mapping["capability_name"],
        contract_reference=references[0],
        response_field=mapping["response_field"],
    )
