"""One data-modifying statement for a bounded set of relation projections."""

from branespace.data_layer.common.agent_custody.graph_sets.write import _graph_rows, _value_rows
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def project(owner, parts, new_events, *, return_created):
    (_headers, header_columns, headers), (_members, member_columns, members) = parts
    ctes = []
    parameters = {}
    event_join = ""
    if new_events:
        columns = ("ordinal", "id", "event_type", "actor_id", "source", "payload_json")
        source, parameters = _value_rows(
            owner,
            "e",
            columns,
            tuple((index, *row) for index, row in enumerate(new_events)),
        )
        ctes.append("source_events (" + ",".join(columns) + ") AS (" + source + ")")
        ctes.append(
            "written_events AS (INSERT INTO events (id,event_type,actor_id,source,payload_json) "
            "SELECT id,event_type,actor_id,source,payload_json FROM source_events "
            "ORDER BY ordinal RETURNING id)"
        )
        event_join = " JOIN written_events e ON e.id=h.source_event_id"
    for name, columns, values in (("h", header_columns, headers), ("p", member_columns, members)):
        source, binds = _value_rows(owner, name, columns, values)
        ctes.append(name + "(" + ",".join(columns) + ") AS (" + source + ")")
        parameters.update(binds)
    ctes.append(
        "written_headers AS (INSERT INTO relations (" + ",".join(header_columns) + ") "
        "SELECT h.* FROM h" + event_join + " RETURNING id,created_at)"
    )
    ctes.append(
        "written_members AS (INSERT INTO relation_participants (" + ",".join(member_columns) + ") "
        "SELECT p.* FROM p JOIN written_headers r ON r.id=p.relation_id RETURNING relation_id)"
    )
    rows = _graph_rows(
        owner,
        "WITH " + ",".join(ctes) + " SELECT "
        "(SELECT COUNT(*) FROM written_headers) AS headers,"
        "(SELECT COUNT(*) FROM written_members) AS members,"
        "(SELECT MIN(created_at) FROM written_headers) AS created_at",
        parameters,
    )
    if len(rows) != 1 or (rows[0]["headers"], rows[0]["members"]) != (len(headers), len(members)):
        raise TransactionScopeError("Canonical graph projection has an incomplete row set.")
    return rows[0]["created_at"] if return_created else None
