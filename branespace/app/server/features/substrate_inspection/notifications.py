"""HTTP adaptation of the local inbox and existing background-work owners."""

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.notifications.storage import notification_session
from branespace.app.services.substrate_inspection.work.dtos import (
    BackgroundWorkInvalidRequest,
)
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.kernel.domain.substrate.notifications import NotificationNotFound
from branespace.surfaces.http.features.notifications.contracts import (
    NotificationCenterInvalidRequest,
    NotificationCenterNotFound,
    NotificationCenterUnavailable,
)


class AppNotificationCenterEndpoint:
    def __init__(self, *, app_home: Path, storage_provider=None, expected_history=None) -> None:
        self.home = app_home
        self._provider, self._history = storage_provider, expected_history

    def _storage(self):
        return (
            select_core_storage(self.home).conversation_storage()
            if self._provider is None
            else self._provider
        )

    def notifications(self, *, limit=50, before=None, include_dismissed=False):
        try:
            with notification_session(
                self._storage(), readonly=True, expected_history=self._history
            ) as (service, _):
                page = service.list_page(
                    limit=limit,
                    before=before,
                    include_dismissed=include_dismissed,
                )
                return {
                    "items": [_notice(item) for item in page.items],
                    "unread_count": page.unread_count,
                    "next_cursor": None if page.next_cursor is None else str(page.next_cursor),
                    "revision": page.revision,
                    "observed_at": datetime.now(UTC).isoformat(),
                }
        except Exception:
            raise NotificationCenterUnavailable from None

    def attention(self, *, notification_id: str, action: str):
        if action not in {"read", "dismiss"}:
            raise NotificationCenterInvalidRequest
        try:
            with notification_session(self._storage(), expected_history=self._history) as (
                service,
                scope,
            ):
                command = service.mark_read if action == "read" else service.dismiss
                return _notice(command(notification_id, scope=scope))
        except NotificationNotFound:
            raise NotificationCenterNotFound from None
        except Exception:
            raise NotificationCenterUnavailable from None

    def background_work(self, *, limit=50, cursor=None):
        try:
            return asdict(
                read_background_work(
                    self.home,
                    limit=limit,
                    cursor=cursor,
                    storage_provider=self._storage(),
                    expected_history=self._history,
                )
            )
        except BackgroundWorkInvalidRequest:
            raise NotificationCenterInvalidRequest from None
        except Exception:
            raise NotificationCenterUnavailable from None


def _notice(item) -> dict:
    return {
        "notification_id": item.notification_id,
        "revision": item.revision,
        "source_kind": item.source_kind,
        "source_id": item.source_id,
        "title": item.title,
        "body": item.body,
        "severity": item.severity,
        "created_at": item.created_at,
        "read_at": item.read_at,
        "dismissed_at": item.dismissed_at,
    }
