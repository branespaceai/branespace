"""Write one notification and its existing evidence and inbox projections."""

import json
from dataclasses import dataclass

from branespace.data_layer.common.agent_custody.graph_sets.command import (
    original_graph_command,
    write_graph,
)
from branespace.data_layer.common.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    relation_set_savepoint,
)
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.canonical_commands import ObservedBraneCommands
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.domain.substrate.branes import RelationDraft
from branespace.kernel.domain.substrate.notifications import (
    NOTIFICATION_BRANE_TYPE,
    NOTIFICATION_SCOPE,
    NOTIFICATION_SOURCE,
    PUBLISHED,
    NotificationConflict,
    NotificationDraft,
    NotificationsUnavailable,
    identity,
)
from branespace.kernel.services.status.notifications import (
    notification_event_payload,
    notification_evidence_links,
    notification_from_event,
)

_COLUMNS = (
    "notification_id",
    "source_kind",
    "source_id",
    "source_key",
    "source_scope",
    "release_id",
    "title",
    "body",
    "severity",
    "evidence_json",
    "published_event_sequence",
)


def publication_candidate(store, notification_id):
    """Read readiness and absence together. Existing notices retain full graph validation."""
    methods = store._publication_readers
    if any(
        getattr(getattr(store, name), "__func__", None) is not original
        for name, original in methods
    ):
        store.require_ready()
        return store.get(notification_id)
    identity(notification_id)
    with store._read_snapshot():
        projected = store._ready(notification_id)
        if not projected["notice_present"]:
            return None
        return store.get(notification_id)


def projection_readiness(connection, *, dialect, notification_id=None):
    from branespace.data_layer.common.agent_custody.currentness.parents import _read

    native = _Native(dialect)
    table = native.table
    extra = ""
    parameters = {}
    if notification_id is not None:
        extra = (
            f",CASE WHEN EXISTS (SELECT 1 FROM {table('notifications')} "
            f"WHERE notification_id={native.bind('notice_id')}) THEN 1 ELSE 0 END AS notice_present"
        )
        parameters["notice_id"] = notification_id
    sql = (
        f"SELECT p.*,s.actual_notices,s.actual_attention,s.actual_inbox,s.actual_unread,"
        f"(SELECT COALESCE(MAX(sequence),0) FROM {table('events')} "
        "WHERE source='kernel.notifications') AS canonical_sequence,"
        f"(SELECT COALESCE(MAX(last_event_sequence),0) FROM {table('notification_attention')}) "
        f"AS latest_attention{extra} FROM {table('notification_projection')} p "
        f"LEFT JOIN {table('notification_projection_state')} s ON s.singleton=p.singleton "
        "WHERE p.singleton=1"
    )
    rows = _read(connection, sql, parameters, dialect=dialect, bound=1)
    if len(rows) != 1 or any(
        rows[0][left] != rows[0][right]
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
    return rows[0]


def publish_new(store, draft, *, scope, events, branes, relations, transactions, commands, dialect):
    if (
        type(draft) is not NotificationDraft
        or scope is None
        or type(commands) is not ObservedBraneCommands
        or commands._transactions is not transactions
        or commands._events is not events
        or commands._branes is not branes
        or commands._relations is not relations
        or store._connection is not transactions._connection
        or transactions._scope is not scope
        or not original_graph_command()
        or not commands._native_graph_available(ordinary_writer=True)
    ):
        return NotImplemented
    transactions.require_active(scope)
    fields = dict(
        event_type=PUBLISHED,
        actor_id=draft.source_id,
        source=NOTIFICATION_SOURCE,
        payload=notification_event_payload(PUBLISHED, draft, None),
    )
    links = tuple(
        (key, RelationDraft("core.notification.evidence", parts), 0)
        for key, parts in notification_evidence_links(draft)
    )
    writer = RelationProjectionWriter(store._connection, transactions, dialect)
    with repository_write(events, scope), relation_set_savepoint(writer):
        result = write_graph(
            writer,
            events,
            (fields,),
            allowed={(PUBLISHED, NOTIFICATION_SOURCE)},
            nodes=((draft.notification_id, NOTIFICATION_BRANE_TYPE, 0),),
            links=links,
            notice=NoticeProjection(draft),
        )
        if result is NotImplemented:
            return NotImplemented
        (event,), _, _ = result
        notice = notification_from_event(event, None)
        if notice.draft != draft:
            raise NotificationConflict("Notification publication differs from its canonical event.")
    return notice


@dataclass(frozen=True, slots=True)
class NoticeProjection:
    draft: NotificationDraft

    def values(self):
        return {
            **{name: getattr(self.draft, name) for name in _COLUMNS[:-2]},
            "evidence_json": json.dumps(self.draft.payload()["evidence"], sort_keys=True),
            "recipient": NOTIFICATION_SCOPE,
        }

    def write_document(self, writer, graph, event_id):
        values = (*graph, event_id, *self.values().values())
        if writer.dialect == "sqlite":
            sql = (
                "INSERT INTO notification_graph_publications VALUES ("
                + ",".join("?" for _ in values)
                + ")"
            )
            writer.connection.execute(sql, values).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(
                writer.connection,
                "CALL core_publish_notification_graph(" + ",".join("%s" for _ in values) + ")",
                values,
            )

    def add_postgres(self, ctes, params, expected, event_id):
        values = self.values()
        params.update(values, notice_event=event_id)
        cols = ",".join(_COLUMNS)
        values_sql = ",".join(f"%({name})s" for name in _COLUMNS[:-1])
        ctes.extend(
            (
                f"written_notice AS (INSERT INTO notifications ({cols}) SELECT {values_sql},e.sequence "
                "FROM written_events e JOIN written_branes b ON b.id=%(notification_id)s "
                "WHERE e.id=%(notice_event)s RETURNING notification_id,published_event_sequence)",
                "written_attention AS (INSERT INTO notification_attention "
                "(notification_id,recipient_scope,revision,last_event_sequence,published_event_sequence) "
                "SELECT notification_id,%(recipient)s,1,published_event_sequence,published_event_sequence "
                "FROM written_notice RETURNING published_event_sequence)",
                "written_watermark AS (UPDATE notification_projection SET event_sequence=a.published_event_sequence,"
                "notice_count=notice_count+1,inbox_count=inbox_count+1,unread_count=unread_count+1 "
                "FROM written_attention a WHERE singleton=1 AND event_sequence<a.published_event_sequence "
                "RETURNING singleton)",
            )
        )
        expected.update(notice=1, attention=1, watermark=1)

    def server_statements(self, dialect, event_id):
        native, values = _Native(dialect), self.values()
        values["notice_event"] = event_id
        sequence = f"(SELECT sequence FROM {native.table('events')} WHERE id={native.bind('notice_event')})"

        def binding(name):
            if (
                dialect == "oracle"
                and name in ("source_scope", "release_id", "body")
                and values[name] == ""
            ):
                del values[name]
                return "EMPTY_CLOB()"
            return native.bind(name)

        sql = (
            f"INSERT INTO {native.table('notifications')} ("
            + ",".join(_COLUMNS)
            + ") VALUES ("
            + ",".join(binding(name) for name in _COLUMNS[:-1])
            + ","
            + sequence
            + ");",
            f"INSERT INTO {native.table('notification_attention')} "
            "(notification_id,recipient_scope,revision,last_event_sequence,published_event_sequence) VALUES ("
            f"{native.bind('notification_id')},{native.bind('recipient')},1,{sequence},{sequence});",
            f"UPDATE {native.table('notification_projection')} SET event_sequence={sequence},"
            "notice_count=notice_count+1,inbox_count=inbox_count+1,unread_count=unread_count+1 "
            f"WHERE singleton=1 AND event_sequence<{sequence};",
            (
                "IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Notification watermark changed'); END IF;"
                if dialect == "oracle"
                else "IF @@ROWCOUNT<>1 THROW 50001,'Notification watermark changed',1;"
            ),
        )
        clobs = tuple(
            name
            for name in ("source_scope", "release_id", "body", "evidence_json")
            if name in values
        )
        return sql, values, clobs

    def receipt_fields(self, dialect):
        native = _Native(dialect)
        fields = [f"n.{name} AS notice_{name}" for name in _COLUMNS]
        if dialect == "oracle":
            from branespace.data_layer.oracle.substrate.notification_text import (
                notification_lob_lengths,
            )

            fields.extend(notification_lob_lengths(prefix="notice_"))
        fields.extend(
            f"a.{name} AS attention_{name}"
            for name in ("revision", "last_event_sequence", "published_event_sequence")
        )
        joins = (
            f" LEFT JOIN {native.table('notifications')} n ON s.selector_index=0 "
            f"AND n.notification_id={native.bind('receipt_notice')} "
            f"LEFT JOIN {native.table('notification_attention')} a ON a.notification_id=n.notification_id "
            f"AND a.recipient_scope={native.bind('receipt_recipient')} "
        )
        return (
            fields,
            joins,
            dict(receipt_notice=self.draft.notification_id, receipt_recipient=NOTIFICATION_SCOPE),
        )

    def require_receipt(self, row, *, dialect):
        values = self.values()
        sequence = row["sequence"]
        fields = {name: row["notice_" + name] for name in _COLUMNS[:-2]}
        if dialect == "oracle":
            from branespace.data_layer.oracle.substrate.notification_text import (
                restore_empty_notification_text,
            )

            restore_empty_notification_text(fields, row, prefix="notice_")
        # Native JSON columns can return equivalent JSON with different whitespace.
        if (
            any(value != values[name] for name, value in fields.items())
            or json.loads(row["notice_evidence_json"]) != self.draft.payload()["evidence"]
            or row["notice_published_event_sequence"] != sequence
            or row["attention_revision"] != 1
            or row["attention_last_event_sequence"] != sequence
            or row["attention_published_event_sequence"] != sequence
        ):
            raise NotificationConflict("Notification projection differs from its canonical event.")
