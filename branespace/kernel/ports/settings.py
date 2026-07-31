from __future__ import annotations

from typing import Any, Protocol

from branespace.kernel.domain.substrate.settings import Setting


class SettingsStore(Protocol):
    def set_value(self, *, scope_type: str, scope_id: str, key: str, value: Any) -> None: ...

    def get(self, *, scope_type: str, scope_id: str, key: str) -> Setting | None: ...
