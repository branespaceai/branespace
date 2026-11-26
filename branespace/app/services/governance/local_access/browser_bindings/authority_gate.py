from __future__ import annotations

import threading
from collections import Counter, OrderedDict
from contextlib import contextmanager
from inspect import getattr_static
from time import monotonic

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
        expected_history=None,
    ) -> None:
        self._store = store
        self._installation_id = installation_id
        self._shell_origin = shell_origin
        self._history = expected_history
        self._healthy = True
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._active = OrderedDict()
        self._reading, self._mutating = set(), Counter()
        self._version = 0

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
            active = self._store.is_active(
                binding_id,
                installation_id=self._installation_id,
                shell_origin=self._shell_origin,
            )
        except Exception:
            active = False
        with self._condition:
            if active is not True:
                self._active.pop(binding_id, None)
                self._version += 1
            return active is True and self._healthy

    def allows_preliminary(self, binding_id: str) -> bool:
        """Bounded route/status observation; never proof, issuance or admission."""
        with self._condition:
            self._condition.wait_for(
                lambda: (
                    binding_id not in self._reading
                    or not self._healthy
                    or binding_id in self._mutating
                )
            )
            if not self._healthy or binding_id in self._mutating:
                return False
            started = monotonic()
            deadline = self._active.pop(binding_id, 0.0)
            if started < deadline:
                self._active[binding_id] = deadline
                return True
            version = self._version
            self._reading.add(binding_id)
        active = False
        try:
            active = self.allows(binding_id) is True
        finally:
            with self._condition:
                self._reading.discard(binding_id)
                active = (
                    active
                    and self._healthy
                    and self._version == version
                    and binding_id not in self._mutating
                    and monotonic() < started + 2.0
                )
                if active:
                    self._active[binding_id] = started + 2.0
                    while len(self._active) > 256:
                        self._active.popitem(last=False)
                self._condition.notify_all()
        return active

    def allows_in_storage(self, binding_id, session):
        """Consume the operation's own admitted snapshot, without a second visit."""
        if self._history is None:
            return self.allows(binding_id)
        try:
            session.require_coherent_read()
            session.require_observed_history(self._history)
            binding = session.read_browser_binding(binding_id)
            with self._condition:
                active = (
                    self._healthy
                    and binding_id not in self._mutating
                    and type(binding) is LocalShellBrowserBinding
                    and binding.active
                    and binding.binding_id == binding_id
                    and binding.installation_id == self._installation_id
                    and binding.shell_origin == self._shell_origin
                )
                if not active:
                    self._active.pop(binding_id, None)
                    self._version += 1
                return active
        except Exception:
            with self._condition:
                self._active.pop(binding_id, None)
                self._version += 1
            return False

    @contextmanager
    def mutation(self, binding_id):
        """Fence both sides of commit, including reads begun after the drop."""
        with self._condition:
            self._version += 1
            self._active.pop(binding_id, None)
            self._mutating[binding_id] += 1
            self._condition.notify_all()
        try:
            yield
        finally:
            with self._condition:
                self._version += 1
                self._active.pop(binding_id, None)
                self._mutating[binding_id] -= 1
                if not self._mutating[binding_id]:
                    del self._mutating[binding_id]
                self._condition.notify_all()

    def mutate(self, command, operation, **options):
        """Bracket one canonical binding command through its store's settlement."""
        with self.mutation(command.binding_id):
            return operation(command, **options)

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
                self._healthy
                and type(binding) is LocalShellBrowserBinding
                and binding.binding_id == binding_id
                and binding.active
                and binding.installation_id == self._installation_id
                and binding.shell_origin == self._shell_origin
            )

    def disable(self) -> None:
        with self._condition:
            self._healthy = False
            self._active.clear()
            self._condition.notify_all()


_CANONICAL_GATE_ALLOWS = BrowserBindingAuthorityGate.allows
_CANONICAL_SNAPSHOT_ALLOWS = BrowserBindingAuthorityGate.allows_in_storage
