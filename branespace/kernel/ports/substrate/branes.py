from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.branes import Brane


class BraneStore(Protocol):
    def create_brane(
        self,
        *,
        brane_id: str,
        brane_type: str,
        source_event_id: str,
    ) -> Brane: ...

    def get_brane(self, brane_id: str) -> Brane | None: ...
