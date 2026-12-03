"""Windows per-user OS vault for ordinary connections and owned startup credentials."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.bootstrap.windows.custody import (
    WindowsBootstrapDirectory,
    locked_directory,
    private_directory,
)
from branespace.bootstrap.windows.data_protection import WindowsDataProtection, local_app_data
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretBackendUnavailable,
    SecretNotFound,
)

_SERVICE = "ai.branespace.secrets"
_OWNED = "core-storage."
_UNAVAILABLE = "secret backend is unavailable: os"
_OWNERSHIP = "boot credential ownership is unavailable"
_MISSING = "secret ref is not configured"
_MAX_CIPHERTEXT = 2 * 1024 * 1024


def _ordinary(ref: SecretRef) -> str:
    if ref.namespace != "os":
        raise SecretBackendUnavailable(_UNAVAILABLE)
    if ref.name.startswith(_OWNED):
        raise SecretBackendPreconditionUnavailable("boot credentials require owned custody")
    return ref.name


def _owned(service: str, account: str) -> str:
    if service != _SERVICE or not account.startswith(_OWNED):
        raise BootCredentialOwnershipError(_OWNERSHIP)
    return account


def _address(account: str) -> tuple[str, bytes]:
    # Only the public, case-sensitive reference identifies the native file and DPAPI purpose.
    purpose = b"ai.branespace.secrets.v1\0" + account.encode("ascii")
    return hashlib.sha256(purpose).hexdigest() + ".vault", purpose


class WindowsSecretVault:
    namespace = "os"

    def __init__(self, *, directory: Path | None = None) -> None:
        self._directory = directory

    def _with_records[T](
        self, operation: Callable[[WindowsBootstrapDirectory | None], T], *, write: bool
    ) -> T:
        entered = False
        try:
            path = self._directory or local_app_data() / "BranespaceCredentialVault"
            if write:
                access = locked_directory(
                    path,
                    filename="vault.lock",
                    exclusive=True,
                    create=True,
                    create_directory=True,
                    wait=True,
                )
            else:
                access = private_directory(path, missing_ok=True)
            with access as records:
                entered = True
                return operation(records)
        except CoreStorageUnavailable, OSError:
            pass
        if entered and write:
            # Publication, deletion or even the final flush may already have taken effect.
            raise SecretBackendUnavailable(_UNAVAILABLE)
        raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)

    @staticmethod
    def _seal(raw: str, purpose: bytes) -> bytes:
        try:
            return WindowsDataProtection().protect(raw.encode("utf-8"), purpose)
        except OSError, ValueError:
            pass
        raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)

    @staticmethod
    def _unseal(sealed: bytes, purpose: bytes) -> str:
        try:
            return SecretValue(
                WindowsDataProtection().unprotect(sealed, purpose).decode("utf-8")
            ).reveal()
        except OSError, ValueError:
            pass
        raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)

    @staticmethod
    def _read_record(records: WindowsBootstrapDirectory | None, filename: str) -> bytes | None:
        try:
            return None if records is None else records.read(filename, _MAX_CIPHERTEXT)
        except CoreStorageUnavailable, OSError:
            pass
        raise SecretBackendPreconditionUnavailable(_UNAVAILABLE)

    def _get(self, account: str) -> str:
        filename, purpose = _address(account)
        sealed = self._with_records(
            lambda records: self._read_record(records, filename), write=False
        )
        if sealed is None:
            raise SecretNotFound(_MISSING)
        return self._unseal(sealed, purpose)

    def _put(self, account: str, raw: str, mode: Literal["store", "update", "create"]) -> None:
        filename, purpose = _address(account)
        sealed = self._seal(raw, purpose)

        def publish(records: WindowsBootstrapDirectory | None) -> None:
            assert records is not None
            previous = self._read_record(records, filename)
            if previous is None and mode == "update":
                raise SecretNotFound(_MISSING)
            if previous is not None:
                if mode == "create":
                    raise BootCredentialOwnershipError(_OWNERSHIP)
                self._unseal(previous, purpose)
            records.publish(filename, sealed, _MAX_CIPHERTEXT, replace=previous is not None)

        self._with_records(publish, write=True)

    def _delete(self, account: str, validate: Callable[[str], str] | None = None) -> None:
        filename, purpose = _address(account)

        def remove(records: WindowsBootstrapDirectory | None) -> None:
            assert records is not None
            sealed = self._read_record(records, filename)
            if sealed is None:
                raise SecretNotFound(_MISSING)
            raw = self._unseal(sealed, purpose)
            if validate is not None:
                validate(raw)
            # Compare the checked ciphertext again on the exclusive handle used for deletion.
            records.remove(filename, _MAX_CIPHERTEXT, expected=sealed)

        self._with_records(remove, write=True)

    def has_secret(self, secret_ref: SecretRef) -> bool:
        try:
            self._get(_ordinary(secret_ref))
        except SecretNotFound:
            return False
        return True

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        return SecretValue(self._get(_ordinary(secret_ref)))

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._put(_ordinary(secret_ref), secret_value.reveal(), "store")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._put(_ordinary(secret_ref), secret_value.reveal(), "update")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._delete(_ordinary(secret_ref))

    def create_only(self, service: str, account: str, value: str) -> None:
        self._put(_owned(service, account), value, "create")

    def read_checked(self, service: str, account: str, validate: Callable[[str], str]) -> str:
        return validate(self._get(_owned(service, account)))

    def delete_checked(self, service: str, account: str, validate: Callable[[str], str]) -> None:
        self._delete(_owned(service, account), validate)
