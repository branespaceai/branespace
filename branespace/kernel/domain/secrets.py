from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class SecretRefValidationError(ValueError):
    """Raised when a secret reference is malformed."""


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
