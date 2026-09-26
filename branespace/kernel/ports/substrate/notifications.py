from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.notifications import Notification, NotificationPage


class NotificationRepository(Protocol):
    def require_ready(self) -> None: ...

    def get(self, notification_id: str) -> Notification | None: ...

    def unread_count(self) -> int: ...

    def list_page(
        self, *, limit: int = 50, before: str | None = None, include_dismissed: bool = False
    ) -> NotificationPage: ...

    def put(self, notification: Notification, *, event: Event) -> None: ...
