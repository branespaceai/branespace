from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.ports.secrets import SecretVault


def app_service_secret_vault_registry(*, dotenv_path: Path | None = None) -> SecretVault:
    return default_secret_vault_registry(dotenv_path=dotenv_path)
