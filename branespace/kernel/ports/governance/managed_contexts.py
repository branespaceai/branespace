"""Canonical local managed-context custody; no identity or network operations."""

from typing import Protocol

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    LocalManagedContext,
    ManagedContextConfiguration,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ManagedContextStore(Protocol):
    """Reads use a caller snapshot; writes use its exact transaction participant."""

    def get(self, context_id: str, *, local_principal_id: str) -> LocalManagedContext | None: ...

    def list(self, local_principal_id: str) -> tuple[LocalManagedContext, ...]: ...

    def find_exact(
        self,
        local_principal_id: str,
        configuration: ManagedContextConfiguration,
        remote_scope: PrincipalScope,
    ) -> LocalManagedContext | None: ...

    def create(self, context: LocalManagedContext, *, scope: TransactionScope) -> None: ...

    def update(
        self, context: LocalManagedContext, *, expected_revision: int, scope: TransactionScope
    ) -> None: ...
