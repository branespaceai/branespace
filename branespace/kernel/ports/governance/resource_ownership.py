from typing import Protocol

from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ResourceOwnershipStore(Protocol):
    def require_private_scope(self, principal_scope: PrincipalScope) -> None:
        """Validate the exact principal, space and canonical ownership graph."""
        ...

    def create(self, ownership: ResourceOwnership, *, scope: TransactionScope) -> None: ...

    def get_owned(
        self, resource_id: str, principal_scope: PrincipalScope
    ) -> ResourceOwnership | None:
        """Constrain selection by scope, then validate canonical provenance."""
        ...
