"""Canonical, content-free receipts for proposals refused before a tool Move."""

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ToolProposalRejectionPersistenceError(RuntimeError):
    """A fixed integrity failure, never rejected content or an effect outcome."""


class ToolProposalRejectionStore(Protocol):
    def list_for_run(self, run_id: str) -> tuple[Event, ...]:
        """Validate the complete bounded canonical lineage, also after restart."""
        ...

    def append(
        self,
        *,
        scope: TransactionScope,
        payload: Mapping[str, Any],
        expected_job_id: str,
        expected_binding_digest: str,
    ) -> Event:
        """Require the exact completed model prefix and no reserved tool effect."""
        ...
