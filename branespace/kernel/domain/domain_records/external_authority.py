from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions._domain_record_validation import (
    DomainRecordValidationError,
    validate_domain_record_declaration_digest,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME = "domain.records.external_authority"
DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.domain_records"
DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID = "domain.records.external_authority.v1"
DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST = (
    "sha256:cd4afa70d0d3e3e1216df2231a26f78f43e919317a11c953b27edcd7077100b8"
)
DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID = "domain.records.external_authority.request.v1"
DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID = (
    "domain.records.external_authority.response.v1"
)
DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID = "domain.records.external_authority_scope.v1"
DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS = RiskClass.HIGH

DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCHEMA_VERSION = 1
DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS = "user_owned_remote"
DOMAIN_RECORD_EXTERNAL_AUTHORITY_OPERATIONS = frozenset(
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

_MUTATION_OPERATIONS = frozenset({"create", "replace", "tombstone"})
_TYPE_OPERATIONS = frozenset({"query", "read", *_MUTATION_OPERATIONS})
_REQUEST_FIELDS = {
    "query": frozenset(
        {"schema_version", "operation", "record_type_id", "declaration_digest", "limit"}
    ),
    "read": frozenset(
        {
            "schema_version",
            "operation",
            "record_type_id",
            "declaration_digest",
            "record_id",
        }
    ),
    "semantic_snapshot": frozenset({"schema_version", "operation", "limit"}),
    "create": frozenset(
        {
            "schema_version",
            "operation",
            "record_type_id",
            "declaration_digest",
            "action_id",
            "request_digest",
            "document_json",
        }
    ),
    "replace": frozenset(
        {
            "schema_version",
            "operation",
            "record_type_id",
            "declaration_digest",
            "action_id",
            "request_digest",
            "record_id",
            "expected_revision",
            "document_json",
        }
    ),
    "tombstone": frozenset(
        {
            "schema_version",
            "operation",
            "record_type_id",
            "declaration_digest",
            "action_id",
            "request_digest",
            "record_id",
            "expected_revision",
        }
    ),
    "inspect_action": frozenset({"schema_version", "operation", "action_id", "request_digest"}),
}
_RESPONSE_COMMON_FIELDS = frozenset(
    {"schema_version", "operation", "corpus_revision", "provider_trace"}
)
_RECORD_REQUIRED_FIELDS = frozenset(
    {
        "record_type_id",
        "declaration_digest",
        "record_id",
        "revision",
        "version_brane_id",
        "content_digest",
        "lifecycle_state",
        "created_sequence",
        "created_at",
        "changed_sequence",
        "changed_at",
    }
)
_RECORD_FIELDS = _RECORD_REQUIRED_FIELDS | frozenset({"document_json"})
_PROVIDER_TRACE_FIELDS = frozenset(
    {"provider_id", "provider_plugin_id", "request_schema", "response_schema"}
)
_MUTATION_RESULT_STATES = frozenset(
    {
        "created",
        "updated",
        "tombstoned",
        "not_found",
        "revision_conflict",
        "already_tombstoned",
        "idempotency_conflict",
    }
)
_INSPECTION_STATES = frozenset({"missing", "pending", "completed", "failed"})
_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
_IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")

_MAX_CURSOR_BYTES = 4_096
_MAX_DOCUMENT_BYTES = 65_536
_MAX_RESPONSE_RECORD_BYTES = 4_194_304
_MAX_QUERY_RECORDS = 50
_MAX_SEMANTIC_RECORDS = 257


class DomainRecordExternalAuthorityContractValidationError(ValueError):
    """Raised when external domain-record payloads violate the closed v1 contract."""


@dataclass(frozen=True, slots=True, repr=False)
class DomainRecordExternalAuthorityRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_domain_record_external_authority_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> DomainRecordExternalAuthorityRequest:
        return cls(payload)

    @property
    def operation(self) -> str:
        return self.payload["operation"]


@dataclass(frozen=True, slots=True, repr=False)
class DomainRecordExternalAuthorityResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", _validate_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> DomainRecordExternalAuthorityResponse:
        return cls(payload)

    @property
    def operation(self) -> str:
        return self.payload["operation"]


@dataclass(frozen=True, slots=True, repr=False)
class DomainRecordExternalAuthorityScope:
    """Exact host-derived grant scope for one external record authority."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_domain_record_external_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> DomainRecordExternalAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        declaring_plugin_id: str,
        plugin_version: str,
        manifest_digest: str,
        runtime_artifact_revision: str,
        settings_revision: str,
        mode_id: str,
        provider_id: str,
        provider_plugin_id: str,
        connection_type_id: str,
        connection_type_digest: str,
        connection_binding_digest: str,
        authority_declaration_digest: str,
        record_declaration_set_digest: str,
    ) -> DomainRecordExternalAuthorityScope:
        return cls(
            {
                "schema_version": DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCHEMA_VERSION,
                "declaring_plugin_id": declaring_plugin_id,
                "plugin_version": plugin_version,
                "manifest_digest": manifest_digest,
                "runtime_artifact_revision": runtime_artifact_revision,
                "settings_revision": settings_revision,
                "mode_id": mode_id,
                "provider_id": provider_id,
                "provider_plugin_id": provider_plugin_id,
                "data_egress_class": DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
                "connection_type_id": connection_type_id,
                "connection_type_digest": connection_type_digest,
                "connection_binding_digest": connection_binding_digest,
                "authority_declaration_digest": authority_declaration_digest,
                "record_declaration_set_digest": record_declaration_set_digest,
                "operations": sorted(DOMAIN_RECORD_EXTERNAL_AUTHORITY_OPERATIONS),
            }
        )

    @property
    def schema_id(self) -> str:
        return DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return scoped_authority_scope_digest(self.payload)


_SCOPE_FIELDS = frozenset(
    {
        "schema_version",
        "declaring_plugin_id",
        "plugin_version",
        "manifest_digest",
        "runtime_artifact_revision",
        "settings_revision",
        "mode_id",
        "provider_id",
        "provider_plugin_id",
        "data_egress_class",
        "connection_type_id",
        "connection_type_digest",
        "connection_binding_digest",
        "authority_declaration_digest",
        "record_declaration_set_digest",
        "operations",
    }
)


def validate_domain_record_external_authority_scope_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = _json_object(payload, "external domain-record authority scope")
    if frozenset(value) != _SCOPE_FIELDS:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record authority scope fields are invalid."
        )
    _schema_version(value["schema_version"], "external domain-record authority scope")
    for field_name in (
        "declaring_plugin_id",
        "mode_id",
        "provider_id",
        "provider_plugin_id",
        "connection_type_id",
    ):
        _identifier(field_name, value[field_name])
    _unpadded_string("plugin_version", value["plugin_version"])
    _unpadded_string("settings_revision", value["settings_revision"])
    for field_name in (
        "manifest_digest",
        "runtime_artifact_revision",
        "connection_type_digest",
        "connection_binding_digest",
        "authority_declaration_digest",
        "record_declaration_set_digest",
    ):
        _digest(field_name, value[field_name])
    if value["data_egress_class"] != DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record data egress class is invalid."
        )
    operations = value["operations"]
    if (
        isinstance(operations, str | bytes | bytearray)
        or not isinstance(operations, Sequence)
        or tuple(operations) != tuple(sorted(DOMAIN_RECORD_EXTERNAL_AUTHORITY_OPERATIONS))
    ):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record authority operations are invalid."
        )
    return freeze_json_like(value)


def validate_domain_record_external_authority_request_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = _json_object(payload, "external domain-record request")
    _schema_version(value.get("schema_version"), "external domain-record request")
    operation = _operation(value.get("operation"))
    allowed = _REQUEST_FIELDS[operation] | (
        frozenset({"cursor"}) if operation == "query" else frozenset()
    )
    required = _REQUEST_FIELDS[operation]
    if frozenset(value) - allowed or required - frozenset(value):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record request fields are invalid."
        )
    if operation in _TYPE_OPERATIONS:
        _record_type(value["record_type_id"])
        _declaration_digest(value["declaration_digest"])
    if operation == "query":
        _limit(value["limit"], maximum=_MAX_QUERY_RECORDS)
        if "cursor" in value:
            _cursor(value["cursor"])
    elif operation == "read":
        _uuid("record_id", value["record_id"])
    elif operation == "semantic_snapshot":
        _limit(value["limit"], maximum=_MAX_SEMANTIC_RECORDS)
    elif operation in _MUTATION_OPERATIONS:
        _uuid("action_id", value["action_id"])
        _digest("request_digest", value["request_digest"])
        if operation != "create":
            _uuid("record_id", value["record_id"])
            _revision("expected_revision", value["expected_revision"])
        if operation in {"create", "replace"}:
            _document_json(value["document_json"])
    else:
        _uuid("action_id", value["action_id"])
        _digest("request_digest", value["request_digest"])
    return freeze_json_like(value)


def validate_domain_record_external_authority_response_for_request(
    request: DomainRecordExternalAuthorityRequest,
    response: DomainRecordExternalAuthorityResponse,
) -> None:
    if type(request) is not DomainRecordExternalAuthorityRequest:
        raise DomainRecordExternalAuthorityContractValidationError(
            "request must be a DomainRecordExternalAuthorityRequest."
        )
    if type(response) is not DomainRecordExternalAuthorityResponse:
        raise DomainRecordExternalAuthorityContractValidationError(
            "response must be a DomainRecordExternalAuthorityResponse."
        )
    if response.operation != request.operation:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record response operation does not match the request."
        )
    operation = request.operation
    if operation in _TYPE_OPERATIONS:
        for field_name in ("record_type_id", "declaration_digest"):
            if response.payload[field_name] != request.payload[field_name]:
                raise DomainRecordExternalAuthorityContractValidationError(
                    "external domain-record response type identity does not match the request."
                )
    if operation in _MUTATION_OPERATIONS | {"inspect_action"}:
        for field_name in ("action_id", "request_digest"):
            if response.payload[field_name] != request.payload[field_name]:
                raise DomainRecordExternalAuthorityContractValidationError(
                    "external domain-record response action identity does not match the request."
                )
    if (
        operation in {"query", "semantic_snapshot"}
        and len(response.payload["records"]) > request.payload["limit"]
    ):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record response exceeds the requested limit."
        )
    if operation == "query":
        for record in response.payload["records"]:
            if (
                record["record_type_id"] != request.payload["record_type_id"]
                or record["declaration_digest"] != request.payload["declaration_digest"]
            ):
                raise DomainRecordExternalAuthorityContractValidationError(
                    "external domain-record query returned another record type."
                )
    elif operation == "read" and response.payload["found"]:
        if response.payload["record"]["record_id"] != request.payload["record_id"]:
            raise DomainRecordExternalAuthorityContractValidationError(
                "external domain-record read returned another record id."
            )
    elif (
        operation in {"replace", "tombstone"}
        and "record" in response.payload
        and response.payload["record"]["record_id"] != request.payload["record_id"]
    ):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record mutation returned another record id."
        )


def _validate_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "external domain-record response")
    _schema_version(value.get("schema_version"), "external domain-record response")
    operation = _operation(value.get("operation"))
    _revision("corpus_revision", value.get("corpus_revision"))
    _provider_trace(value.get("provider_trace"))
    if operation == "query":
        required = _RESPONSE_COMMON_FIELDS | frozenset(
            {"record_type_id", "declaration_digest", "records", "truncated"}
        )
        allowed = required | frozenset({"cursor"})
    elif operation == "read":
        required = _RESPONSE_COMMON_FIELDS | frozenset(
            {"record_type_id", "declaration_digest", "found"}
        )
        allowed = required | frozenset({"record"})
    elif operation == "semantic_snapshot":
        required = _RESPONSE_COMMON_FIELDS | frozenset({"records", "truncated"})
        allowed = required
    elif operation in _MUTATION_OPERATIONS:
        required = _RESPONSE_COMMON_FIELDS | frozenset(
            {
                "record_type_id",
                "declaration_digest",
                "action_id",
                "request_digest",
                "result_state",
                "replayed",
            }
        )
        allowed = required | frozenset({"record"})
    else:
        required = _RESPONSE_COMMON_FIELDS | frozenset(
            {"action_id", "request_digest", "inspection_state"}
        )
        allowed = required | frozenset(
            {
                "original_operation",
                "record_type_id",
                "declaration_digest",
                "result_state",
                "replayed",
                "record",
            }
        )
    if frozenset(value) - allowed or required - frozenset(value):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record response fields are invalid."
        )
    if operation in _TYPE_OPERATIONS:
        _record_type(value["record_type_id"])
        _declaration_digest(value["declaration_digest"])
    if operation in {"query", "semantic_snapshot"}:
        maximum = _MAX_QUERY_RECORDS if operation == "query" else _MAX_SEMANTIC_RECORDS
        _records(value["records"], maximum=maximum, require_active=True)
        _truncation(value)
    elif operation == "read":
        _found_record(value)
    elif operation in _MUTATION_OPERATIONS:
        _mutation_result(value)
    else:
        _inspection_result(value)
    try:
        if len(canonical_json_bytes(value)) > _MAX_RESPONSE_RECORD_BYTES:
            raise DomainRecordExternalAuthorityContractValidationError(
                "external domain-record response exceeds the canonical byte limit."
            )
    except Exception as exc:
        if isinstance(exc, DomainRecordExternalAuthorityContractValidationError):
            raise
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record response could not be encoded."
        ) from exc
    return freeze_json_like(value)


def _records(value: Any, *, maximum: int, require_active: bool) -> tuple[Mapping[str, Any], ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record records must be a bounded array."
        )
    if len(value) > maximum:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record records exceed the item limit."
        )
    records = tuple(_record(item, require_active=require_active) for item in value)
    identities = tuple((item["record_type_id"], item["record_id"]) for item in records)
    if len(set(identities)) != len(identities):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record records contain duplicate identities."
        )
    return records


def _record(value: Any, *, require_active: bool = False) -> Mapping[str, Any]:
    record = _json_object(value, "external domain-record record")
    if frozenset(record) - _RECORD_FIELDS or _RECORD_REQUIRED_FIELDS - frozenset(record):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record record fields are invalid."
        )
    _record_type(record["record_type_id"])
    _declaration_digest(record["declaration_digest"])
    _uuid("record_id", record["record_id"])
    _revision("revision", record["revision"])
    _uuid("version_brane_id", record["version_brane_id"])
    _digest("content_digest", record["content_digest"])
    lifecycle = record["lifecycle_state"]
    if lifecycle not in {"active", "tombstoned"}:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record lifecycle state is invalid."
        )
    for field_name in ("created_sequence", "changed_sequence"):
        _revision(field_name, record[field_name])
    if record["changed_sequence"] < record["created_sequence"]:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record sequence order is invalid."
        )
    for field_name in ("created_at", "changed_at"):
        _utc_timestamp(field_name, record[field_name])
    has_document = "document_json" in record
    if lifecycle == "active" and not has_document:
        raise DomainRecordExternalAuthorityContractValidationError(
            "active external domain records require document_json."
        )
    if require_active and lifecycle != "active":
        raise DomainRecordExternalAuthorityContractValidationError(
            "this external domain-record response accepts only active records."
        )
    if has_document:
        _document_json(record["document_json"])
    return record


def _truncation(value: Mapping[str, Any]) -> None:
    truncated = value["truncated"]
    if type(truncated) is not bool:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record truncated must be a boolean."
        )
    has_cursor = "cursor" in value
    if value["operation"] == "query":
        if truncated != has_cursor:
            raise DomainRecordExternalAuthorityContractValidationError(
                "external domain-record cursor presence must match truncation."
            )
        if has_cursor:
            _cursor(value["cursor"])
    elif has_cursor:
        raise DomainRecordExternalAuthorityContractValidationError(
            "semantic snapshots cannot return a provider cursor."
        )


def _found_record(value: Mapping[str, Any]) -> None:
    found = value["found"]
    if type(found) is not bool or found != ("record" in value):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record read found flag and record are inconsistent."
        )
    if found:
        record = _record(value["record"])
        if (
            record["record_type_id"] != value["record_type_id"]
            or record["declaration_digest"] != value["declaration_digest"]
        ):
            raise DomainRecordExternalAuthorityContractValidationError(
                "external domain-record read returned another record type."
            )


def _mutation_result(value: Mapping[str, Any]) -> None:
    _uuid("action_id", value["action_id"])
    _digest("request_digest", value["request_digest"])
    if value["result_state"] not in _MUTATION_RESULT_STATES:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record mutation result state is invalid."
        )
    allowed_states = {
        "create": frozenset({"created", "idempotency_conflict"}),
        "replace": frozenset(
            {
                "updated",
                "not_found",
                "revision_conflict",
                "already_tombstoned",
                "idempotency_conflict",
            }
        ),
        "tombstone": frozenset(
            {
                "tombstoned",
                "not_found",
                "revision_conflict",
                "already_tombstoned",
                "idempotency_conflict",
            }
        ),
    }
    operation = value.get("original_operation", value["operation"])
    if operation not in allowed_states or value["result_state"] not in allowed_states[operation]:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record mutation result is invalid for the operation."
        )
    if type(value["replayed"]) is not bool:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record mutation replayed must be a boolean."
        )
    success = value["result_state"] in {"created", "updated", "tombstoned"}
    if success != ("record" in value):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record mutation record presence is invalid."
        )
    if success:
        record = _record(value["record"])
        if (
            record["record_type_id"] != value["record_type_id"]
            or record["declaration_digest"] != value["declaration_digest"]
        ):
            raise DomainRecordExternalAuthorityContractValidationError(
                "external domain-record mutation returned another record type."
            )
        expected_lifecycle = "tombstoned" if operation == "tombstone" else "active"
        if record["lifecycle_state"] != expected_lifecycle:
            raise DomainRecordExternalAuthorityContractValidationError(
                "external domain-record mutation returned an invalid lifecycle state."
            )


def _inspection_result(value: Mapping[str, Any]) -> None:
    _uuid("action_id", value["action_id"])
    _digest("request_digest", value["request_digest"])
    state = value["inspection_state"]
    if state not in _INSPECTION_STATES:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record inspection state is invalid."
        )
    detail_fields = frozenset(
        {
            "original_operation",
            "record_type_id",
            "declaration_digest",
            "result_state",
            "replayed",
            "record",
        }
    )
    present = frozenset(value) & detail_fields
    if state in {"missing", "pending"}:
        if present:
            raise DomainRecordExternalAuthorityContractValidationError(
                "unresolved action inspection cannot contain a mutation result."
            )
        return
    required = detail_fields - {"record"}
    if not required.issubset(value):
        raise DomainRecordExternalAuthorityContractValidationError(
            "resolved action inspection is missing mutation result fields."
        )
    if value["original_operation"] not in _MUTATION_OPERATIONS:
        raise DomainRecordExternalAuthorityContractValidationError(
            "action inspection original operation is invalid."
        )
    _record_type(value["record_type_id"])
    _declaration_digest(value["declaration_digest"])
    _mutation_result(value)


def _provider_trace(value: Any) -> None:
    trace = _json_object(value, "external domain-record provider trace")
    if frozenset(trace) != _PROVIDER_TRACE_FIELDS:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record provider trace fields are invalid."
        )
    _identifier("provider_id", trace["provider_id"])
    _identifier("provider_plugin_id", trace["provider_plugin_id"])
    if trace["request_schema"] != DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record provider request schema is invalid."
        )
    if trace["response_schema"] != DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record provider response schema is invalid."
        )


def _document_json(value: Any) -> Mapping[str, Any]:
    if type(value) is not str or not value or len(value.encode("utf-8")) > _MAX_DOCUMENT_BYTES:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record document_json is invalid."
        )
    try:
        decoded = json.loads(value)
        if (
            not isinstance(decoded, Mapping)
            or canonical_json_bytes(decoded).decode("utf-8") != value
        ):
            raise ValueError
    except ValueError, TypeError, json.JSONDecodeError:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record document_json must be a canonical JSON object."
        ) from None
    return freeze_json_like(decoded)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise DomainRecordExternalAuthorityContractValidationError(
            f"{field_name} must be an object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise DomainRecordExternalAuthorityContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise DomainRecordExternalAuthorityContractValidationError(
            f"{field_name} must be an object."
        )
    return compatible


def _schema_version(value: Any, field_name: str) -> None:
    if type(value) is not int or value != DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCHEMA_VERSION:
        raise DomainRecordExternalAuthorityContractValidationError(
            f"{field_name} schema version is unsupported."
        )


def _operation(value: Any) -> str:
    if type(value) is not str or value not in DOMAIN_RECORD_EXTERNAL_AUTHORITY_OPERATIONS:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record operation is unsupported."
        )
    return value


def _record_type(value: Any) -> str:
    return _identifier("record_type_id", value)


def _identifier(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
        or len(value.encode("utf-8")) > 255
    ):
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} is invalid."
        )
    return value


def _unpadded_string(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 255
    ):
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} is invalid."
        )
    return value


def _declaration_digest(value: Any) -> str:
    try:
        return validate_domain_record_declaration_digest(value)
    except DomainRecordValidationError as exc:
        raise DomainRecordExternalAuthorityContractValidationError(str(exc)) from exc


def _uuid(field_name: str, value: Any) -> str:
    try:
        return validate_domain_record_uuid(field_name, value)
    except DomainRecordValidationError as exc:
        raise DomainRecordExternalAuthorityContractValidationError(str(exc)) from exc


def _revision(field_name: str, value: Any) -> int:
    try:
        revision = validate_domain_record_revision(value, field_name=field_name)
    except DomainRecordValidationError as exc:
        raise DomainRecordExternalAuthorityContractValidationError(str(exc)) from exc
    if revision > 9_007_199_254_740_991:
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} exceeds the JSON-safe integer limit."
        )
    return revision


def _digest(field_name: str, value: Any) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} is invalid."
        )
    return value


def _limit(value: Any, *, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record limit is invalid."
        )
    return value


def _cursor(value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > _MAX_CURSOR_BYTES
    ):
        raise DomainRecordExternalAuthorityContractValidationError(
            "external domain-record cursor is invalid."
        )
    return value


def _utc_timestamp(field_name: str, value: Any) -> str:
    if type(value) is not str or len(value.encode("utf-8")) > 64:
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} is invalid."
        )
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} is invalid."
        ) from None
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        raise DomainRecordExternalAuthorityContractValidationError(
            f"external domain-record {field_name} must be UTC."
        )
    return value


__all__ = (
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID",
    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID",
    "DomainRecordExternalAuthorityContractValidationError",
    "DomainRecordExternalAuthorityRequest",
    "DomainRecordExternalAuthorityResponse",
    "validate_domain_record_external_authority_request_payload",
    "validate_domain_record_external_authority_response_for_request",
)
