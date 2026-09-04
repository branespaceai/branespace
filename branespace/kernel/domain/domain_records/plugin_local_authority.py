from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME = "domain.records.plugin_local_authority"
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID = (
    "ai.branespace.core.domain_records"
)
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID = "domain.records.plugin_local_authority.v1"
# Filled from the exact inert steward package in plugins/core.domain_records.
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST = (
    "sha256:9339153c49f43713e4b1763ac8a694f41bcee230029726f6a5132167e664e510"
)
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID = (
    "domain.records.plugin_local_authority.request.v1"
)
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID = (
    "domain.records.plugin_local_authority.response.v1"
)
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID = (
    "domain.records.plugin_local_authority_scope.v1"
)
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS = RiskClass.HIGH

DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCHEMA_VERSION = 1
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND = "plugin_local_provider"
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS = "local_runtime"
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS = "local_process"
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS = frozenset(
    {
        "query",
        "read",
        "semantic_snapshot",
        "create",
        "replace",
        "tombstone",
        "inspect_action",
    }
)
DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SETTINGS_SELECTION_KINDS = frozenset(
    {"default_without_record", "revision"}
)

MAX_DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_JSON_SAFE_INTEGER = 9_007_199_254_740_991

_SCOPE_FIELDS = frozenset(
    {
        "schema_version",
        "declaring_plugin_id",
        "plugin_version",
        "manifest_digest",
        "runtime_artifact_revision",
        "settings",
        "authority_kind",
        "mode_id",
        "provider_id",
        "provider_plugin_id",
        "provider_class",
        "data_egress_class",
        "database_binding_digest",
        "migration_binding_digest",
        "authority_declaration_digest",
        "record_declaration_set_digest",
        "operations",
    }
)
_SETTINGS_FIELDS = {
    "default_without_record": frozenset({"kind"}),
    "revision": frozenset({"kind", "revision"}),
}
_OPERATION_SEAL_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "operation_nonce",
        "operation",
        "deadline_unix_ms",
        "request_digest",
        "grant",
    }
)
_GRANT_FIELDS = frozenset(
    {
        "caller_plugin_id",
        "capability_name",
        "risk_class",
        "authority_scope_schema_id",
        "authority_scope_digest",
    }
)

_IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
_VERSION_PATTERN = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


class DomainRecordPluginLocalAuthorityContractValidationError(ValueError):
    """Raised when plugin-local authority data violates the closed v1 contract."""


@dataclass(frozen=True, slots=True, repr=False)
class DomainRecordPluginLocalAuthorityScope:
    """Content-free grant scope for one exact plugin-local record authority."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_domain_record_plugin_local_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> DomainRecordPluginLocalAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        declaring_plugin_id: str,
        plugin_version: str,
        manifest_digest: str,
        runtime_artifact_revision: str,
        settings: Mapping[str, Any],
        mode_id: str,
        provider_id: str,
        provider_plugin_id: str,
        database_binding_digest: str,
        migration_binding_digest: str,
        authority_declaration_digest: str,
        record_declaration_set_digest: str,
    ) -> DomainRecordPluginLocalAuthorityScope:
        return cls(
            {
                "schema_version": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCHEMA_VERSION,
                "declaring_plugin_id": declaring_plugin_id,
                "plugin_version": plugin_version,
                "manifest_digest": manifest_digest,
                "runtime_artifact_revision": runtime_artifact_revision,
                "settings": settings,
                "authority_kind": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND,
                "mode_id": mode_id,
                "provider_id": provider_id,
                "provider_plugin_id": provider_plugin_id,
                "provider_class": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS,
                "data_egress_class": (DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS),
                "database_binding_digest": database_binding_digest,
                "migration_binding_digest": migration_binding_digest,
                "authority_declaration_digest": authority_declaration_digest,
                "record_declaration_set_digest": record_declaration_set_digest,
                "operations": sorted(DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS),
            }
        )

    @property
    def schema_id(self) -> str:
        return DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return domain_record_plugin_local_authority_scope_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class DomainRecordPluginLocalAuthorityOperationSeal:
    """One-operation binding to an exact scoped grant and logical request digest."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_domain_record_plugin_local_authority_operation_seal_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> DomainRecordPluginLocalAuthorityOperationSeal:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        scope: DomainRecordPluginLocalAuthorityScope,
        grant: ScopedPermissionGrant,
        operation_id: str,
        operation_nonce: str,
        operation: str,
        deadline_unix_ms: int,
        request_digest: str,
    ) -> DomainRecordPluginLocalAuthorityOperationSeal:
        _validate_scope_and_grant(scope=scope, grant=grant)
        return cls(
            {
                "schema_version": DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCHEMA_VERSION,
                "operation_id": operation_id,
                "operation_nonce": operation_nonce,
                "operation": operation,
                "deadline_unix_ms": deadline_unix_ms,
                "request_digest": request_digest,
                "grant": _grant_payload(grant),
            }
        )

    @property
    def operation_id(self) -> str:
        return self.payload["operation_id"]

    @property
    def operation_nonce(self) -> str:
        return self.payload["operation_nonce"]

    @property
    def operation(self) -> str:
        return self.payload["operation"]


def validate_domain_record_plugin_local_authority_scope_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = _json_object(payload, "plugin-local domain-record authority scope")
    _exact_fields(value, _SCOPE_FIELDS, "plugin-local domain-record authority scope")
    _schema_version(value["schema_version"], "authority scope")
    for field_name in (
        "declaring_plugin_id",
        "mode_id",
        "provider_id",
        "provider_plugin_id",
    ):
        _identifier(field_name, value[field_name])
    _version("plugin_version", value["plugin_version"])
    for field_name in (
        "manifest_digest",
        "runtime_artifact_revision",
        "database_binding_digest",
        "migration_binding_digest",
        "authority_declaration_digest",
        "record_declaration_set_digest",
    ):
        _digest(field_name, value[field_name])
    _settings(value["settings"])
    if value["authority_kind"] != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record authority kind is invalid."
        )
    if value["provider_class"] != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record provider class is invalid."
        )
    if value["data_egress_class"] != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record data egress class is invalid."
        )
    if value["provider_plugin_id"] != value["declaring_plugin_id"]:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record provider must belong to the declaring plugin."
        )
    operations = value["operations"]
    if (
        isinstance(operations, str | bytes | bytearray)
        or not isinstance(operations, Sequence)
        or tuple(operations) != tuple(sorted(DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS))
    ):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record authority operations are invalid."
        )
    return freeze_json_like(value)


def domain_record_plugin_local_authority_scope_digest(
    scope: DomainRecordPluginLocalAuthorityScope,
) -> str:
    if type(scope) is not DomainRecordPluginLocalAuthorityScope:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "scope must be a DomainRecordPluginLocalAuthorityScope."
        )
    return scoped_authority_scope_digest(scope.payload)


def validate_domain_record_plugin_local_authority_operation_seal_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = _json_object(payload, "plugin-local domain-record operation seal")
    _exact_fields(value, _OPERATION_SEAL_FIELDS, "plugin-local domain-record operation seal")
    _schema_version(value["schema_version"], "operation seal")
    _uuid("operation_id", value["operation_id"])
    _uuid("operation_nonce", value["operation_nonce"])
    if value["operation_nonce"] == value["operation_id"]:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record operation nonce must differ from operation id."
        )
    _operation(value["operation"])
    _positive_json_safe_integer("deadline_unix_ms", value["deadline_unix_ms"])
    _digest("request_digest", value["request_digest"])
    _validate_grant_payload(value["grant"])
    return freeze_json_like(value)


def validate_domain_record_plugin_local_authority_operation_seal_binding(
    seal: DomainRecordPluginLocalAuthorityOperationSeal,
    *,
    scope: DomainRecordPluginLocalAuthorityScope,
    grant: ScopedPermissionGrant,
    operation_id: str,
    operation_nonce: str,
    operation: str,
    deadline_unix_ms: int,
    request_digest: str,
) -> None:
    if type(seal) is not DomainRecordPluginLocalAuthorityOperationSeal:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "seal must be a DomainRecordPluginLocalAuthorityOperationSeal."
        )
    _validate_scope_and_grant(scope=scope, grant=grant)
    expected = DomainRecordPluginLocalAuthorityOperationSeal.from_parts(
        scope=scope,
        grant=grant,
        operation_id=operation_id,
        operation_nonce=operation_nonce,
        operation=operation,
        deadline_unix_ms=deadline_unix_ms,
        request_digest=request_digest,
    )
    if to_json_compatible(seal.payload) != to_json_compatible(expected.payload):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record operation seal does not match the operation binding."
        )


def _validate_scope_and_grant(
    *,
    scope: DomainRecordPluginLocalAuthorityScope,
    grant: ScopedPermissionGrant,
) -> None:
    if type(scope) is not DomainRecordPluginLocalAuthorityScope:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "scope must be a DomainRecordPluginLocalAuthorityScope."
        )
    if type(grant) is not ScopedPermissionGrant:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "grant must be a ScopedPermissionGrant."
        )
    if (
        grant.caller_plugin_id != scope.payload["declaring_plugin_id"]
        or grant.capability_name != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME
        or grant.risk_class is not DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS
        or grant.authority_scope_schema_id != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID
        or grant.authority_scope_digest != scope.digest
    ):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "scoped permission grant does not match the plugin-local authority scope."
        )


def _grant_payload(grant: ScopedPermissionGrant) -> dict[str, Any]:
    return {
        "caller_plugin_id": grant.caller_plugin_id,
        "capability_name": grant.capability_name,
        "risk_class": grant.risk_class.value,
        "authority_scope_schema_id": grant.authority_scope_schema_id,
        "authority_scope_digest": grant.authority_scope_digest,
    }


def _validate_grant_payload(value: Any) -> Mapping[str, Any]:
    grant = _json_object(value, "plugin-local domain-record operation grant")
    _exact_fields(grant, _GRANT_FIELDS, "plugin-local domain-record operation grant")
    _identifier("grant.caller_plugin_id", grant["caller_plugin_id"])
    if grant["capability_name"] != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record operation grant capability is invalid."
        )
    if grant["risk_class"] != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS.value:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record operation grant risk is invalid."
        )
    if grant["authority_scope_schema_id"] != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record operation grant scope schema is invalid."
        )
    _digest("grant.authority_scope_digest", grant["authority_scope_digest"])
    return grant


def _settings(value: Any) -> Mapping[str, Any]:
    settings = _json_object(value, "plugin-local domain-record settings selection")
    kind = settings.get("kind")
    if (
        type(kind) is not str
        or kind not in DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SETTINGS_SELECTION_KINDS
    ):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record settings selection kind is invalid."
        )
    _exact_fields(
        settings,
        _SETTINGS_FIELDS[kind],
        "plugin-local domain-record settings selection",
    )
    if kind == "revision":
        _bounded_unpadded_string("settings.revision", settings["revision"])
    return settings


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"{field_name} must be an object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"{field_name} must be an object."
        )
    return compatible


def _exact_fields(value: Mapping[str, Any], expected: frozenset[str], field_name: str) -> None:
    if frozenset(value) != expected:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"{field_name} fields are invalid."
        )


def _schema_version(value: Any, field_name: str) -> None:
    if type(value) is not int or value != DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCHEMA_VERSION:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} schema version is unsupported."
        )


def _identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        ) from exc
    if len(encoded) > 255:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    return value


def _version(field_name: str, value: Any) -> str:
    if type(value) is not str or _VERSION_PATTERN.fullmatch(value) is None:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    if len(value.encode("utf-8")) > 255:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    return value


def _bounded_unpadded_string(field_name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        ) from exc
    if len(encoded) > 255:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    return value


def _digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    return value


def _uuid(field_name: str, value: Any) -> str:
    try:
        return validate_domain_record_uuid(field_name, value)
    except DomainRecordValidationError as exc:
        raise DomainRecordPluginLocalAuthorityContractValidationError(str(exc)) from exc


def _operation(value: Any) -> str:
    if type(value) is not str or value not in DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS:
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            "plugin-local domain-record operation is unsupported."
        )
    return value


def _positive_json_safe_integer(field_name: str, value: Any) -> int:
    if (
        type(value) is not int
        or not 1 <= value <= MAX_DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_JSON_SAFE_INTEGER
    ):
        raise DomainRecordPluginLocalAuthorityContractValidationError(
            f"plugin-local domain-record {field_name} is invalid."
        )
    return value


__all__ = (
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_DATA_EGRESS_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_KIND",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_OPERATIONS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_PROVIDER_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUEST_SCHEMA_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_RESPONSE_SCHEMA_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SCOPE_SCHEMA_ID",
    "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_SETTINGS_SELECTION_KINDS",
    "DomainRecordPluginLocalAuthorityContractValidationError",
    "DomainRecordPluginLocalAuthorityOperationSeal",
    "DomainRecordPluginLocalAuthorityScope",
    "domain_record_plugin_local_authority_scope_digest",
    "validate_domain_record_plugin_local_authority_operation_seal_binding",
    "validate_domain_record_plugin_local_authority_operation_seal_payload",
    "validate_domain_record_plugin_local_authority_scope_payload",
)
