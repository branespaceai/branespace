from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.substrate.connections import (
    ConnectionDefaultRecord,
    ConnectionRecord,
)


class ConnectionStore(Protocol):
    def create(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionRecord: ...

    def update(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionRecord: ...

    def mark_disabled(self, *, connection_id: str) -> ConnectionRecord: ...
    def mark_deleted(self, *, connection_id: str) -> ConnectionRecord: ...
    def get(self, connection_id: str) -> ConnectionRecord | None: ...
    def list_records(self) -> tuple[ConnectionRecord, ...]: ...
    def set_global_default(
        self,
        *,
        connection_type_id: str,
        connection_id: str,
    ) -> ConnectionDefaultRecord: ...
    def get_global_default(self, connection_type_id: str) -> ConnectionDefaultRecord | None: ...


class ConnectionCurrentReader(Protocol):
    """Canonical revision fence used before resolving a selected credential."""

    def get_active_with_event_revision(
        self, connection_id: str
    ) -> tuple[ConnectionRecord, int]: ...
