from __future__ import annotations

from typing import Any, Protocol

from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
    ResponseConstructionSelectionSnapshot,
)
from branespace.kernel.domain.substrate.settings import Setting
from branespace.kernel.ports.substrate.transactions import TransactionScope

SETTINGS_READ_FAILED_REASON = "settings registry could not be read."


class SettingsReader(Protocol):
    def list_for_scope(self, *, scope_type: str, scope_id: str, limit: int) -> tuple[Setting, ...]:
        """Read at most 100 exact-scope settings, excluding typed plugin documents."""
        ...


class SettingsStore(SettingsReader, Protocol):
    def set_value(self, *, scope_type: str, scope_id: str, key: str, value: Any) -> None: ...

    def get(self, *, scope_type: str, scope_id: str, key: str) -> Setting | None: ...


class ResponseConstructionSelectionStore(Protocol):
    """Canonical selection custody within the caller's coherent storage session."""

    def inspect(self) -> ResponseConstructionSelectionSnapshot:
        """Require matching canonical evidence and projection in the current snapshot."""
        ...

    def replace_selection(
        self,
        *,
        expected_revision: int | None,
        selection: ResponseConstructionSelection,
        scope: TransactionScope,
    ) -> ResponseConstructionSelectionSnapshot:
        """Compare revision and write the event/projection in the caller's transaction."""
        ...
