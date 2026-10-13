from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.branes import Brane


class BraneReadError(RuntimeError):
    """Bounded diagnostic for a brane projection that cannot be inspected."""


class BraneStore(Protocol):
    def list_branes(self, *, limit: int) -> tuple[Brane, ...]:
        """At most 100 projections, ordered by creation timestamp and exact ID."""
        ...

    def create_brane(
        self,
        *,
        brane_id: str,
        brane_type: str,
        source_event_id: str,
    ) -> Brane: ...

    def get_brane(self, brane_id: str) -> Brane | None: ...
