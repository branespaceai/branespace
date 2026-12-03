"""Native owned credential operations; the setup owner retains home exclusion."""

import sys
from collections.abc import Callable
from typing import Protocol

from branespace.bootstrap.storage.credential_claims import (
    BootCredentialClaim,
    BootCredentialOwnershipError,
    decode_owned_credential,
    encode_owned_credential,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.ports.substrate.secrets import SecretBackendPreconditionUnavailable


class _OwnedNativeAPI(Protocol):
    def create_only(self, service: str, account: str, value: str) -> None: ...

    def read_checked(self, service: str, account: str, validate: Callable[[str], str]) -> str: ...

    def delete_checked(
        self, service: str, account: str, validate: Callable[[str], str]
    ) -> None: ...


class BootCredentialVault:
    """No retries, generic secret reads, enumeration or credential adoption."""

    def __init__(self, api: _OwnedNativeAPI) -> None:
        self._api = api

    def create_owned(self, claim: BootCredentialClaim, value: SecretValue) -> None:
        envelope = encode_owned_credential(claim, value)
        self._api.create_only("ai.branespace.secrets", claim.secret_ref.name, envelope.reveal())

    def read_owned(self, claim: BootCredentialClaim) -> SecretValue:
        self._require_claim(claim)
        return SecretValue(
            self._api.read_checked(
                "ai.branespace.secrets",
                claim.secret_ref.name,
                lambda value: self._decode(claim, value),
            )
        )

    def delete_owned(self, claim: BootCredentialClaim) -> None:
        self._require_claim(claim)
        self._api.delete_checked(
            "ai.branespace.secrets",
            claim.secret_ref.name,
            lambda value: self._decode(claim, value),
        )

    @staticmethod
    def _require_claim(claim: BootCredentialClaim) -> None:
        if type(claim) is not BootCredentialClaim:
            raise BootCredentialOwnershipError("boot credential ownership is unavailable")

    @staticmethod
    def _decode(claim: BootCredentialClaim, raw: str) -> str:
        try:
            value = SecretValue(raw)
        except ValueError:
            pass
        else:
            return decode_owned_credential(claim, value).reveal()
        raise BootCredentialOwnershipError("boot credential ownership is unavailable")


def default_boot_credential_vault() -> BootCredentialVault:
    if sys.platform == "darwin":
        from .macos_keychain import MacOSSecurityAPI

        return BootCredentialVault(MacOSSecurityAPI())
    if sys.platform.startswith("linux"):
        from .linux_secret_service import LibsecretAPI

        return BootCredentialVault(LibsecretAPI())
    if sys.platform == "win32":
        from .windows_vault import WindowsSecretVault

        return BootCredentialVault(WindowsSecretVault())
    raise SecretBackendPreconditionUnavailable("secret backend is unavailable: os")
