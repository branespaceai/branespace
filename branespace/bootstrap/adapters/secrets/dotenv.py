from __future__ import annotations

from os import PathLike
from pathlib import Path

from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendUnavailable,
    SecretNamespaceReadOnly,
    SecretNotFound,
)


class DotenvSecretVault:
    namespace = "dotenv"

    def __init__(self, path: str | PathLike[str]) -> None:
        self._path = Path(path)

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._require_namespace(secret_ref)
        values = self._load_values()
        return bool(values.get(secret_ref.name))

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self._require_namespace(secret_ref)
        try:
            value = self._load_values().get(secret_ref.name)
        except SecretNotFound:
            raise SecretNotFound("secret ref is not configured") from None
        if not value:
            raise SecretNotFound("secret ref is not configured")
        return SecretValue(value)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def _load_values(self) -> dict[str, str]:
        try:
            lines = self._path.read_text(encoding="utf-8").splitlines()
        except OSError, UnicodeDecodeError:
            raise SecretNotFound("dotenv backend is not configured") from None

        values: dict[str, str] = {}
        for line in lines:
            stripped_line = line.strip()
            if not stripped_line or stripped_line.startswith("#"):
                continue
            name, separator, raw_value = stripped_line.partition("=")
            if not separator:
                continue
            name = name.strip()
            if not name:
                continue
            values[name] = strip_optional_quotes(raw_value.strip())
        return values

    def _require_namespace(self, secret_ref: SecretRef) -> None:
        if secret_ref.namespace != self.namespace:
            raise SecretBackendUnavailable(f"secret backend is unavailable: {secret_ref.namespace}")

    def _raise_read_only(self) -> None:
        raise SecretNamespaceReadOnly(f"secret namespace is read-only: {self.namespace}")


def strip_optional_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value
