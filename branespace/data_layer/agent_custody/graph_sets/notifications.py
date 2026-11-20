"""Write one notification and its existing evidence and inbox projections."""

import json
from importlib import import_module

from branespace.data_layer.agent_custody.graph_sets.command import (
    original_graph_command,
    write_graph,
)
from branespace.data_layer.agent_custody.graph_sets.write import (
    RelationProjectionWriter,
    relation_set_savepoint,
)
from branespace.data_layer.agent_custody.turns.graph import _Native
from branespace.data_layer.transactions.canonical_commands import ObservedBraneCommands
from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.substrate.branes import RelationDraft
from branespace.kernel.domain.substrate.notifications import (
    NOTIFICATION_BRANE_TYPE,
    NOTIFICATION_SCOPE,
    NOTIFICATION_SOURCE,
    PUBLISHED,
    NotificationConflict,
    NotificationDraft,
)
from branespace.kernel.services.status.notifications import (
    notification_event_payload,
    notification_evidence_links,
    notification_from_event,
)

_COLUMNS = (
    "notification_id", "source_kind", "source_id", "source_key", "source_scope",
    "release_id", "title", "body", "severity", "evidence_json", "published_event_sequence",
)


def publish_new(store, draft, *, scope, events, branes, relations, transactions, commands, dialect):
    if (type(draft) is not NotificationDraft or scope is None or type(commands) is not ObservedBraneCommands
            or commands._transactions is not transactions or commands._events is not events
            or commands._branes is not branes or commands._relations is not relations
            or store._connection is not transactions._connection
            or transactions._scope is not scope or not original_graph_command()
            or not commands._native_graph_available(ordinary_writer=True)):
        return NotImplemented
    transactions.require_active(scope)
    fields = dict(event_type=PUBLISHED, actor_id=draft.source_id, source=NOTIFICATION_SOURCE,
                  payload=notification_event_payload(PUBLISHED, draft, None))
    links = tuple((key, RelationDraft("core.notification.evidence", parts), 0)
                  for key, parts in notification_evidence_links(draft))
    writer = RelationProjectionWriter(store._connection, transactions, dialect)
    with repository_write(events, scope), relation_set_savepoint(writer):
        result = write_graph(writer, events, (fields,), allowed={(PUBLISHED, NOTIFICATION_SOURCE)},
                             nodes=((draft.notification_id, NOTIFICATION_BRANE_TYPE, 0),), links=links)
        if result is NotImplemented:
            return NotImplemented
        (event,), _, _ = result
        notice = notification_from_event(event, None)
        if notice.draft != draft:
            raise NotificationConflict("Notification publication differs from its canonical event.")
        _insert_notice(writer, notice)
    return notice


def _insert_notice(writer, notice):
    native = _Native(writer.dialect)
    connection = writer.connection
    values = {name: getattr(notice, name) for name in _COLUMNS[:-2]}
    values.update(evidence_json=json.dumps(notice.payload()["evidence"], sort_keys=True),
                  published_event_sequence=notice.published_sequence, recipient=NOTIFICATION_SCOPE)
    if native.dialect == "sqlite":
        connection.execute(
            "INSERT INTO notification_publications (" + ",".join((*_COLUMNS, "recipient")) + ") VALUES ("
            + ",".join(native.bind(name) for name in (*_COLUMNS, "recipient")) + ")", values,
        ).close()
        return
    if native.dialect == "mysql":
        from branespace.data_layer.mysql.database.statements import execute

        execute(connection, "CALL core_publish_notification(" + ",".join(
            native.bind(name) for name in (*_COLUMNS, "recipient")
        ) + ")", values)
        return

    def binding(name):
        # Empty CLOBs carry an actual empty value in the Oracle projection.
        if native.dialect == "oracle" and name in ("source_scope", "release_id", "body") and values[name] == "":
            del values[name]
            return "EMPTY_CLOB()"
        return native.bind(name)

    insert = (f"INSERT INTO {native.table('notifications')} (" + ",".join(_COLUMNS) + ") VALUES ("
              + ",".join(binding(name) for name in _COLUMNS) + ")")
    attention = (f"INSERT INTO {native.table('notification_attention')} "
                 "(notification_id,recipient_scope,revision,last_event_sequence,published_event_sequence) ")
    seq, key, recipient = (native.bind(name) for name in ("published_event_sequence", "notification_id", "recipient"))
    update = (f"UPDATE {native.table('notification_projection')} SET event_sequence={seq},"
              "notice_count=notice_count+1,inbox_count=inbox_count+1,unread_count=unread_count+1 "
              f"WHERE singleton=1 AND event_sequence<{seq}")
    if native.dialect == "postgresql":
        query = ("WITH published AS (" + insert + " RETURNING notification_id),attention AS (" + attention
                 + f"SELECT notification_id,{recipient},1,{seq},{seq} FROM published RETURNING notification_id) "
                 + update + " AND EXISTS (SELECT 1 FROM attention) RETURNING event_sequence")
        with connection.execute(query, values) as cursor:
            if cursor.fetchone() is None:
                raise NotificationConflict("Notification projection watermark changed.")
        return
    attention += f"VALUES ({key},{recipient},1,{seq},{seq})"
    if native.dialect == "oracle":
        from branespace.data_layer.oracle.database.statements import _read_parameters

        parameters = _read_parameters(connection, values, tuple(
            name for name in ("source_scope", "release_id", "body", "evidence_json") if name in values
        ))
        with connection.cursor() as cursor:
            cursor.execute("BEGIN " + insert + "; " + attention + "; " + update
                           + "; IF SQL%ROWCOUNT <> 1 THEN RAISE_APPLICATION_ERROR(-20001,"
                           "'notification projection changed'); END IF; END;", parameters)
        return
    statements = import_module("branespace.data_layer.sqlserver.database.statements")
    query = insert + "; " + attention + "; " + update + "; SELECT @@ROWCOUNT AS affected"
    rows = statements.rows(connection, query, values)
    if len(rows) != 1 or rows[0]["affected"] != 1:
        raise NotificationConflict("Notification projection watermark changed.")
