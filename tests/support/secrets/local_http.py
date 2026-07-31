from __future__ import annotations

from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue


class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.refs: set[str] = set()

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self.refs

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref)))
        self.refs.add(str(secret_ref))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref)))
        self.refs.add(str(secret_ref))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref)))
        self.refs.discard(str(secret_ref))
