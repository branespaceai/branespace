from __future__ import annotations

from branespace.kernel.domain.secrets import SecretRef


class EmptySecretVault:
    """Bootstrap stub for secret refs before real vault storage exists."""

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return False
