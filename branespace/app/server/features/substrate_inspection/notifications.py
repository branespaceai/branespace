"""HTTP adaptation of the local inbox and existing background-work owners."""

from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.services.governance.notifications.publication import (
    notification_service_for_connection,
)
from branespace.app.services.substrate_inspection.work.dtos import (
    BackgroundWorkInvalidRequest,
    BackgroundWorkUnavailable,
)
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.notifications import NotificationNotFound
from branespace.surfaces.http.features.notifications.contracts import (
    NotificationCenterInvalidRequest,
    NotificationCenterNotFound,
    NotificationCenterUnavailable,
)


class AppNotificationCenterEndpoint:
    def __init__(self, *, app_home: Path) -> None:
        self.home = app_home
        self.sessions = SQLiteDatabaseSessionFactory(database_path(app_home))

    def notifications(self, *, limit=50, before=None, include_dismissed=False):
        try:
            with self.sessions.readonly() as connection, sqlite_read_snapshot(connection):
                service, _, _ = notification_service_for_connection(connection)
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
            with self.sessions.existing() as connection:
                service, transactions, _ = notification_service_for_connection(connection)
                with transactions.transaction() as scope:
                    command = service.mark_read if action == "read" else service.dismiss
                    return _notice(command(notification_id, scope=scope))
        except NotificationNotFound:
            raise NotificationCenterNotFound from None
        except Exception:
            raise NotificationCenterUnavailable from None

    def background_work(self, *, limit=50, cursor=None):
        try:
            return asdict(read_background_work(self.home, limit=limit, cursor=cursor))
        except BackgroundWorkInvalidRequest:
            raise NotificationCenterInvalidRequest from None
        except BackgroundWorkUnavailable:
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
