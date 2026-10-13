"""Canonical static-recipient consent joined to exact connection and grant facts."""

from typing import Protocol

from branespace.kernel.domain.tools.remote.recipient_acceptance import StaticMcpRecipientAcceptance
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RecipientAcceptancePersistenceError(RuntimeError):
    """Fixed metadata failure without rejected contents or driver diagnostics."""


class RecipientAcceptanceConflict(RecipientAcceptancePersistenceError):
    """An exact predecessor, connection or grant changed; no implicit repair."""


class RecipientAcceptanceStore(Protocol):
    def get(self, acceptance_id: str) -> StaticMcpRecipientAcceptance | None: ...

    def require_current(
        self, expected: StaticMcpRecipientAcceptance
    ) -> StaticMcpRecipientAcceptance: ...

    def accept(
        self,
        *,
        scope: TransactionScope,
        expected: StaticMcpRecipientAcceptance | None,
        replacement: StaticMcpRecipientAcceptance,
        presenter_origin: str,
        presenter_decision_proof_digest: str,
        catalog_grant_event_id: str,
    ) -> StaticMcpRecipientAcceptance: ...

    def invalidate(
        self, *, scope: TransactionScope, expected: StaticMcpRecipientAcceptance
    ) -> StaticMcpRecipientAcceptance: ...

    def rebuild(
        self, *, scope: TransactionScope, acceptance_id: str
    ) -> StaticMcpRecipientAcceptance: ...
