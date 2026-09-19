"""Offline durable revocation for an explicitly authorized Shell-origin rebind."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BindingStoreError,
    LocalShellBrowserBindingRevocation,
    SQLiteLocalShellBrowserBindingStore,
)


class BrowserBindingOriginRebindError(RuntimeError):
    """Old-origin durable browser trust could not be fully revoked."""


def revoke_browser_bindings_for_origin_rebind(
    *,
    app_home: Path,
    installation_id: str,
) -> int:
    """Revoke every active v2 binding while the native runtime lock is held."""

    store = SQLiteLocalShellBrowserBindingStore(database_path(app_home))
    try:
        active = tuple(
            binding
            for binding in store.list_for_installation(installation_id, limit=16)
            if binding.active
        )
        for binding in active:
            store.revoke(
                LocalShellBrowserBindingRevocation(
                    binding_id=binding.binding_id,
                    revocation_request_id=str(uuid4()),
                    reason_code="origin_rebound",
                )
            )
    except (BindingStoreError, ValueError) as exc:
        raise BrowserBindingOriginRebindError(
            "browser bindings could not be revoked for origin rebind."
        ) from exc
    return len(active)


__all__ = (
    "BrowserBindingOriginRebindError",
    "revoke_browser_bindings_for_origin_rebind",
)
