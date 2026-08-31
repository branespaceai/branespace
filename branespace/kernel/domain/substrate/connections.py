from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    require_non_empty,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    validate_json_object,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretRefValidationError,
    SecretValueValidationError,
    validate_no_raw_secret_values,
)

CONNECTION_EVENT_SOURCE = "kernel.connections"
CONNECTION_CREATED_EVENT_TYPE = "kernel.connection.created"
CONNECTION_UPDATED_EVENT_TYPE = "kernel.connection.updated"
CONNECTION_DISABLED_EVENT_TYPE = "kernel.connection.disabled"
CONNECTION_DELETED_EVENT_TYPE = "kernel.connection.deleted"
CONNECTION_DEFAULT_SET_EVENT_TYPE = "kernel.connection.default_set"

CONNECTION_ID_PATTERN = re.compile(r"^conn_[0-9a-f]{32}$")
CONNECTION_TYPE_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
ALLOWED_ORIGIN_SURFACES = frozenset({"cli", "local_http", "web_shell", "runtime"})
ALLOWED_ORIGIN_AUTHORITIES = frozenset({"trusted_local_command"})
ORIGIN_FIELDS = frozenset({"surface", "authority", "command_id"})
CONNECTION_SNAPSHOT_PAYLOAD_FIELDS = frozenset(
    {
        "connection_id",
        "display_name",
        "connection_type_id",
        "declaring_plugin_id",
        "connection_type_digest",
        "settings",
        "secret_refs",
        "origin",
    }
)
CONNECTION_ID_ORIGIN_PAYLOAD_FIELDS = frozenset({"connection_id", "origin"})
CONNECTION_DEFAULT_SET_PAYLOAD_FIELDS = frozenset({"connection_type_id", "connection_id", "origin"})


class ConnectionStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    DELETED = "deleted"


class ConnectionValidationError(ValueError):
    """Raised when connection domain data violates kernel invariants."""


@dataclass(frozen=True)
class ConnectionOrigin:
    surface: str
    authority: str
    command_id: str | None = None

    def __post_init__(self) -> None:
        surface = _required_text("origin.surface", self.surface)
        if surface not in ALLOWED_ORIGIN_SURFACES:
            raise ConnectionValidationError("origin.surface is not supported.")
        authority = _required_text("origin.authority", self.authority)
        if authority not in ALLOWED_ORIGIN_AUTHORITIES:
            raise ConnectionValidationError("origin.authority is not supported.")
        object.__setattr__(self, "surface", surface)
        object.__setattr__(self, "authority", authority)
        object.__setattr__(
            self,
            "command_id",
            _optional_bounded_text("origin.command_id", self.command_id),
        )

    @classmethod
    def from_payload(cls, value: Any) -> ConnectionOrigin:
        if not isinstance(value, Mapping):
            raise ConnectionValidationError("origin must be an object.")
        keys = frozenset(value.keys())
        missing_fields = frozenset({"surface", "authority"}) - keys
        if missing_fields:
            raise ConnectionValidationError("origin is missing required fields.")
        unknown_fields = keys - ORIGIN_FIELDS
        if unknown_fields:
            raise ConnectionValidationError("origin contains unknown fields.")
        return cls(
            surface=value["surface"],
            authority=value["authority"],
            command_id=value.get("command_id"),
        )

    def to_payload(self) -> dict[str, str]:
        payload = {"surface": self.surface, "authority": self.authority}
        if self.command_id is not None:
            payload["command_id"] = self.command_id
        return payload


@dataclass(frozen=True)
class ConnectionRecord:
    connection_id: str
    display_name: str
    connection_type_id: str
    declaring_plugin_id: str
    connection_type_digest: str
    status: ConnectionStatus
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    created_at: str
    updated_at: str
    disabled_at: str | None = None
    deleted_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "connection_id", validate_connection_id(self.connection_id))
        object.__setattr__(self, "display_name", _required_text("display_name", self.display_name))
        object.__setattr__(
            self,
            "connection_type_id",
            validate_connection_type_id(self.connection_type_id),
        )
        object.__setattr__(
            self,
            "declaring_plugin_id",
            validate_declaring_plugin_id(self.declaring_plugin_id),
        )
        object.__setattr__(
            self,
            "connection_type_digest",
            validate_connection_type_digest(self.connection_type_digest),
        )
        status = validate_connection_status(self.status)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "settings", validate_connection_settings(self.settings))
        object.__setattr__(self, "secret_refs", validate_secret_ref_map(self.secret_refs))
        object.__setattr__(self, "created_at", _required_text("created_at", self.created_at))
        object.__setattr__(self, "updated_at", _required_text("updated_at", self.updated_at))
        object.__setattr__(
            self,
            "disabled_at",
            _optional_text("disabled_at", self.disabled_at),
        )
        object.__setattr__(self, "deleted_at", _optional_text("deleted_at", self.deleted_at))
        validate_connection_record_lifecycle(self)


@dataclass(frozen=True)
class ConnectionDefaultRecord:
    connection_type_id: str
    connection_id: str
    set_at: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "connection_type_id",
            validate_connection_type_id(self.connection_type_id),
        )
        object.__setattr__(self, "connection_id", validate_connection_id(self.connection_id))
        object.__setattr__(self, "set_at", _required_text("set_at", self.set_at))


def connection_binding_digest(record: ConnectionRecord) -> str:
    """Commit one exact usable connection binding without exposing its inputs."""

    if type(record) is not ConnectionRecord:
        raise ConnectionValidationError("record must be a ConnectionRecord.")
    payload = {
        "protocol": "branespace.connection_binding_digest.v1",
        "connection_id": record.connection_id,
        "connection_type_id": record.connection_type_id,
        "declaring_plugin_id": record.declaring_plugin_id,
        "connection_type_digest": record.connection_type_digest,
        "status": record.status.value,
        "settings": record.settings,
        "secret_ref_bindings": {
            name: record.secret_refs[name] for name in sorted(record.secret_refs)
        },
        "updated_at": record.updated_at,
    }
    try:
        encoded = canonical_json_bytes(payload)
    except Exception as exc:
        raise ConnectionValidationError("connection binding digest could not be encoded.") from exc
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def validate_connection_id(value: Any) -> str:
    if not isinstance(value, str):
        raise ConnectionValidationError("connection_id must be a string.")
    if not CONNECTION_ID_PATTERN.fullmatch(value):
        raise ConnectionValidationError("connection_id must use conn_ plus 32 lowercase hex chars.")
    return value


def new_connection_id() -> str:
    return "conn_" + uuid.uuid4().hex


def validate_connection_type_id(value: Any) -> str:
    return validate_dotted_identifier("connection_type_id", value)


def validate_declaring_plugin_id(value: Any) -> str:
    return validate_dotted_identifier("declaring_plugin_id", value)


def validate_dotted_identifier(field_name: str, value: Any) -> str:
    identifier = _required_text(field_name, value)
    if not IDENTIFIER_PATTERN.fullmatch(identifier):
        raise ConnectionValidationError(f"{field_name} must be a lowercase dotted identifier.")
    return identifier


def validate_connection_type_digest(value: Any) -> str:
    if not isinstance(value, str):
        raise ConnectionValidationError("connection_type_digest must be a string.")
    if not CONNECTION_TYPE_DIGEST_PATTERN.fullmatch(value):
        raise ConnectionValidationError(
            "connection_type_digest must use sha256: plus 64 lowercase hex chars."
        )
    return value


def validate_secret_ref_map(
    value: Any,
    *,
    required_names: frozenset[str] = frozenset(),
    allowed_names: frozenset[str] | None = None,
) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise ConnectionValidationError("secret_refs must be an object.")

    raw_refs: dict[str, Any] = {}
    for key, secret_ref in value.items():
        requirement_name = validate_secret_requirement_name(key)
        raw_refs[requirement_name] = secret_ref

    missing_names = required_names - frozenset(raw_refs)
    if missing_names:
        raise ConnectionValidationError(
            f"missing required secret ref: {format_field_names(missing_names)}"
        )

    if allowed_names is not None:
        unknown_names = frozenset(raw_refs) - allowed_names
        if unknown_names:
            raise ConnectionValidationError(
                f"unknown secret ref requirement: {format_field_names(unknown_names)}"
            )

    refs: dict[str, str] = {}
    for requirement_name, secret_ref in raw_refs.items():
        try:
            refs[requirement_name] = str(SecretRef.parse(secret_ref))
        except SecretRefValidationError as exc:
            raise ConnectionValidationError(str(exc)) from exc

    return MappingProxyType(refs)


def validate_secret_requirement_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ConnectionValidationError("secret ref requirement name must be a string.")
    if value != value.strip() or not value:
        raise ConnectionValidationError("secret ref requirement name must not be empty or padded.")
    if not IDENTIFIER_PATTERN.fullmatch(value):
        raise ConnectionValidationError(
            "secret ref requirement name must be a lowercase dotted identifier."
        )
    return value


def connection_created_payload(
    *,
    connection_id: str,
    display_name: str,
    connection_type_id: str,
    declaring_plugin_id: str,
    connection_type_digest: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    return _connection_snapshot_payload(
        connection_id=connection_id,
        display_name=display_name,
        connection_type_id=connection_type_id,
        declaring_plugin_id=declaring_plugin_id,
        connection_type_digest=connection_type_digest,
        settings=settings,
        secret_refs=secret_refs,
        origin=origin,
    )


def connection_updated_payload(
    *,
    connection_id: str,
    display_name: str,
    connection_type_id: str,
    declaring_plugin_id: str,
    connection_type_digest: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    return _connection_snapshot_payload(
        connection_id=connection_id,
        display_name=display_name,
        connection_type_id=connection_type_id,
        declaring_plugin_id=declaring_plugin_id,
        connection_type_digest=connection_type_digest,
        settings=settings,
        secret_refs=secret_refs,
        origin=origin,
    )


def connection_disabled_payload(
    *,
    connection_id: str,
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    return _connection_id_origin_payload(connection_id=connection_id, origin=origin)


def connection_deleted_payload(
    *,
    connection_id: str,
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    return _connection_id_origin_payload(connection_id=connection_id, origin=origin)


def connection_default_set_payload(
    *,
    connection_type_id: str,
    connection_id: str,
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    payload = {
        "connection_type_id": validate_connection_type_id(connection_type_id),
        "connection_id": validate_connection_id(connection_id),
        "origin": origin.to_payload(),
    }
    return _validate_and_freeze_payload(payload)


def parse_connection_created_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_payload_fields(payload, CONNECTION_SNAPSHOT_PAYLOAD_FIELDS)
    return connection_created_payload(
        connection_id=payload["connection_id"],
        display_name=payload["display_name"],
        connection_type_id=payload["connection_type_id"],
        declaring_plugin_id=payload["declaring_plugin_id"],
        connection_type_digest=payload["connection_type_digest"],
        settings=payload["settings"],
        secret_refs=payload["secret_refs"],
        origin=ConnectionOrigin.from_payload(payload["origin"]),
    )


def parse_connection_updated_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_payload_fields(payload, CONNECTION_SNAPSHOT_PAYLOAD_FIELDS)
    return connection_updated_payload(
        connection_id=payload["connection_id"],
        display_name=payload["display_name"],
        connection_type_id=payload["connection_type_id"],
        declaring_plugin_id=payload["declaring_plugin_id"],
        connection_type_digest=payload["connection_type_digest"],
        settings=payload["settings"],
        secret_refs=payload["secret_refs"],
        origin=ConnectionOrigin.from_payload(payload["origin"]),
    )


def parse_connection_disabled_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_payload_fields(payload, CONNECTION_ID_ORIGIN_PAYLOAD_FIELDS)
    return connection_disabled_payload(
        connection_id=payload["connection_id"],
        origin=ConnectionOrigin.from_payload(payload["origin"]),
    )


def parse_connection_deleted_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_payload_fields(payload, CONNECTION_ID_ORIGIN_PAYLOAD_FIELDS)
    return connection_deleted_payload(
        connection_id=payload["connection_id"],
        origin=ConnectionOrigin.from_payload(payload["origin"]),
    )


def parse_connection_default_set_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    _require_payload_fields(payload, CONNECTION_DEFAULT_SET_PAYLOAD_FIELDS)
    return connection_default_set_payload(
        connection_type_id=payload["connection_type_id"],
        connection_id=payload["connection_id"],
        origin=ConnectionOrigin.from_payload(payload["origin"]),
    )


def validate_connection_status(value: ConnectionStatus | str) -> ConnectionStatus:
    if isinstance(value, ConnectionStatus):
        return value
    if isinstance(value, str):
        try:
            return ConnectionStatus(value)
        except ValueError as exc:
            raise ConnectionValidationError("connection status is not supported.") from exc
    raise ConnectionValidationError("connection status must be a string.")


def validate_connection_settings(value: Any) -> Mapping[str, Any]:
    try:
        validate_json_object(value)
        validate_no_raw_secret_values(value)
    except (JsonValueValidationError, SecretValueValidationError) as exc:
        raise ConnectionValidationError("settings must be a non-secret JSON object.") from exc
    return freeze_json_like(value)


def validate_connection_record_lifecycle(record: ConnectionRecord) -> None:
    if record.status is ConnectionStatus.ACTIVE:
        if record.disabled_at is not None or record.deleted_at is not None:
            raise ConnectionValidationError(
                "active connections must not have lifecycle timestamps."
            )
        return
    if record.status is ConnectionStatus.DISABLED:
        if record.disabled_at is None:
            raise ConnectionValidationError("disabled connections must include disabled_at.")
        if record.deleted_at is not None:
            raise ConnectionValidationError("disabled connections must not include deleted_at.")
        return
    if record.deleted_at is None:
        raise ConnectionValidationError("deleted connections must include deleted_at.")


def _connection_snapshot_payload(
    *,
    connection_id: str,
    display_name: str,
    connection_type_id: str,
    declaring_plugin_id: str,
    connection_type_digest: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    payload = {
        "connection_id": validate_connection_id(connection_id),
        "display_name": _required_text("display_name", display_name),
        "connection_type_id": validate_connection_type_id(connection_type_id),
        "declaring_plugin_id": validate_declaring_plugin_id(declaring_plugin_id),
        "connection_type_digest": validate_connection_type_digest(connection_type_digest),
        "settings": validate_connection_settings(settings),
        "secret_refs": validate_secret_ref_map(secret_refs),
        "origin": origin.to_payload(),
    }
    return _validate_and_freeze_payload(payload)


def _connection_id_origin_payload(
    *,
    connection_id: str,
    origin: ConnectionOrigin,
) -> Mapping[str, Any]:
    payload = {
        "connection_id": validate_connection_id(connection_id),
        "origin": origin.to_payload(),
    }
    return _validate_and_freeze_payload(payload)


def _validate_and_freeze_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise ConnectionValidationError(str(exc)) from exc
    return freeze_json_like(payload)


def _require_payload_fields(payload: Any, expected_fields: frozenset[str]) -> None:
    if not isinstance(payload, Mapping):
        raise ConnectionValidationError("connection payload must be an object.")
    if frozenset(payload.keys()) != expected_fields:
        raise ConnectionValidationError("connection payload fields do not match schema.")


def _required_text(field_name: str, value: Any) -> str:
    try:
        return require_non_empty(field_name, value)
    except EventValidationError as exc:
        raise ConnectionValidationError(str(exc)) from exc


def _optional_text(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    return _required_text(field_name, value)


def _optional_bounded_text(field_name: str, value: Any) -> str | None:
    text = _optional_text(field_name, value)
    if text is None:
        return None
    if len(text) > 128 or any(character.isspace() for character in text):
        raise ConnectionValidationError(f"{field_name} must be a bounded string.")
    return text


def format_field_names(field_names: frozenset[str]) -> str:
    return ", ".join(sorted(field_names))
