"""Canonical one-use read/disclosure consent in the caller-owned transaction."""

from typing import Protocol

from branespace.kernel.domain.computer.resources.artifact_approvals import ComputerArtifactApproval
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ComputerArtifactApprovalPersistenceError(RuntimeError):
    """Canonical consent is unavailable; no external-effect outcome is inferred."""


class ComputerArtifactApprovalStore(Protocol):
    def get_by_id(self, approval_id: str) -> ComputerArtifactApproval | None: ...

    def create_prepared(
        self, *, scope: TransactionScope, approval: ComputerArtifactApproval, actor_id: str
    ) -> ComputerArtifactApproval: ...

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerArtifactApproval,
        replacement: ComputerArtifactApproval,
        now: str,
        actor_id: str,
    ) -> ComputerArtifactApproval: ...
