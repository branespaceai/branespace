from __future__ import annotations

import threading

from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    SQLiteLocalShellBrowserBindingStore,
)


class BrowserBindingAuthorityGate:
    """Fail-closed active-binding view shared by every presenter verification path."""

    def __init__(
        self,
        *,
        store: SQLiteLocalShellBrowserBindingStore,
        installation_id: str,
        shell_origin: str,
    ) -> None:
        self._store = store
        self._installation_id = installation_id
        self._shell_origin = shell_origin
        self._healthy = True
        self._lock = threading.Lock()

    @property
    def healthy(self) -> bool:
        with self._lock:
            return self._healthy

    def allows(self, binding_id: str) -> bool:
        with self._lock:
            healthy = self._healthy
        if not healthy:
            return False
        try:
            return self._store.is_active(
                binding_id,
                installation_id=self._installation_id,
                shell_origin=self._shell_origin,
            )
        except Exception:
            return False

    def disable(self) -> None:
        with self._lock:
            self._healthy = False
