"""Personal node custody and independently verified enrollment proof boundary."""

from typing import Protocol

from branespace.kernel.domain.governance.managed_identity import LocalManagedNodeBinding
from branespace.kernel.ports.substrate.transactions import TransactionScope


class LocalNodeBindingStore(Protocol):
    def get(
        self, binding_id: str, *, local_principal_id: str
    ) -> LocalManagedNodeBinding | None: ...

    def for_context(
        self, context_id: str, *, local_principal_id: str
    ) -> LocalManagedNodeBinding | None: ...

    def create(self, binding: LocalManagedNodeBinding, *, scope: TransactionScope) -> None: ...

    def update(
        self,
        binding: LocalManagedNodeBinding,
        *,
        expected_revision: int,
        event_type: str,
        scope: TransactionScope,
    ) -> None: ...


class LocalNodeProofOwner(Protocol):
    """Trusted app owns a live TLS Bearer proof, never a supplied receipt document."""

    def require_verified(
        self,
        binding: LocalManagedNodeBinding,
        *,
        node_id: str,
        node_revision: int,
        scope: TransactionScope,
    ) -> None: ...
