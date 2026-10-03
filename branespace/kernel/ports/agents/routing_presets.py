"""Persistence of one closed routing Profile family, never execution authority."""

from typing import Protocol

from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileRecord


class RoutingProfileStore(Protocol):
    def get(self, profile_id: str) -> RoutingProfileRecord | None: ...

    def save(self, record: RoutingProfileRecord) -> None: ...

    def list_records(
        self, *, limit: int, after_profile_id: str | None, include_deleted: bool = False
    ) -> tuple[RoutingProfileRecord, ...]: ...
