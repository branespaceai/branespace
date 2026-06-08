from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.secrets import SecretRef


class SecretVault(Protocol):
    def has_secret(self, secret_ref: SecretRef) -> bool: ...
