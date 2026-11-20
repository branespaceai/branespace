from typing import Protocol

from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ResourceOwnershipStore(Protocol):
    def get_owned_many(
        self, resource_ids: tuple[str, ...], principal_scope: PrincipalScope
    ) -> tuple[ResourceOwnership | None, ...]:
        """Validate at most 100 exact distinct IDs in the caller's original snapshot.

        Results align with input order. Absent, foreign and restored-excluded
        IDs return None; malformed present canonical evidence denies the set.
        An empty tuple performs no I/O. No observation survives this call.
        """
        ...

    def get_owned_branes(
        self, resource_ids: tuple[str, ...], principal_scope: PrincipalScope
    ) -> tuple[Brane | None, ...]:
        """Return each resource's validated brane from the same private ownership graph."""
        ...

    def require_private_scope(self, principal_scope: PrincipalScope) -> None:
        """Validate the exact principal, space and canonical ownership graph."""
        ...

    def create(self, ownership: ResourceOwnership, *, scope: TransactionScope) -> None: ...

    def get_owned(
        self, resource_id: str, principal_scope: PrincipalScope, *, brane_type: str | None = None
    ) -> ResourceOwnership | None:
        """Validate canonical ownership and an optional exact resource type.

        Missing ownership returns None. A present resource of a different
        requested type raises ResourceAuthorityError after provenance checks.
        """
        ...
