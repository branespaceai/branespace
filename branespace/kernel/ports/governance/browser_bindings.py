"""Method-owned persistence for canonical local Shell browser authority.

Each operation owns one selected session. Mutations atomically publish the
canonical event, brane and projection. Unknown transaction outcomes remain the
substrate's typed unknown outcomes, never an ordinary BindingStoreError.
"""

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.governance.http_command_authority import (
    LocalShellBrowserBinding,
    LocalShellBrowserBindingRegistration,
    LocalShellBrowserBindingRevocation,
)


class BindingStoreError(RuntimeError):
    """Raised when browser-binding durable state cannot be established safely."""


class BindingConflictError(BindingStoreError):
    """A durable idempotency or lifecycle identity was reused incompatibly."""


class BindingQuotaExceededError(BindingStoreError):
    """The transactionally enforced active-binding quota was reached."""


class BindingNotFoundError(BindingStoreError):
    """The target binding does not exist."""


class BindingProjectionError(BindingStoreError):
    """Canonical binding events cannot rebuild one valid projection."""


@dataclass(frozen=True, slots=True)
class LocalShellBrowserBindingMutation:
    binding: LocalShellBrowserBinding
    created: bool


class LocalShellBrowserBindingStore(Protocol):
    def get(self, binding_id: str) -> LocalShellBrowserBinding | None: ...
    def get_by_registration_request(
        self, registration_request_id: str
    ) -> LocalShellBrowserBinding | None: ...
    def is_active(self, binding_id: str, *, installation_id: str, shell_origin: str) -> bool: ...
    def list_for_installation(
        self, installation_id: str, *, limit: int = 16
    ) -> tuple[LocalShellBrowserBinding, ...]: ...
    def register(
        self, registration: LocalShellBrowserBindingRegistration, *, active_binding_limit: int
    ) -> LocalShellBrowserBindingMutation: ...
    def revoke(
        self, revocation: LocalShellBrowserBindingRevocation
    ) -> LocalShellBrowserBindingMutation: ...
    def record_last_used(self, *, binding_id: str) -> None: ...
    def rebuild_projection(self) -> int: ...


def canonical_binding_is_active(
    self: LocalShellBrowserBindingStore,
    binding_id: str,
    *,
    installation_id: str,
    shell_origin: str,
) -> bool:
    """The canonical get-and-test implementation, without additional store policy."""
    binding = self.get(binding_id)
    return (
        binding is not None
        and binding.active
        and binding.installation_id == installation_id
        and binding.shell_origin == shell_origin
    )
