from __future__ import annotations

from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import SecretNotFound


class RecordingReadWriteVault:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self.store_calls: list[tuple[str, str, str]] = []
        self.update_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.store_calls.append(("store", ref, value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.update_calls.append(("update", ref, value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        ref = str(secret_ref)
        self._values.pop(ref, None)
        self.delete_calls.append(("delete", ref))
