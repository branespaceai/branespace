"""Read owned boot credentials only through their exact protected custody record."""

from pathlib import Path

from branespace.bootstrap.adapters.secrets.boot_credentials import default_boot_credential_vault
from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.bootstrap.storage.credential_intents import read_setup_custody


class BootCredentialResolver:
    def __init__(self, home: Path, fallback, *, owned=None, preparing_intent_id=None):
        self._home = home
        self._fallback = fallback
        self._owned = owned
        self._preparing_intent_id = preparing_intent_id

    def require_home(self, home: Path):
        if self._home != home:
            raise BootCredentialOwnershipError("boot credential ownership is unavailable")

    def read_secret(self, ref):
        if ref.namespace != "os" or not ref.name.startswith("core-storage."):
            if self._fallback is None:
                from branespace.bootstrap.adapters.secrets.registry import (
                    default_secret_vault_registry,
                )

                self._fallback = default_secret_vault_registry()
            return self._fallback.read_secret(ref)
        record = read_setup_custody(self._home)
        for intent in record.intents:
            for credential in intent.credentials:
                if credential.claim.secret_ref != ref:
                    continue
                allowed = intent.state in {"storage_entered", "published"} or (
                    intent.intent_id == self._preparing_intent_id
                    and intent.state == "credentials_verified"
                )
                if not allowed or credential.state != "verified":
                    raise BootCredentialOwnershipError("boot credential ownership is unavailable")
                vault = self._owned or default_boot_credential_vault()
                return vault.read_owned(credential.claim)
        raise BootCredentialOwnershipError("boot credential ownership is unavailable")
