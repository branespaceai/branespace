"""Read a selected page of relations and its participants in one statement."""

from contextlib import closing
from importlib import import_module

_HEAD = ("id", "relation_type", "source_event_id", "created_at", "weight", "schema_version")
_PARTICIPANT = ("position", "role", "target_type", "target_id")


def read_relation_page(connection, heads, parameters, *, dialect, decode, collation=""):
    """The inner page limits relations before the outer join expands participants.

    Keep empty and damaged heads for the caller's ordinary strict or diagnostic
    decoder. Native ordering applies to both the page and its returned heads.
    """
    table = "[__core__].[relation_participants]" if dialect == "sqlserver" else "relation_participants"
    query = (
        "SELECT " + ",".join("h." + name for name in _HEAD) + ","
        + ",".join("p." + name for name in _PARTICIPANT)
        + f" FROM ({heads}) h LEFT JOIN {table} p ON p.relation_id=h.id"
        + f" ORDER BY h.created_at{collation},h.id{collation},p.position"
    )
    if dialect in {"sqlite", "postgresql"}:
        with closing(connection.execute(query, parameters)) as cursor:
            return _decode_page(cursor, decode)
    native = import_module(f"branespace.data_layer.{dialect}.database.statements")
    return _decode_page(native.rows(connection, query, parameters), decode)


def _decode_page(rows, decode):
    page = []
    head = None
    participants = []
    for row in rows:
        if head is None or head["id"] != row["id"]:
            if head is not None:
                page.append(decode(head, participants))
            head = {name: row[name] for name in _HEAD}
            participants = []
        if row["position"] is not None:
            participants.append({name: row[name] for name in _PARTICIPANT})
    if head is not None:
        page.append(decode(head, participants))
    return tuple(page)
