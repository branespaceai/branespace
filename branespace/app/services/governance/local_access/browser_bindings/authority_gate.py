from __future__ import annotations

import threading
from inspect import getattr_static

from branespace.kernel.domain.governance.http_command_authority import LocalShellBrowserBinding
from branespace.kernel.ports.governance.browser_bindings import (
    LocalShellBrowserBindingStore,
    canonical_binding_is_active,
)


class BrowserBindingAuthorityGate:
    """Fail-closed active-binding view shared by every presenter verification path."""

    def __init__(
        self,
        *,
        store: LocalShellBrowserBindingStore,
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

    def _allows_observed(self, binding_id, binding, *, store):
        """Consume the coordinator's fresh same-store record, without retaining it.

        This is only the pure half of that already-performed canonical read.
        Presenter issuance and use continue through ``allows`` and acquire their
        own current binding. A separately composed gate keeps its original read.
        """
        if (
            store is not self._store
            or getattr_static(self, "allows") is not _CANONICAL_GATE_ALLOWS
            or getattr_static(store, "is_active") is not canonical_binding_is_active
        ):
            return self.allows(binding_id)
        with self._lock:
            return (
                self._healthy and type(binding) is LocalShellBrowserBinding
                and binding.binding_id == binding_id and binding.active
                and binding.installation_id == self._installation_id
                and binding.shell_origin == self._shell_origin
            )

    def disable(self) -> None:
        with self._lock:
            self._healthy = False


_CANONICAL_GATE_ALLOWS = BrowserBindingAuthorityGate.allows
