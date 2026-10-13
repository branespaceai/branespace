"""Offline durable revocation for an explicitly authorized Shell-origin rebind."""

from __future__ import annotations

from uuid import uuid4

from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBindingRevocation,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.browser_bindings import (
    BindingStoreError,
    LocalShellBrowserBindingStore,
)


class BrowserBindingOriginRebindError(RuntimeError):
    """Old-origin durable browser trust could not be fully revoked."""


def revoke_browser_bindings_for_origin_rebind(
    *,
    installation_id: str,
    storage_provider: LocalShellBrowserBindingStore,
) -> int:
    """Revoke every active v2 binding while the native runtime lock is held."""

    try:
        revoked: set[str] = set()
        while True:
            active = tuple(
                binding
                for binding in storage_provider.list_for_installation(installation_id, limit=16)
                if binding.active
            )
            if not active:
                return len(revoked)
            # Registration admits at most 1,024 active bindings. Bound a broken
            # provider or concurrent replenishment instead of looping forever.
            if len(revoked) + len(active) > 1024:
                raise BindingStoreError("browser-binding revocation exceeded its bound.")
            for binding in active:
                if binding.binding_id in revoked or binding.installation_id != installation_id:
                    raise BindingStoreError("browser-binding revocation did not advance.")
                mutation = storage_provider.revoke(
                    LocalShellBrowserBindingRevocation(
                        binding_id=binding.binding_id,
                        revocation_request_id=str(uuid4()),
                        reason_code="origin_rebound",
                    )
                )
                if mutation.binding.binding_id != binding.binding_id or mutation.binding.active:
                    raise BindingStoreError("browser-binding revocation is incomplete.")
                revoked.add(binding.binding_id)
    except BindingStoreError, CoreStorageUnavailable, ValueError:
        raise BrowserBindingOriginRebindError(
            "browser bindings could not be revoked for origin rebind."
        ) from None


__all__ = (
    "BrowserBindingOriginRebindError",
    "revoke_browser_bindings_for_origin_rebind",
)
