from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.notifications import (
    DISMISSED,
    NOTIFICATION_BRANE_TYPE,
    NOTIFICATION_SCOPE,
    PUBLISHED,
    READ,
    Notification,
    NotificationDraft,
    NotificationEvidence,
    NotificationPage,
    NotificationsUnavailable,
    identity,
)
from branespace.kernel.services.status.notifications import (
    notification_evidence_links,
    notification_from_event,
    project_notification_links,
    require_notification_evidence,
)

_EVENT_COLUMNS = (
    "sequence",
    "id",
    "event_type",
    "actor_id",
    "source",
    "payload_json",
    "created_at",
)
_SELECT = (
    "SELECT n.*,a.recipient_scope,a.read_event_sequence,a.dismissed_event_sequence,"
    "a.revision,a.last_event_sequence,a.published_event_sequence AS attention_published_sequence,"
    "b.brane_type,b.source_event_id,"
    + ",".join(
        f"{prefix}.{name} AS {prefix}_{name}"
        for prefix in ("p", "r", "d")
        for name in _EVENT_COLUMNS
    )
    + " FROM notifications n LEFT JOIN notification_attention a USING(notification_id)"
    " LEFT JOIN branes b ON b.id=n.notification_id"
    " LEFT JOIN events p ON p.sequence=n.published_event_sequence"
    " LEFT JOIN events r ON r.sequence=a.read_event_sequence"
    " LEFT JOIN events d ON d.sequence=a.dismissed_event_sequence"
)


class SQLiteNotificationRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @contextmanager
    def _read_snapshot(self):
        owned = not self._connection.in_transaction
        try:
            if owned:
                self._connection.execute("BEGIN")
            yield
        except sqlite3.Error as exc:
            raise NotificationsUnavailable("notification projection is unavailable") from exc
        finally:
            if owned and self._connection.in_transaction:
                self._connection.execute("ROLLBACK")

    def require_ready(self) -> None:
        self._ready()

    def _ready(self):
        """Verify physical counters and indexed heads in the current snapshot."""
        try:
            row = self._connection.execute(
                """SELECT p.*,
                  (SELECT COALESCE(MAX(sequence),0) FROM events
                     WHERE source='kernel.notifications') AS canonical_sequence,
                  s.actual_notices,s.actual_attention,s.actual_inbox,s.actual_unread,
                  (SELECT COALESCE(MAX(last_event_sequence),0)
                     FROM notification_attention) AS latest_attention
                FROM notification_projection p LEFT JOIN notification_projection_state s
                  ON s.singleton=p.singleton WHERE p.singleton=1"""
            ).fetchone()
            if row is None or any(
                row[left] != row[right]
                for left, right in (
                    ("event_sequence", "canonical_sequence"),
                    ("event_sequence", "latest_attention"),
                    ("notice_count", "actual_notices"),
                    ("notice_count", "actual_attention"),
                    ("inbox_count", "actual_inbox"),
                    ("unread_count", "actual_unread"),
                )
            ):
                raise NotificationsUnavailable("notification projection is incomplete")
            return row
        except sqlite3.Error as exc:
            raise NotificationsUnavailable("notification projection is unavailable") from exc

    def get(self, notification_id: str) -> Notification | None:
        identity(notification_id)
        with self._read_snapshot():
            row = self._connection.execute(
                _SELECT + " WHERE n.notification_id=?", (notification_id,)
            ).fetchone()
            if row is None:
                return None
            notice = self._decode(row)
            self._require_evidence((notice,))
            return notice

    def unread_count(self) -> int:
        with self._read_snapshot():
            return self._ready()["unread_count"]

    def list_page(
        self,
        *,
        limit: int = 50,
        before: str | None = None,
        include_dismissed: bool = False,
        attention_filter: str | None = None,
    ) -> NotificationPage:
        if type(limit) is not int or not 1 <= limit <= 100 or type(include_dismissed) is not bool:
            raise ValueError("notification page is invalid")
        if attention_filter not in (None, "unread", "dismissed"):
            raise ValueError("notification attention filter is invalid")
        if before is not None and (
            type(before) is not str
            or not before.isascii()
            or not before.isdecimal()
            or not 1 <= len(before) <= 16
            or before.startswith("0")
            or not 1 <= int(before) < 2**53
        ):
            raise ValueError("notification cursor is invalid")
        with self._read_snapshot():
            marker = self._ready()
            conditions = []
            arguments = []
            if attention_filter == "dismissed":
                conditions.append("a.inbox_state=0")
            elif attention_filter == "unread":
                conditions.append("a.unread_state=1")
            elif not include_dismissed:
                conditions.append("a.inbox_state=1")
            if before is not None:
                conditions.append("a.published_event_sequence<?")
                arguments.append(int(before))
            rows = self._connection.execute(
                _SELECT.replace(
                    " FROM notifications n",
                    " FROM (SELECT a.notification_id,a.published_event_sequence "
                    "FROM notification_attention a"
                    + (" WHERE " + " AND ".join(conditions) if conditions else "")
                    + " ORDER BY a.published_event_sequence DESC LIMIT ?) selected "
                    "JOIN notifications n ON n.notification_id=selected.notification_id",
                    1,
                )
                + " ORDER BY selected.published_event_sequence DESC",
                (*arguments, limit + 1),
            ).fetchall()
            notices = tuple(self._decode(row) for row in rows)
            self._require_evidence(notices)
            items, has_more = notices[:limit], len(notices) > limit
            return NotificationPage(
                items=items,
                next_cursor=str(items[-1].published_sequence) if has_more else None,
                has_more=has_more,
                unread_count=marker["unread_count"],
                revision=marker["event_sequence"],
            )

    def publish_new(self, draft, *, scope, events, branes, relations, transactions, commands):
        from branespace.data_layer.agent_custody.graph_sets.notifications import publish_new

        if type(self) is not SQLiteNotificationRepository or any(
            getattr(getattr(self, name), "__func__", None) is not original
            for name, original in _PUBLICATION_METHODS
        ):
            return NotImplemented
        return publish_new(self, draft, scope=scope, events=events, branes=branes, relations=relations,
                           transactions=transactions, commands=commands, dialect="sqlite")

    def put(self, notification: Notification, *, event: Event) -> None:
        if not self._connection.in_transaction:
            raise ValueError("notification projection requires a transaction")
        current = self.get(notification.notification_id)
        expected = notification_from_event(event, current)
        if expected != notification:
            raise ValueError("notification projection differs from its canonical event")
        if event.event_type == PUBLISHED:
            self._connection.execute(
                """INSERT INTO notifications
                  (notification_id,source_kind,source_id,source_key,source_scope,release_id,
                   title,body,severity,evidence_json,published_event_sequence)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    notification.notification_id,
                    notification.source_kind,
                    notification.source_id,
                    notification.source_key,
                    notification.source_scope,
                    notification.release_id,
                    notification.title,
                    notification.body,
                    notification.severity,
                    json.dumps(notification.payload()["evidence"], sort_keys=True),
                    notification.published_sequence,
                ),
            )
            self._connection.execute(
                "INSERT INTO notification_attention"
                "(notification_id,recipient_scope,revision,last_event_sequence,published_event_sequence) "
                "VALUES(?,?,1,?,?)",
                (notification.notification_id, NOTIFICATION_SCOPE, event.sequence, event.sequence),
            )
        else:
            self._connection.execute(
                """UPDATE notification_attention SET read_event_sequence=
                     COALESCE(read_event_sequence,?), dismissed_event_sequence=?,
                     revision=?,last_event_sequence=? WHERE notification_id=?""",
                (
                    event.sequence,
                    event.sequence if event.event_type == DISMISSED else None,
                    notification.revision,
                    event.sequence,
                    notification.notification_id,
                ),
            )
        self._connection.execute(
            """UPDATE notification_projection SET event_sequence=?,notice_count=notice_count+?,
                 inbox_count=inbox_count+?,unread_count=unread_count+? WHERE singleton=1""",
            (
                event.sequence,
                int(current is None),
                int(not current) - int(event.event_type == DISMISSED),
                int(current is None) - int(current is not None and not current.is_read),
            ),
        )

    def rebuild(self) -> None:
        if not self._connection.in_transaction:
            raise ValueError("notification rebuild requires a transaction")
        rows = self._connection.execute(
            "SELECT * FROM events WHERE source='kernel.notifications' ORDER BY sequence"
        ).fetchall()
        self._connection.execute("DELETE FROM notification_attention")
        self._connection.execute("DELETE FROM notifications")
        self._connection.execute("DELETE FROM notification_projection")
        self._connection.execute("INSERT INTO notification_projection(singleton) VALUES(1)")
        branes, relations = (
            SQLiteBraneStore(self._connection),
            SQLiteRelationStore(self._connection),
        )
        for row in rows:
            event = event_from_row(row)
            notice = notification_from_event(event, self.get(event.payload["notification_id"]))
            project_notification_links(notice, branes, relations)
            self.put(notice, event=event)
        self.require_ready()

    def _require_evidence(self, notices):
        try:
            identities = tuple(
                identity
                for notice in notices
                for identity, _ in notification_evidence_links(notice)
            )
            relations = SQLiteRelationStore(self._connection).get_relations(identities)
            for notice in notices:
                require_notification_evidence(notice, relations)
        except (TypeError, ValueError, KeyError, IndexError) as exc:
            raise NotificationsUnavailable("notification evidence is invalid") from exc

    def _decode(self, row) -> Notification:
        try:
            draft = NotificationDraft(
                **{
                    name: row[name]
                    for name in (
                        "source_kind",
                        "source_id",
                        "source_key",
                        "source_scope",
                        "release_id",
                        "title",
                        "body",
                        "severity",
                    )
                },
                evidence=tuple(
                    NotificationEvidence(**item) for item in json.loads(row["evidence_json"])
                ),
            )
            result = notification_from_event(_event(row, "p"), None)
            if row["read_event_sequence"] is not None and (
                row["read_event_sequence"] != row["dismissed_event_sequence"]
            ):
                read = _event(row, "r")
                if read.event_type != READ:
                    raise ValueError("read projection lacks its exact fact")
                result = notification_from_event(read, result)
            if row["dismissed_event_sequence"] is not None:
                dismissed = _event(row, "d")
                if dismissed.event_type != DISMISSED:
                    raise ValueError("dismissed projection lacks its exact fact")
                result = notification_from_event(dismissed, result)
            if (
                row["recipient_scope"] != NOTIFICATION_SCOPE
                or draft != result.draft
                or row["notification_id"] != result.notification_id
                or row["revision"] != result.revision
                or row["last_event_sequence"] != result.last_event_sequence
                or row["attention_published_sequence"] != result.published_sequence
                or row["brane_type"] != NOTIFICATION_BRANE_TYPE
                or row["source_event_id"] != result.published_event_id
            ):
                raise ValueError("notification projection differs from its canonical facts")
            return result
        except (TypeError, ValueError, KeyError, IndexError) as exc:
            raise NotificationsUnavailable("notification projection is invalid") from exc


def _event(row, prefix) -> Event:
    values = {name: row[f"{prefix}_{name}"] for name in _EVENT_COLUMNS}
    values["payload"] = json.loads(values.pop("payload_json"))
    return Event(**values)


_PUBLICATION_METHODS = tuple(
    (name, getattr(SQLiteNotificationRepository, name)) for name in ("require_ready", "get", "put")
)
