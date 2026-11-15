from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_plus, urlsplit

SECRET_KEYS = frozenset(
    {
        "api_key",
        "api_keys",
        "apikey",
        "apikeys",
        "password",
        "passwords",
        "secret",
        "secrets",
        "token",
        "tokens",
        "access_token",
        "access_tokens",
        "refresh_token",
        "refresh_tokens",
        "id_token",
        "id_tokens",
        "client_secret",
        "client_secrets",
        "credential",
        "credentials",
        "cookie",
        "cookies",
    }
)
SECRET_KEY_SUFFIXES = SECRET_KEYS | frozenset(
    {
        "authorization",
        "authorizations",
        "bearer_token",
        "bearer_tokens",
        "oauth_token",
        "oauth_tokens",
        "private_key",
        "private_keys",
        "session_cookie",
    }
)
SECRET_KEY_COMPACT_SUFFIXES = frozenset(suffix.replace("_", "") for suffix in SECRET_KEY_SUFFIXES)
_SECRET_KEY_TRAILING_SUFFIXES = tuple(f"_{suffix}" for suffix in SECRET_KEY_SUFFIXES)
_SECRET_KEY_COMPACT_TRAILING_SUFFIXES = tuple(SECRET_KEY_COMPACT_SUFFIXES)
SECRET_REFERENCE_KEYS = frozenset({"secret_ref", "secret_refs"})
SECRET_REFERENCE_COMPACT_KEYS = frozenset(key.replace("_", "") for key in SECRET_REFERENCE_KEYS)
CAMEL_CASE_BOUNDARY_PATTERN = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
ACRONYM_BOUNDARY_PATTERN = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
NON_KEY_SEGMENT_PATTERN = re.compile(r"[^A-Za-z0-9]+")
SECRET_REF_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
SECRET_CONNECTION_ID_PATTERN = re.compile(r"^conn_[0-9a-f]{32}$")
SECRET_REQUIREMENT_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
RAW_SECRET_SCALAR_PATTERN = re.compile(r"^(?:sk[-_]|ghp_|xoxb-)[A-Za-z0-9._-]+$")
SECRET_URL_QUERY_KEYS = frozenset(
    {
        "auth",
        "jwt",
        "key",
        "sas",
        "sig",
        "signature",
        "signed",
    }
)
SECRET_EVENT_SOURCE = "kernel.secrets"
SECRET_STORED_EVENT_TYPE = "kernel.secret.stored"
SECRET_UPDATED_EVENT_TYPE = "kernel.secret.updated"
SECRET_DELETED_EVENT_TYPE = "kernel.secret.deleted"

SECRET_LIFECYCLE_PAYLOAD_KEYS = frozenset(
    {"secret_ref", "namespace", "connection_binding", "origin"}
)
SECRET_UNBOUND_LIFECYCLE_PAYLOAD_KEYS = frozenset({"secret_ref", "namespace", "origin"})
SECRET_CONNECTION_BINDING_KEYS = frozenset({"connection_id", "requirement_name"})
SECRET_ORIGIN_REQUIRED_KEYS = frozenset({"surface", "authority"})
SECRET_ORIGIN_KEYS = frozenset({"surface", "authority", "command_id"})
SECRET_ORIGIN_SURFACES = frozenset({"cli", "local_http", "web_shell", "runtime"})
SECRET_ORIGIN_AUTHORITIES = frozenset({"trusted_local_command"})
RAW_SECRET_LIFECYCLE_KEYS = SECRET_KEYS | frozenset(
    {
        "authorization",
        "bearer_token",
        "oauth_token",
        "raw_secret",
        "raw_secret_value",
        "raw_value",
        "secret_material",
        "secret_value",
        "value",
    }
)


class SecretRefValidationError(ValueError):
    """Raised when a secret reference is malformed."""


class SecretValueValidationError(ValueError):
    """Raised when durable JSON-like values contain raw secret-shaped data."""


class SecretLifecycleValidationError(ValueError):
    """Raised when secret lifecycle domain values are malformed."""


class SecretValue:
    """In-memory wrapper for raw secret material with redacted formatting."""

    __slots__ = ("_raw_value",)

    def __init__(self, raw_value: str) -> None:
        self._raw_value = validate_secret_material(raw_value)

    def reveal(self) -> str:
        return self._raw_value

    def __repr__(self) -> str:
        return "SecretValue(<redacted>)"

    def __str__(self) -> str:
        return "SecretValue(<redacted>)"


@dataclass(frozen=True)
class SecretRef:
    namespace: str
    name: str

    def __post_init__(self) -> None:
        validate_namespace(self.namespace)
        validate_name(self.name)

    @classmethod
    def parse(cls, value: str) -> SecretRef:
        if not isinstance(value, str):
            raise SecretRefValidationError("secret ref must be a string.")
        if value != value.strip() or not value:
            raise SecretRefValidationError("secret ref must not be empty or padded.")
        if any(character.isspace() for character in value):
            raise SecretRefValidationError("secret ref must not contain whitespace.")

        namespace, separator, name = value.partition(":")
        if not separator:
            raise SecretRefValidationError("secret ref must use '<namespace>:<name>'.")
        return cls(namespace=namespace, name=name)

    @classmethod
    def from_settings_value(cls, value: Any) -> SecretRef:
        if not isinstance(value, Mapping):
            raise SecretRefValidationError("secret ref setting value must be an object.")
        if set(value.keys()) != {"secret_ref"}:
            raise SecretRefValidationError("secret ref setting value must only contain secret_ref.")
        return cls.parse(value["secret_ref"])

    def __str__(self) -> str:
        return f"{self.namespace}:{self.name}"

    def to_settings_value(self) -> dict[str, str]:
        return {"secret_ref": str(self)}


@dataclass(frozen=True)
class SecretOrigin:
    surface: str
    authority: str
    command_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "surface",
            validate_origin_surface(self.surface),
        )
        object.__setattr__(
            self,
            "authority",
            validate_origin_authority(self.authority),
        )
        object.__setattr__(
            self,
            "command_id",
            validate_optional_command_id(self.command_id),
        )

    @classmethod
    def from_payload(cls, value: Any) -> SecretOrigin:
        if not isinstance(value, Mapping):
            raise SecretLifecycleValidationError("origin must be an object.")
        reject_raw_secret_lifecycle_keys(value)
        keys = frozenset(value.keys())
        if not SECRET_ORIGIN_REQUIRED_KEYS.issubset(keys):
            raise SecretLifecycleValidationError("origin is missing required fields.")
        unknown_keys = keys - SECRET_ORIGIN_KEYS
        if unknown_keys:
            raise SecretLifecycleValidationError("origin contains unknown fields.")
        return cls(
            surface=value["surface"],
            authority=value["authority"],
            command_id=value.get("command_id"),
        )

    def to_payload(self) -> dict[str, str]:
        payload = {
            "surface": self.surface,
            "authority": self.authority,
        }
        if self.command_id is not None:
            payload["command_id"] = self.command_id
        return payload


def validate_namespace(namespace: str) -> None:
    validate_segment("namespace", namespace)
    if ":" in namespace:
        raise SecretRefValidationError("secret ref namespace must not contain ':'.")


def validate_name(name: str) -> None:
    validate_segment("name", name)
    if ":" in name:
        raise SecretRefValidationError("secret ref name must not contain ':'.")
    if is_raw_secret_shaped_scalar(name):
        raise SecretRefValidationError("secret ref name must not look like raw secret material.")


def validate_segment(label: str, value: str) -> None:
    if not isinstance(value, str):
        raise SecretRefValidationError(f"secret ref {label} must be a string.")
    if value != value.strip() or not value:
        raise SecretRefValidationError(f"secret ref {label} must not be empty or padded.")
    if any(character.isspace() for character in value):
        raise SecretRefValidationError(f"secret ref {label} must not contain whitespace.")
    if not SECRET_REF_SEGMENT_PATTERN.fullmatch(value):
        raise SecretRefValidationError(f"secret ref {label} must use compact segment characters.")


def validate_secret_value_for_key(key: str, value: Any) -> None:
    if is_secret_key(key):
        if is_non_secret_metadata_value(key, value):
            return
        require_secret_ref_value(value)
        return
    validate_no_raw_secret_values(value)


def validate_no_raw_secret_values(value: Any) -> None:
    _validate_no_raw_secret_values(value, is_secret_key)


def _validate_no_raw_secret_values(value: Any, classify_key) -> None:
    """The same scan with a caller-owned, pure key classifier for stored rows."""
    if is_secret_ref_value(value):
        return

    if has_secret_ref_marker(value):
        require_secret_ref_value(value)
        return

    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            if str(nested_key) == "secret_refs":
                require_secret_ref_mapping(nested_value)
                continue
            if classify_key(str(nested_key)):
                if is_non_secret_metadata_value(str(nested_key), nested_value):
                    continue
                require_secret_ref_value(nested_value)
                continue
            _validate_no_raw_secret_values(nested_value, classify_key)
        return

    if isinstance(value, str):
        if is_raw_secret_shaped_scalar(value):
            raise SecretValueValidationError("value must not look like raw secret material.")
        if _is_secret_bearing_url(value, classify_key):
            raise SecretValueValidationError("URL values must not embed credential material.")
        return

    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for nested_value in value:
            _validate_no_raw_secret_values(nested_value, classify_key)


def require_secret_ref_value(value: Any) -> None:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError as exc:
        raise SecretValueValidationError(
            "secret-like values must reference a secret, not store a raw value."
        ) from exc


def require_secret_ref_mapping(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise SecretValueValidationError("secret_refs must be an object of secret refs.")
    for nested_key, nested_value in value.items():
        if not isinstance(nested_key, str) or nested_key != nested_key.strip() or not nested_key:
            raise SecretValueValidationError("secret_refs keys must be non-empty strings.")
        try:
            SecretRef.parse(nested_value)
        except SecretRefValidationError as exc:
            raise SecretValueValidationError(
                "secret_refs values must reference secrets, not store raw values."
            ) from exc


def has_secret_ref_marker(value: Any) -> bool:
    return isinstance(value, Mapping) and "secret_ref" in value


def is_secret_key(key: str) -> bool:
    normalized_key = normalize_secret_key(key)
    compact_key = normalized_key.replace("_", "")
    if normalized_key in SECRET_REFERENCE_KEYS or compact_key in SECRET_REFERENCE_COMPACT_KEYS:
        return key not in SECRET_REFERENCE_KEYS
    if normalized_key in SECRET_KEY_SUFFIXES or normalized_key.endswith(
        _SECRET_KEY_TRAILING_SUFFIXES
    ):
        return True
    return compact_key in SECRET_KEY_COMPACT_SUFFIXES or compact_key.endswith(
        _SECRET_KEY_COMPACT_TRAILING_SUFFIXES
    )


def is_non_secret_metadata_value(key: str, value: Any) -> bool:
    normalized_key = normalize_secret_key(key)
    if isinstance(value, bool):
        return normalized_key.startswith(("allow_", "has_", "requires_", "supports_", "uses_"))
    if isinstance(value, int) and value >= 0:
        return (
            normalized_key == "tokens"
            or normalized_key.endswith("_tokens")
            or normalized_key.startswith(("available_", "count_"))
            or normalized_key.endswith("_count")
        )
    return False


def normalize_secret_key(key: str) -> str:
    acronym_separated = ACRONYM_BOUNDARY_PATTERN.sub("_", key)
    camel_separated = CAMEL_CASE_BOUNDARY_PATTERN.sub("_", acronym_separated)
    return NON_KEY_SEGMENT_PATTERN.sub("_", camel_separated).strip("_").lower()


def is_secret_ref_value(value: Any) -> bool:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError:
        return False
    return True


def secret_stored_payload(
    secret_ref: str,
    connection_id: str | None = None,
    requirement_name: str | None = None,
    origin: SecretOrigin | None = None,
) -> dict[str, Any]:
    return build_secret_lifecycle_payload(
        secret_ref=secret_ref,
        connection_id=connection_id,
        requirement_name=requirement_name,
        origin=origin,
    )


def secret_updated_payload(
    secret_ref: str,
    connection_id: str | None = None,
    requirement_name: str | None = None,
    origin: SecretOrigin | None = None,
) -> dict[str, Any]:
    return build_secret_lifecycle_payload(
        secret_ref=secret_ref,
        connection_id=connection_id,
        requirement_name=requirement_name,
        origin=origin,
    )


def secret_deleted_payload(
    secret_ref: str,
    connection_id: str | None = None,
    requirement_name: str | None = None,
    origin: SecretOrigin | None = None,
) -> dict[str, Any]:
    return build_secret_lifecycle_payload(
        secret_ref=secret_ref,
        connection_id=connection_id,
        requirement_name=requirement_name,
        origin=origin,
    )


def parse_secret_stored_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    return parse_secret_lifecycle_payload(payload)


def parse_secret_updated_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    return parse_secret_lifecycle_payload(payload)


def parse_secret_deleted_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    return parse_secret_lifecycle_payload(payload)


def build_secret_lifecycle_payload(
    *,
    secret_ref: str,
    connection_id: str | None = None,
    requirement_name: str | None = None,
    origin: SecretOrigin | None = None,
) -> dict[str, Any]:
    ref = parse_lifecycle_secret_ref(secret_ref)
    if not isinstance(origin, SecretOrigin):
        raise SecretLifecycleValidationError("origin must be a SecretOrigin.")
    payload = {
        "secret_ref": str(ref),
        "namespace": ref.namespace,
        "origin": origin.to_payload(),
    }

    if (connection_id is None) != (requirement_name is None):
        raise SecretLifecycleValidationError(
            "connection_id and requirement_name must be provided together."
        )
    if connection_id is not None and requirement_name is not None:
        binding = {
            "connection_id": validate_connection_id(connection_id),
            "requirement_name": validate_requirement_name(requirement_name),
        }
        validate_bound_secret_ref(ref, binding)
        payload["connection_binding"] = binding

    reject_raw_secret_lifecycle_keys(payload)
    return payload


def parse_secret_lifecycle_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SecretLifecycleValidationError("secret lifecycle payload must be an object.")

    reject_raw_secret_lifecycle_keys(payload)
    validate_secret_lifecycle_payload_keys(payload)

    ref = parse_lifecycle_secret_ref(payload["secret_ref"])
    namespace = require_lifecycle_string("namespace", payload["namespace"])
    if namespace != ref.namespace:
        raise SecretLifecycleValidationError("namespace must match the secret ref namespace.")

    parsed_payload: dict[str, Any] = {
        "secret_ref": str(ref),
        "namespace": ref.namespace,
        **parse_optional_connection_binding(payload),
        "origin": parse_origin_payload(payload["origin"]),
    }
    if "connection_binding" in parsed_payload:
        validate_bound_secret_ref(ref, parsed_payload["connection_binding"])
    return parsed_payload


def parse_connection_binding(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise SecretLifecycleValidationError("connection_binding must be an object.")
    reject_raw_secret_lifecycle_keys(value)
    require_exact_keys("connection_binding", value, SECRET_CONNECTION_BINDING_KEYS)
    return {
        "connection_id": validate_connection_id(value["connection_id"]),
        "requirement_name": validate_requirement_name(value["requirement_name"]),
    }


def parse_origin_payload(value: Any) -> dict[str, str]:
    return SecretOrigin.from_payload(value).to_payload()


def parse_optional_connection_binding(payload: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    if "connection_binding" not in payload:
        return {}
    return {"connection_binding": parse_connection_binding(payload["connection_binding"])}


def validate_secret_lifecycle_payload_keys(payload: Mapping[str, Any]) -> None:
    keys = frozenset(payload.keys())
    if keys not in (SECRET_UNBOUND_LIFECYCLE_PAYLOAD_KEYS, SECRET_LIFECYCLE_PAYLOAD_KEYS):
        raise SecretLifecycleValidationError("secret lifecycle payload fields do not match schema.")


def require_exact_keys(label: str, value: Mapping[str, Any], expected_keys: frozenset[str]) -> None:
    if set(value.keys()) != expected_keys:
        raise SecretLifecycleValidationError(
            f"{label} must contain exactly {sorted(expected_keys)}."
        )


def reject_raw_secret_lifecycle_keys(value: Any) -> None:
    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            if str(nested_key).lower() in RAW_SECRET_LIFECYCLE_KEYS:
                raise SecretLifecycleValidationError(
                    "secret lifecycle payload must not contain raw secret fields or values."
                )
            reject_raw_secret_lifecycle_keys(nested_value)
        return

    if isinstance(value, str) and is_raw_secret_shaped_scalar(value):
        raise SecretLifecycleValidationError(
            "secret lifecycle payload must not contain raw secret fields or values."
        )

    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for nested_value in value:
            reject_raw_secret_lifecycle_keys(nested_value)


def parse_lifecycle_secret_ref(value: Any) -> SecretRef:
    try:
        ref = SecretRef.parse(value)
    except SecretRefValidationError as exc:
        raise SecretLifecycleValidationError("secret_ref must be a valid secret ref.") from exc
    reject_raw_secret_scalar("secret_ref.name", ref.name)
    return ref


def require_lifecycle_string(label: str, value: Any) -> str:
    if not isinstance(value, str):
        raise SecretLifecycleValidationError(f"{label} must be a string.")
    return value


def validate_lifecycle_segment(label: str, value: Any) -> str:
    if not isinstance(value, str):
        raise SecretLifecycleValidationError(f"{label} must be a string.")
    if value != value.strip() or not value:
        raise SecretLifecycleValidationError(f"{label} must not be empty or padded.")
    if any(character.isspace() for character in value):
        raise SecretLifecycleValidationError(f"{label} must not contain whitespace.")
    if not SECRET_REF_SEGMENT_PATTERN.fullmatch(value):
        raise SecretLifecycleValidationError(f"{label} must use compact segment characters.")
    return value


def validate_connection_id(value: Any) -> str:
    value = validate_lifecycle_segment("connection_binding.connection_id", value)
    if not SECRET_CONNECTION_ID_PATTERN.fullmatch(value):
        raise SecretLifecycleValidationError(
            "connection_binding.connection_id must match conn_[0-9a-f]{32}."
        )
    return value


def validate_requirement_name(value: Any) -> str:
    value = validate_lifecycle_segment("connection_binding.requirement_name", value)
    if not SECRET_REQUIREMENT_NAME_PATTERN.fullmatch(value):
        raise SecretLifecycleValidationError(
            "connection_binding.requirement_name must be a lowercase dotted identifier."
        )
    return value


def validate_origin_surface(value: Any) -> str:
    value = validate_lifecycle_segment("origin.surface", value)
    if value not in SECRET_ORIGIN_SURFACES:
        raise SecretLifecycleValidationError("origin.surface is not supported.")
    return value


def validate_origin_authority(value: Any) -> str:
    value = validate_lifecycle_segment("origin.authority", value)
    if value not in SECRET_ORIGIN_AUTHORITIES:
        raise SecretLifecycleValidationError("origin.authority is not supported.")
    return value


def validate_optional_command_id(value: Any) -> str | None:
    if value is None:
        return None
    value = validate_lifecycle_segment("origin.command_id", value)
    reject_raw_secret_scalar("origin.command_id", value)
    if len(value) > 128:
        raise SecretLifecycleValidationError("origin.command_id must be bounded.")
    return value


def validate_bound_secret_ref(ref: SecretRef, binding: Mapping[str, str]) -> None:
    expected_name = f"{binding['connection_id']}.{binding['requirement_name']}"
    if ref.namespace != "os" or ref.name != expected_name:
        raise SecretLifecycleValidationError(
            "connection_binding requires host-generated os connection secret_ref."
        )


def reject_raw_secret_scalar(label: str, value: str) -> None:
    if is_raw_secret_shaped_scalar(value):
        raise SecretLifecycleValidationError(f"{label} must not look like raw secret material.")


def is_raw_secret_shaped_scalar(value: str) -> bool:
    return RAW_SECRET_SCALAR_PATTERN.fullmatch(value) is not None


def is_secret_bearing_url(value: str) -> bool:
    return _is_secret_bearing_url(value, is_secret_key)


def _is_secret_bearing_url(value: str, classify_key) -> bool:
    if type(value) is not str or "://" not in value:
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if not parsed.scheme or not parsed.netloc:
        return False
    if parsed.username is not None or parsed.password is not None:
        return True
    return _url_component_contains_secret_key(parsed.query, classify_key) or _url_component_contains_secret_key(
        parsed.fragment, classify_key
    )


def _url_component_contains_secret_key(value: str, classify_key=is_secret_key) -> bool:
    for field in value.split("&"):
        if not field:
            continue
        key = unquote_plus(field.partition("=")[0])
        normalized = normalize_secret_key(key)
        if classify_key(key) or any(
            normalized == suffix or normalized.endswith(f"_{suffix}")
            for suffix in SECRET_URL_QUERY_KEYS
        ):
            return True
    return False


def validate_secret_material(value: Any) -> str:
    if not isinstance(value, str):
        raise SecretLifecycleValidationError("secret value must be a string.")
    if value != value.strip() or not value:
        raise SecretLifecycleValidationError("secret value must not be empty or padded.")
    return value


def is_secret_lifecycle_payload(value: Any) -> bool:
    if not is_secret_lifecycle_payload_candidate(value):
        return False
    try:
        parse_secret_lifecycle_payload(value)
    except SecretLifecycleValidationError:
        return False
    return True


def is_secret_lifecycle_payload_candidate(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    keys = frozenset(value.keys())
    return keys in (SECRET_UNBOUND_LIFECYCLE_PAYLOAD_KEYS, SECRET_LIFECYCLE_PAYLOAD_KEYS)
