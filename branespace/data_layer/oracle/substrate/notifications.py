"""Native local-operator notification projection under the selected writer."""

from __future__ import annotations

import json
from contextlib import contextmanager

from oracledb import Connection, Error

from branespace.data_layer.oracle.database.records import insert
from branespace.data_layer.oracle.database.snapshots import authority_snapshot
from branespace.data_layer.oracle.database.statements import (
    execute as native_execute,
)
from branespace.data_layer.oracle.database.statements import (
    row as native_row,
)
from branespace.data_layer.oracle.database.statements import (
    rows as native_rows,
)
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.events import _event as event_from_row
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
_OPTIONAL_TEXT_LOBS = ("source_scope", "release_id", "body")
_SELECT = (
    "SELECT n.*,"
    + ",".join(f"DBMS_LOB.GETLENGTH(n.{name}) AS {name}_length" for name in _OPTIONAL_TEXT_LOBS)
    + ",a.recipient_scope,a.read_event_sequence,a.dismissed_event_sequence,"
    "a.revision,a.last_event_sequence,"
    "a.published_event_sequence AS attention_published_sequence,b.brane_type,b.source_event_id,"
    + ",".join(
        f"{prefix}.{name} AS {prefix}_{name}"
        for prefix in ("p", "r", "d")
        for name in _EVENT_COLUMNS
    )
    + " FROM notifications n LEFT JOIN notification_attention a ON "
    "a.notification_id=n.notification_id LEFT JOIN branes b ON b.id=n.notification_id LEFT JOIN "
    "events p ON p.sequence=n.published_event_sequence LEFT JOIN events r ON "
    "r.sequence=a.read_event_sequence LEFT JOIN events d ON d.sequence=a.dismissed_event_sequence"
)


class OracleNotificationRepository:
    def __init__(self, connection: Connection, transactions: OracleUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions

    @contextmanager
    def _read_snapshot(self):
        try:
            with authority_snapshot(self._connection, self._transactions):
                yield
        except Error as exc:
            raise NotificationsUnavailable("notification projection is unavailable") from exc

    def require_ready(self) -> None:
        self._ready()

    def _ready(self):
        """Compare native physical evidence with the independent app marker."""
        try:
            row = native_row(
                self._connection,
                "SELECT p.*,s.actual_notices,s.actual_attention,s.actual_inbox,s.actual_unread,"
                "(SELECT COALESCE(MAX(sequence),0) FROM events "
                "WHERE source='kernel.notifications') AS canonical_sequence,"
                "(SELECT COALESCE(MAX(last_event_sequence),0) FROM notification_attention) "
                "AS latest_attention FROM notification_projection p "
                "LEFT JOIN notification_projection_state s ON s.singleton=p.singleton "
                "WHERE p.singleton=1",
            )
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
        except Error as exc:
            raise NotificationsUnavailable("notification projection is unavailable") from exc

    def get(self, notification_id: str) -> Notification | None:
        identity(notification_id)
        with self._read_snapshot():
            row = native_row(
                self._connection,
                _SELECT + " WHERE n.notification_id=:notification_id",
                {"notification_id": notification_id},
            )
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
            or (not before.isdecimal())
            or (not 1 <= len(before) <= 16)
            or before.startswith("0")
            or (not 1 <= int(before) < 2**53)
        ):
            raise ValueError("notification cursor is invalid")
        conditions = []
        if attention_filter == "dismissed":
            conditions.append("a.inbox_state=0")
        elif attention_filter == "unread":
            conditions.append("a.unread_state=1")
        elif not include_dismissed:
            conditions.append("a.inbox_state=1")
        if before is not None:
            conditions.append("a.published_event_sequence<:before_sequence")
        parameters = {"limit": limit + 1}
        if before is not None:
            parameters["before_sequence"] = int(before)
        with self._read_snapshot():
            marker = self._ready()
            rows = native_rows(
                self._connection,
                _SELECT.replace(
                    " FROM notifications n",
                    " FROM (SELECT a.notification_id,a.published_event_sequence "
                    "FROM notification_attention a"
                    + (" WHERE " + " AND ".join(conditions) if conditions else "")
                    + " ORDER BY a.published_event_sequence DESC "
                    "FETCH FIRST :limit ROWS ONLY) selected "
                    "JOIN notifications n ON n.notification_id=selected.notification_id",
                    1,
                )
                + " ORDER BY selected.published_event_sequence DESC",
                parameters,
            )
            notices = tuple(self._decode(row) for row in rows)
            self._require_evidence(notices)
            items, has_more = (notices[:limit], len(notices) > limit)
            return NotificationPage(
                items=items,
                next_cursor=str(items[-1].published_sequence) if has_more else None,
                has_more=has_more,
                unread_count=marker["unread_count"],
                revision=marker["event_sequence"],
            )

    def publish_new(self, draft, *, scope, events, branes, relations, transactions, commands):
        from branespace.data_layer.agent_custody.graph_sets.notifications import publish_new

        if type(self) is not OracleNotificationRepository or any(
            getattr(getattr(self, name), "__func__", None) is not original
            for name, original in _PUBLICATION_METHODS
        ):
            return NotImplemented
        return publish_new(self, draft, scope=scope, events=events, branes=branes, relations=relations,
                           transactions=transactions, commands=commands, dialect="oracle")

    def put(self, notification: Notification, *, event: Event) -> None:
        self._transactions.require_writable(self._connection)
        with self._transactions.savepoint():
            current = self.get(notification.notification_id)
            expected = notification_from_event(event, current)
            if expected != notification:
                raise ValueError("notification projection differs from its canonical event")
            if event.event_type == PUBLISHED:
                insert(
                    self._connection,
                    "notifications",
                    {
                        "notification_id": notification.notification_id,
                        "source_kind": notification.source_kind,
                        "source_id": notification.source_id,
                        "source_key": notification.source_key,
                        "source_scope": notification.source_scope,
                        "release_id": notification.release_id,
                        "title": notification.title,
                        "body": notification.body,
                        "severity": notification.severity,
                        "evidence_json": json.dumps(
                            notification.payload()["evidence"], sort_keys=True
                        ),
                        "published_event_sequence": notification.published_sequence,
                    },
                    clob_parameters=("source_scope", "release_id", "body"),
                )
                native_execute(
                    self._connection,
                    "INSERT INTO "
                    "notification_attention(notification_id,recipient_scope,revision,last_event_sequence,"
                    "published_event_sequence) VALUES(:1,:2,1,:3,:4)",
                    (
                        notification.notification_id,
                        NOTIFICATION_SCOPE,
                        event.sequence,
                        notification.published_sequence,
                    ),
                )
            else:
                native_execute(
                    self._connection,
                    "UPDATE notification_attention SET read_event_sequence=                      "
                    "COALESCE(read_event_sequence,:1), dismissed_event_sequence=:2,                      "
                    "revision=:3,last_event_sequence=:4 WHERE notification_id=:5",
                    (
                        event.sequence,
                        event.sequence if event.event_type == DISMISSED else None,
                        notification.revision,
                        event.sequence,
                        notification.notification_id,
                    ),
                )
            watermark = native_execute(
                self._connection,
                "UPDATE notification_projection SET event_sequence=:1,notice_count=notice_count+:2,"
                "                  inbox_count=inbox_count+:3,unread_count=unread_count+:4 WHERE singleton=1",
                (
                    event.sequence,
                    int(current is None),
                    int(not current) - int(event.event_type == DISMISSED),
                    int(current is None) - int(current is not None and (not current.is_read)),
                ),
            )
            if watermark != 1:
                raise NotificationsUnavailable("notification projection watermark is unavailable")

    def rebuild(self) -> None:
        self._transactions.require_writable(self._connection)
        with self._transactions.savepoint():
            rows = native_rows(
                self._connection,
                "SELECT * FROM events WHERE source='kernel.notifications' ORDER BY sequence",
            )
            native_execute(self._connection, "DELETE FROM notification_attention")
            native_execute(self._connection, "DELETE FROM notifications")
            native_execute(self._connection, "DELETE FROM notification_projection")
            native_execute(
                self._connection, "INSERT INTO notification_projection(singleton) VALUES(1)"
            )
            branes, relations = (
                OracleBraneStore(self._connection, self._transactions),
                OracleRelationStore(self._connection, self._transactions),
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
            relations = OracleRelationStore(self._connection, self._transactions).get_relations(
                identities
            )
            for notice in notices:
                require_notification_evidence(notice, relations)
        except (TypeError, ValueError, KeyError, IndexError) as exc:
            raise NotificationsUnavailable("notification evidence is invalid") from exc

    def _decode(self, row) -> Notification:
        try:
            fields = {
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
            }
            # fetch_lobs=False can return None for an empty, non-NULL CLOB.
            # GETLENGTH(NULL) is NULL; only native zero-length proof converts it.
            for name in _OPTIONAL_TEXT_LOBS:
                if fields[name] is None and row[f"{name}_length"] == 0:
                    fields[name] = ""
            draft = NotificationDraft(
                **fields,
                evidence=tuple(
                    NotificationEvidence(**item) for item in json.loads(row["evidence_json"])
                ),
            )
            result = notification_from_event(_event(row, "p"), None)
            if (
                row["read_event_sequence"] is not None
                and row["read_event_sequence"] != row["dismissed_event_sequence"]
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
                or (row["revision"] != result.revision)
                or (row["last_event_sequence"] != result.last_event_sequence)
                or (row["attention_published_sequence"] != result.published_sequence)
                or (row["brane_type"] != NOTIFICATION_BRANE_TYPE)
                or (row["source_event_id"] != result.published_event_id)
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
    (name, getattr(OracleNotificationRepository, name)) for name in ("require_ready", "get", "put")
)
