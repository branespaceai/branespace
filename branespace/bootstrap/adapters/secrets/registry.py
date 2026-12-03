from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path

from branespace.bootstrap.adapters.secrets.dotenv import DotenvSecretVault
from branespace.bootstrap.adapters.secrets.env import EnvironmentSecretVault
from branespace.bootstrap.adapters.secrets.linux_secret_service import LinuxSecretServiceVault
from branespace.bootstrap.adapters.secrets.macos_keychain import MacOSKeychainSecretVault
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendUnavailable,
    SecretNamespaceReadOnly,
    SecretVault,
)


class NamespaceSecretVaultRegistry:
    def __init__(self, vaults: Mapping[str, SecretVault]) -> None:
        self._vaults = dict(vaults)

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return self._vault_for(secret_ref).has_secret(secret_ref)

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        return self._vault_for(secret_ref).read_secret(secret_ref)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._vault_for(secret_ref).store_secret(secret_ref, secret_value)

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._vault_for(secret_ref).update_secret(secret_ref, secret_value)

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._vault_for(secret_ref).delete_secret(secret_ref)

    def _vault_for(self, secret_ref: SecretRef) -> SecretVault:
        try:
            return self._vaults[secret_ref.namespace]
        except KeyError as exc:
            raise SecretBackendUnavailable(
                f"unknown secret namespace: {secret_ref.namespace}"
            ) from exc


class ReadOnlySecretVault:
    def __init__(self, *, namespace: str, vault: SecretVault) -> None:
        self._namespace = namespace
        self._vault = vault

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._require_namespace(secret_ref)
        return self._vault.has_secret(secret_ref)

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self._require_namespace(secret_ref)
        return self._vault.read_secret(secret_ref)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._require_namespace(secret_ref)
        self._raise_read_only()

    def _require_namespace(self, secret_ref: SecretRef) -> None:
        if secret_ref.namespace != self._namespace:
            raise SecretBackendUnavailable(f"secret backend is unavailable: {secret_ref.namespace}")

    def _raise_read_only(self) -> None:
        raise SecretNamespaceReadOnly(f"secret namespace is read-only: {self._namespace}")


class UnavailableSecretVault:
    def __init__(self, *, namespace: str) -> None:
        self._namespace = namespace

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._raise_unavailable()

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self._raise_unavailable()

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._raise_unavailable()

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._raise_unavailable()

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self._raise_unavailable()

    def _raise_unavailable(self) -> None:
        raise SecretBackendUnavailable(f"secret backend is unavailable: {self._namespace}")


def default_secret_vault_registry(
    *,
    dotenv_path: Path | None = None,
) -> NamespaceSecretVaultRegistry:
    if sys.platform == "darwin":
        os_vault: SecretVault = MacOSKeychainSecretVault()
    elif sys.platform.startswith("linux"):
        os_vault = LinuxSecretServiceVault()
    elif sys.platform == "win32":
        from .windows_vault import WindowsSecretVault

        os_vault = WindowsSecretVault()
    else:
        os_vault = UnavailableSecretVault(namespace="os")

    if dotenv_path is None:
        dotenv_vault: SecretVault = UnavailableSecretVault(namespace="dotenv")
    else:
        dotenv_vault = ReadOnlySecretVault(
            namespace="dotenv",
            vault=DotenvSecretVault(dotenv_path),
        )

    return NamespaceSecretVaultRegistry(
        {
            "os": os_vault,
            "env": ReadOnlySecretVault(namespace="env", vault=EnvironmentSecretVault()),
            "dotenv": dotenv_vault,
        }
    )
