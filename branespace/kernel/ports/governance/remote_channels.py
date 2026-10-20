from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.domain.substrate.events import Event


class RemoteChannelRecords(Protocol):
    """Indexed canonical facts, with no independent receipt database."""

    def latest(self, record_id: str) -> Event | None: ...

    def event(self, event_id: str) -> Event | None: ...

    def route_events(self, *, limit: int, before: int | None = None) -> tuple[Event, ...]: ...

    def profile_event(self, profile_id: str, revision: str) -> Event | None: ...

    def enabled_destination(
        self, plugin_id: str, account_id: str, chat_id: str
    ) -> Event | None: ...


class ChannelReceiveContext(Protocol):
    """No sender, approval consumer, command bus, grant writer or database."""

    @property
    def context_id(self) -> str: ...

    @property
    def active(self) -> bool: ...

    def offer(self, message: ChannelIncomingText) -> None: ...
