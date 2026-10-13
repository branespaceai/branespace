from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.substrate.events import validate_payload

PLUGIN_REGISTRY_SOURCE_FAMILY = "plugin.registry_source.v1"
PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE = "kernel.plugin_registry_sources"
PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE = "kernel.plugin_registry_source.created"
PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE = "kernel.plugin_registry_source.replaced"
PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE = "kernel.plugin_registry_source.deleted"

PLUGIN_REGISTRY_PROTOCOL_ID = "ai.branespace.registry"
PLUGIN_REGISTRY_PROTOCOL_VERSION = "1.0"
PLUGIN_REGISTRY_SOURCE_ID_PATTERN = re.compile(r"^registry_source_[0-9a-f]{32}$")
PLUGIN_REGISTRY_SOURCE_REVISION_PATTERN = re.compile(r"^rev_[0-9a-f]{32}$")
SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
REGISTRY_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$"
)

MAX_DISPLAY_NAME_BYTES = 128
MAX_REGISTRY_ID_BYTES = 255
MAX_URL_BYTES = 2_048
MAX_KEY_ID_BYTES = 128
MAX_PUBLIC_KEY_ENCODED_BYTES = 683
MAX_PROTOTYPE_PUBLIC_KEY_BYTES = 512
MAX_TRUSTED_KEYS = 16
MAX_LIST_LIMIT = 101
MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES = 100
ALLOWED_COMMAND_ORIGINS = frozenset({LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN})


class PluginRegistrySourceKind(StrEnum):
    OFFICIAL = "official"
    CUSTOM = "custom"


class PluginRegistrySourceStatus(StrEnum):
    ACTIVE = "active"
    DELETED = "deleted"


class PluginRegistryTrustedKeyStatus(StrEnum):
    ACTIVE = "active"
    RETIRED = "retired"
    PROTOTYPE_PLACEHOLDER = "prototype-placeholder"


class PluginRegistrySourceValidationError(ValueError):
    """Raised when a registry-source value violates its closed contract."""


@dataclass(frozen=True, slots=True)
class PluginRegistryTrustedKey:
    key_id: str
    algorithm: str
    public_key: str
    fingerprint: str
    status: PluginRegistryTrustedKeyStatus

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "key_id",
            _ascii_token("key_id", self.key_id, KEY_ID_PATTERN, MAX_KEY_ID_BYTES),
        )
        if self.algorithm != "ed25519":
            raise PluginRegistrySourceValidationError("trusted key algorithm must be ed25519.")
        try:
            status = PluginRegistryTrustedKeyStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise PluginRegistrySourceValidationError("trusted key status is invalid.") from exc
        object.__setattr__(self, "status", status)
        decoded_key = _decode_public_key(self.public_key)
        if status is not PluginRegistryTrustedKeyStatus.PROTOTYPE_PLACEHOLDER:
            if len(decoded_key) != 32:
                raise PluginRegistrySourceValidationError(
                    "active and retired Ed25519 public keys must decode to 32 bytes."
                )
        elif not 1 <= len(decoded_key) <= MAX_PROTOTYPE_PUBLIC_KEY_BYTES:
            raise PluginRegistrySourceValidationError(
                "prototype public key must decode to between 1 and 512 bytes."
            )
        fingerprint = validate_sha256_digest("fingerprint", self.fingerprint)
        expected = "sha256:" + hashlib.sha256(decoded_key).hexdigest()
        if fingerprint != expected:
            raise PluginRegistrySourceValidationError(
                "trusted key fingerprint does not match the decoded public key."
            )
        object.__setattr__(self, "fingerprint", fingerprint)


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceDocument:
    kind: PluginRegistrySourceKind
    registry_id: str
    display_name: str
    base_url: str
    api_base_url: str
    protocol_version: str
    anonymous_access: bool
    enabled: bool
    priority: int
    allow_insecure_http: bool
    identity_digest: str
    trusted_keys: tuple[PluginRegistryTrustedKey, ...]

    def __post_init__(self) -> None:
        kind = validate_plugin_registry_source_kind(self.kind)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(
            self,
            "registry_id",
            validate_plugin_registry_id(self.registry_id),
        )
        object.__setattr__(
            self,
            "display_name",
            validate_plugin_registry_display_name(self.display_name),
        )
        base_url, base_scheme = _canonical_registry_url("base_url", self.base_url, base=True)
        api_base_url, api_scheme = _canonical_registry_url(
            "api_base_url",
            self.api_base_url,
            base=False,
        )
        object.__setattr__(self, "base_url", base_url)
        object.__setattr__(self, "api_base_url", api_base_url)
        if api_base_url != base_url + "/api/registry/v1":
            raise PluginRegistrySourceValidationError(
                "api_base_url must use the base origin and exact /api/registry/v1 path."
            )
        if self.protocol_version != PLUGIN_REGISTRY_PROTOCOL_VERSION:
            raise PluginRegistrySourceValidationError("protocol_version must be 1.0.")
        for field_name in ("anonymous_access", "allow_insecure_http"):
            if not isinstance(getattr(self, field_name), bool):
                raise PluginRegistrySourceValidationError(f"{field_name} must be a bool.")
        object.__setattr__(self, "enabled", validate_plugin_registry_enabled(self.enabled))
        object.__setattr__(self, "priority", validate_plugin_registry_priority(self.priority))
        if not self.anonymous_access:
            raise PluginRegistrySourceValidationError(
                "registry protocol 1.0 requires anonymous metadata access."
            )
        has_insecure_endpoint = "http" in {base_scheme, api_scheme}
        if self.allow_insecure_http != has_insecure_endpoint:
            raise PluginRegistrySourceValidationError(
                "allow_insecure_http must exactly acknowledge an HTTP endpoint."
            )
        if kind is PluginRegistrySourceKind.OFFICIAL and has_insecure_endpoint:
            raise PluginRegistrySourceValidationError("official registry endpoints must use HTTPS.")
        keys = tuple(self.trusted_keys)
        if len(keys) > MAX_TRUSTED_KEYS:
            raise PluginRegistrySourceValidationError("trusted_keys must contain at most 16 keys.")
        if any(not isinstance(key, PluginRegistryTrustedKey) for key in keys):
            raise PluginRegistrySourceValidationError(
                "trusted_keys must contain PluginRegistryTrustedKey values."
            )
        keys = tuple(sorted(keys, key=lambda key: key.key_id))
        if len({key.key_id for key in keys}) != len(keys):
            raise PluginRegistrySourceValidationError("trusted key ids must be unique.")
        object.__setattr__(self, "trusted_keys", keys)
        identity_digest = validate_sha256_digest("identity_digest", self.identity_digest)
        expected_identity_digest = plugin_registry_source_identity_digest(
            registry_id=self.registry_id,
            base_url=self.base_url,
            api_base_url=self.api_base_url,
            anonymous_access=self.anonymous_access,
            trusted_keys=keys,
        )
        if identity_digest != expected_identity_digest:
            raise PluginRegistrySourceValidationError(
                "identity_digest does not match the normalized registry identity envelope."
            )
        object.__setattr__(self, "identity_digest", identity_digest)

    @property
    def acquisition_ready(self) -> bool:
        statuses = {key.status for key in self.trusted_keys}
        return (
            PluginRegistryTrustedKeyStatus.ACTIVE in statuses
            and PluginRegistryTrustedKeyStatus.PROTOTYPE_PLACEHOLDER not in statuses
        )

    def immutable_identity(self) -> tuple[object, ...]:
        return (
            self.kind,
            self.registry_id,
            self.base_url,
            self.api_base_url,
            self.protocol_version,
            self.anonymous_access,
            self.allow_insecure_http,
            self.identity_digest,
            self.trusted_keys,
        )


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceRecord:
    source_id: str
    document: PluginRegistrySourceDocument
    revision: str
    status: PluginRegistrySourceStatus
    created_at: str
    updated_at: str
    deleted_at: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_id", validate_plugin_registry_source_id(self.source_id))
        if not isinstance(self.document, PluginRegistrySourceDocument):
            raise PluginRegistrySourceValidationError(
                "document must be a PluginRegistrySourceDocument."
            )
        object.__setattr__(
            self,
            "revision",
            validate_plugin_registry_source_revision(self.revision),
        )
        try:
            status = PluginRegistrySourceStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise PluginRegistrySourceValidationError("registry source status is invalid.") from exc
        object.__setattr__(self, "status", status)
        created_at = validate_plugin_registry_timestamp(self.created_at)
        updated_at = validate_plugin_registry_timestamp(self.updated_at)
        if updated_at < created_at:
            raise PluginRegistrySourceValidationError("updated_at must not precede created_at.")
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)
        if status is PluginRegistrySourceStatus.ACTIVE:
            if self.deleted_at is not None:
                raise PluginRegistrySourceValidationError(
                    "active registry source must not have deleted_at."
                )
        else:
            deleted_at = validate_plugin_registry_timestamp(self.deleted_at)
            if deleted_at != updated_at:
                raise PluginRegistrySourceValidationError(
                    "deleted_at must equal the tombstone update timestamp."
                )
            object.__setattr__(self, "deleted_at", deleted_at)

    @property
    def acquisition_ready(self) -> bool:
        return self.document.acquisition_ready

    @property
    def acquisition_available(self) -> bool:
        return False


def new_plugin_registry_source_id() -> str:
    return "registry_source_" + uuid.uuid4().hex


def new_plugin_registry_source_revision() -> str:
    return "rev_" + uuid.uuid4().hex


def validate_plugin_registry_source_id(value: Any) -> str:
    if not isinstance(value, str) or PLUGIN_REGISTRY_SOURCE_ID_PATTERN.fullmatch(value) is None:
        raise PluginRegistrySourceValidationError(
            "source_id must use registry_source_ plus 32 lowercase hex chars."
        )
    return value


def validate_plugin_registry_source_revision(value: Any) -> str:
    if (
        not isinstance(value, str)
        or PLUGIN_REGISTRY_SOURCE_REVISION_PATTERN.fullmatch(value) is None
    ):
        raise PluginRegistrySourceValidationError(
            "revision must use rev_ plus 32 lowercase hex chars."
        )
    return value


def validate_sha256_digest(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise PluginRegistrySourceValidationError(
            f"{field_name} must use sha256: plus 64 lowercase hex chars."
        )
    return value


def validate_plugin_registry_source_kind(value: Any) -> PluginRegistrySourceKind:
    try:
        return PluginRegistrySourceKind(value)
    except (TypeError, ValueError) as exc:
        raise PluginRegistrySourceValidationError("registry source kind is invalid.") from exc


def validate_plugin_registry_id(value: Any) -> str:
    return _ascii_token(
        "registry_id",
        value,
        REGISTRY_ID_PATTERN,
        MAX_REGISTRY_ID_BYTES,
    )


def validate_plugin_registry_display_name(value: Any) -> str:
    return _bounded_text("display_name", value, MAX_DISPLAY_NAME_BYTES)


def validate_plugin_registry_enabled(value: Any) -> bool:
    if not isinstance(value, bool):
        raise PluginRegistrySourceValidationError("enabled must be a bool.")
    return value


def validate_plugin_registry_priority(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= 1_000:
        raise PluginRegistrySourceValidationError("priority must be between 0 and 1000.")
    return value


def validate_plugin_registry_timestamp(value: Any) -> str:
    if not isinstance(value, str) or TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise PluginRegistrySourceValidationError("timestamp must use canonical UTC milliseconds.")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError as exc:
        raise PluginRegistrySourceValidationError(
            "timestamp must use canonical UTC milliseconds."
        ) from exc
    return value


def validate_plugin_registry_command_origin(value: Any) -> str:
    if not isinstance(value, str) or value not in ALLOWED_COMMAND_ORIGINS:
        raise PluginRegistrySourceValidationError("command_origin is not supported.")
    return value


def validate_plugin_registry_list_limit(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_LIST_LIMIT:
        raise PluginRegistrySourceValidationError("limit must be between 1 and 101.")
    return value


def plugin_registry_source_identity_digest(
    *,
    registry_id: str,
    base_url: str,
    api_base_url: str,
    anonymous_access: bool,
    trusted_keys: tuple[PluginRegistryTrustedKey, ...],
) -> str:
    keys = tuple(sorted(trusted_keys, key=lambda key: (key.key_id, key.fingerprint)))
    envelope = {
        "anonymous_access": anonymous_access,
        "api_base_url": api_base_url,
        "base_url": base_url,
        "protocol": PLUGIN_REGISTRY_PROTOCOL_ID,
        "protocol_version": PLUGIN_REGISTRY_PROTOCOL_VERSION,
        "registry_id": registry_id,
        "trusted_keys": [
            {
                "algorithm": key.algorithm,
                "fingerprint": key.fingerprint,
                "key_id": key.key_id,
                "status": key.status.value,
            }
            for key in keys
        ],
    }
    encoded = json.dumps(
        envelope,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def plugin_registry_source_event_payload(
    record: PluginRegistrySourceRecord,
    *,
    previous_revision: str | None,
    command_origin: str,
    acquisition_fact_digest: str | None = None,
) -> Mapping[str, Any]:
    if previous_revision is not None:
        previous_revision = validate_plugin_registry_source_revision(previous_revision)
    document = record.document
    payload: dict[str, Any] = {
        "family": PLUGIN_REGISTRY_SOURCE_FAMILY,
        "source_id": record.source_id,
        "kind": document.kind.value,
        "registry_id": document.registry_id,
        "display_name": document.display_name,
        "base_url": document.base_url,
        "api_base_url": document.api_base_url,
        "protocol_version": document.protocol_version,
        "anonymous_access": document.anonymous_access,
        "enabled": document.enabled,
        "priority": document.priority,
        "allow_insecure_http": document.allow_insecure_http,
        "identity_digest": document.identity_digest,
        "trusted_keys": [
            {
                "key_id": key.key_id,
                "algorithm": key.algorithm,
                "public_key": key.public_key,
                "fingerprint": key.fingerprint,
                "status": key.status.value,
            }
            for key in document.trusted_keys
        ],
        "revision": record.revision,
        "previous_revision": previous_revision,
        "status": record.status.value,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "deleted_at": record.deleted_at,
        "command_origin": validate_plugin_registry_command_origin(command_origin),
    }
    if acquisition_fact_digest is not None:
        payload["acquisition_fact_digest"] = validate_sha256_digest(
            "acquisition_fact_digest", acquisition_fact_digest
        )
    try:
        validate_payload(payload)
    except Exception as exc:
        raise PluginRegistrySourceValidationError(
            "registry-source event payload is invalid."
        ) from exc
    return payload


def _decode_public_key(value: Any) -> bytes:
    if (
        not isinstance(value, str)
        or len(value) > MAX_PUBLIC_KEY_ENCODED_BYTES
        or BASE64URL_PATTERN.fullmatch(value) is None
        or "=" in value
    ):
        raise PluginRegistrySourceValidationError(
            "public_key must use canonical unpadded base64url."
        )
    padding = "=" * (-len(value) % 4)
    try:
        decoded = base64.b64decode(value + padding, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PluginRegistrySourceValidationError(
            "public_key must use canonical unpadded base64url."
        ) from exc
    canonical = base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=")
    if canonical != value:
        raise PluginRegistrySourceValidationError(
            "public_key must use canonical unpadded base64url."
        )
    return decoded


def _bounded_text(field_name: str, value: Any, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in value)
    ):
        raise PluginRegistrySourceValidationError(
            f"{field_name} must not be empty, padded, or contain control characters."
        )
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PluginRegistrySourceValidationError(
            f"{field_name} must contain valid Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_bytes:
        raise PluginRegistrySourceValidationError(
            f"{field_name} exceeds {maximum_bytes} UTF-8 bytes."
        )
    return value


def _ascii_token(
    field_name: str,
    value: Any,
    pattern: re.Pattern[str],
    maximum_bytes: int,
) -> str:
    value = _bounded_text(field_name, value, maximum_bytes)
    if not value.isascii() or pattern.fullmatch(value) is None:
        raise PluginRegistrySourceValidationError(f"{field_name} is not canonical.")
    return value


def _canonical_registry_url(field_name: str, value: Any, *, base: bool) -> tuple[str, str]:
    value = _bounded_text(field_name, value, MAX_URL_BYTES)
    if not value.isascii() or value.endswith("/") or "%" in value:
        raise PluginRegistrySourceValidationError(f"{field_name} is not a canonical URL.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise PluginRegistrySourceValidationError(f"{field_name} is not a valid URL.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise PluginRegistrySourceValidationError(
            f"{field_name} must be an HTTP(S) URL without credentials, query, or fragment."
        )
    hostname = parsed.hostname
    if hostname != hostname.lower() or hostname.endswith("."):
        raise PluginRegistrySourceValidationError(f"{field_name} host is not canonical.")
    _validate_canonical_host(field_name, hostname)
    host = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        if port == 0:
            raise PluginRegistrySourceValidationError(f"{field_name} port must be positive.")
        if (parsed.scheme, port) in {("http", 80), ("https", 443)}:
            raise PluginRegistrySourceValidationError(f"{field_name} must omit the default port.")
        host += f":{port}"
    if parsed.netloc != host:
        raise PluginRegistrySourceValidationError(f"{field_name} authority is not canonical.")
    if base and parsed.path:
        raise PluginRegistrySourceValidationError("base_url must be an origin without a path.")
    segments = parsed.path.split("/")
    if "" in segments[1:-1] or any(segment in {".", ".."} for segment in segments):
        raise PluginRegistrySourceValidationError(f"{field_name} path is not canonical.")
    canonical = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    if canonical != value:
        raise PluginRegistrySourceValidationError(f"{field_name} is not canonical.")
    return value, parsed.scheme


def _validate_canonical_host(field_name: str, hostname: str) -> None:
    if ":" in hostname:
        try:
            address = ipaddress.IPv6Address(hostname)
        except ipaddress.AddressValueError as exc:
            raise PluginRegistrySourceValidationError(
                f"{field_name} IPv6 host is invalid."
            ) from exc
        if address.compressed != hostname:
            raise PluginRegistrySourceValidationError(f"{field_name} IPv6 host is not canonical.")
        return
    if all(character in "0123456789." for character in hostname):
        try:
            address = ipaddress.IPv4Address(hostname)
        except ipaddress.AddressValueError as exc:
            raise PluginRegistrySourceValidationError(
                f"{field_name} IPv4 host is invalid."
            ) from exc
        if str(address) != hostname:
            raise PluginRegistrySourceValidationError(f"{field_name} IPv4 host is not canonical.")
        return
    if len(hostname) > 253:
        raise PluginRegistrySourceValidationError(f"{field_name} DNS host is too long.")
    labels = hostname.split(".")
    if any(
        not 1 <= len(label) <= 63
        or label.startswith("-")
        or label.endswith("-")
        or any(
            not (character.isascii() and character.isalnum() or character == "-")
            for character in label
        )
        for label in labels
    ):
        raise PluginRegistrySourceValidationError(f"{field_name} DNS host is invalid.")
