from typing import Protocol

from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedMembership,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ManagedIdentityStore(Protocol):
    """All methods participate in the caller's coherent persistence session."""

    def get_binding(self, key: ExternalIdentityKey) -> ManagedMembership | None: ...

    def create_membership(
        self, membership: ManagedMembership, *, scope: TransactionScope
    ) -> None: ...

    def set_membership(
        self, membership: ManagedMembership, *, expected_revision: int, scope: TransactionScope
    ) -> None: ...
