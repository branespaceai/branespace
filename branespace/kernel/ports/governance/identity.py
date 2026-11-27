from typing import Protocol

from branespace.kernel.domain.governance.identity import LocalIdentity
from branespace.kernel.ports.substrate.transactions import TransactionScope


class LocalIdentityStore(Protocol):
    """One home binding, validated against its canonical graph and event facts."""

    def read(self) -> LocalIdentity | None:
        """A returned binding proves its principal owns its private space in this observation."""
        ...

    def create(self, identity: LocalIdentity, *, scope: TransactionScope) -> None: ...
