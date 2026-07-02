from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

SECRET_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "password",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "client_secret",
        "credential",
    }
)
SECRET_REF_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


class SecretRefValidationError(ValueError):
    """Raised when a secret reference is malformed."""


class SecretValueValidationError(ValueError):
    """Raised when durable JSON-like values contain raw secret-shaped data."""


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


def validate_namespace(namespace: str) -> None:
    validate_segment("namespace", namespace)
    if ":" in namespace:
        raise SecretRefValidationError("secret ref namespace must not contain ':'.")


def validate_name(name: str) -> None:
    validate_segment("name", name)
    if ":" in name:
        raise SecretRefValidationError("secret ref name must not contain ':'.")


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
        require_secret_ref_value(value)
        return
    validate_no_raw_secret_values(value)


def validate_no_raw_secret_values(value: Any) -> None:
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
            if is_secret_key(str(nested_key)):
                require_secret_ref_value(nested_value)
                continue
            validate_no_raw_secret_values(nested_value)
        return

    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for nested_value in value:
            validate_no_raw_secret_values(nested_value)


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
    return key.lower() in SECRET_KEYS


def is_secret_ref_value(value: Any) -> bool:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError:
        return False
    return True
