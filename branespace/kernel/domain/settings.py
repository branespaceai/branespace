from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.secrets import SecretRef, SecretRefValidationError

SECRET_KEY_PARTS = ("api_key", "apikey", "password", "secret", "token", "credential")
SETTING_EVENT_TYPE = "kernel.setting.set"
SETTING_EVENT_SOURCE = "kernel.settings"


class SettingsValidationError(ValueError):
    """Raised when a setting cannot be written safely."""


@dataclass(frozen=True)
class Setting:
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise SettingsValidationError(f"{field_name} must be a string.")
    normalized = value.strip()
    if not normalized:
        raise SettingsValidationError(f"{field_name} must not be empty.")
    return normalized


def validate_secret_boundary(key: str, value: Any) -> None:
    if is_secret_key(key):
        require_secret_ref(value)
        return
    if is_secret_ref(value):
        return

    reject_nested_raw_secrets(value)


def reject_nested_raw_secrets(value: Any) -> None:
    if is_secret_ref(value):
        return

    if has_secret_ref_marker(value):
        require_secret_ref(value)
        return

    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            if is_secret_key(str(nested_key)):
                require_secret_ref(nested_value)
                continue
            reject_nested_raw_secrets(nested_value)
        return

    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for nested_value in value:
            reject_nested_raw_secrets(nested_value)


def raise_raw_secret_value() -> None:
    raise SettingsValidationError(
        "secret-like settings must reference a secret, not store a raw value."
    )


def require_secret_ref(value: Any) -> None:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError as exc:
        raise SettingsValidationError(
            "secret-like settings must reference a secret, not store a raw value."
        ) from exc


def has_secret_ref_marker(value: Any) -> bool:
    return isinstance(value, Mapping) and "secret_ref" in value


def is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in SECRET_KEY_PARTS)


def is_secret_ref(value: Any) -> bool:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError:
        return False
    return True
