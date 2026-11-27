"""Bounded canonical witnesses for capability, catalog and tool custody."""

from dataclasses import dataclass

from .current_facts import (
    CURRENT_COLUMNS,
    MAX_RESOURCE_EVENTS,
    resource_coordinate,
    resource_current_fact,
)
from .current_projection import BINDING_COLUMNS, BINDINGS, CURRENT, GLOBAL, MARKER, _bound
from .resource_custody import OAuthResourceUseUnavailable

_EVENT = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def before_append_parts(invocation_id, binding_digest, *, bind, dialect):
    """Join the next append's raw projection state to its fixed writer acquisition."""
    binding = (
        bind("projection_binding")
        if binding_digest is not None
        else "(SELECT binding_digest FROM resource_input_roots)"
    )
    binding_joins = (
        (
            "LEFT JOIN resource_input_roots projection_binding_roots "
            "ON k.record_role='projection_state'",
        )
        if dialect == "oracle" and binding_digest is None
        else ()
    )
    binding_match = "projection_binding_roots.binding_digest" if binding_joins else binding
    tail = _bound(
        "SELECT id,sequence FROM events WHERE oauth_use_present=1 ORDER BY sequence DESC",
        1,
        dialect,
    )
    first = _bound(
        "SELECT id FROM events WHERE oauth_use_binding=" + binding + " ORDER BY sequence",
        1,
        dialect,
    )
    key = "SELECT 'projection_state' AS record_role,'1' AS record_key,NULL AS record_position"
    if dialect == "oracle":
        key += " FROM dual"
    return (
        ("projection_tail AS (" + tail + ")", "projection_first AS (" + first + ")"),
        (key,),
        (
            "pm.singleton AS projection_marker_singleton",
            "pm.format_version AS projection_marker_version",
            "pm.complete AS projection_marker_complete",
            "pg.singleton AS projection_global_singleton",
            "pg.last_event_id AS projection_global_event_id",
            "pg.last_sequence AS projection_global_sequence",
            "pt.id AS projection_tail_id",
            "pt.sequence AS projection_tail_sequence",
            "pf.id AS projection_first_id",
            *("pc." + key + " AS projection_current_" + key for key in CURRENT_COLUMNS),
            *("pb." + key + " AS projection_binding_" + key for key in BINDING_COLUMNS),
        ),
        (
            "LEFT JOIN " + MARKER + " pm ON k.record_role='projection_state' AND pm.singleton=1",
            "LEFT JOIN " + GLOBAL + " pg ON k.record_role='projection_state' AND pg.singleton=1",
            "LEFT JOIN projection_tail pt ON k.record_role='projection_state'",
            "LEFT JOIN projection_first pf ON k.record_role='projection_state'",
            "LEFT JOIN " + CURRENT + " pc ON k.record_role='projection_state' AND "
            "pc.resource_kind='capability' AND pc.resource_id=" + bind("projection_invocation"),
            *binding_joins,
            "LEFT JOIN " + BINDINGS + " pb ON k.record_role='projection_state' "
            "AND pb.binding_digest=" + binding_match,
        ),
        {"projection_invocation": invocation_id}
        | ({} if binding_digest is None else {"projection_binding": binding_digest}),
    )


@dataclass(frozen=True, slots=True)
class _BeforeAppend:
    head: object
    current: object
    binding: object
    first: tuple


def decode_before_append(records, *, invocation, invocation_id, binding_digest):
    if len(records) != 1:
        raise OAuthResourceUseUnavailable
    (row,) = records
    if (row["record_role"], row["record_key"], row["record_position"]) != (
        "projection_state",
        "1",
        None,
    ) or tuple(row["projection_marker_" + key] for key in ("singleton", "version", "complete")) != (
        1,
        1,
        1,
    ):
        raise OAuthResourceUseUnavailable
    head = dict(
        singleton=row["projection_global_singleton"],
        last_event_id=row["projection_global_event_id"],
        last_sequence=row["projection_global_sequence"],
    )
    tail_id, tail_sequence = row["projection_tail_id"], row["projection_tail_sequence"]
    if (
        (tail_id is None) != (tail_sequence is None)
        or tail_id is not None
        and (type(tail_id) is not str or type(tail_sequence) is not int or tail_sequence < 1)
        or head
        != dict(
            singleton=1,
            last_event_id=tail_id,
            last_sequence=0 if tail_sequence is None else tail_sequence,
        )
    ):
        raise OAuthResourceUseUnavailable
    current = (
        None
        if row["projection_current_resource_kind"] is None
        else {key: row["projection_current_" + key] for key in CURRENT_COLUMNS}
    )
    before = None if invocation is None else resource_current_fact(invocation.events)
    if (
        current != (None if before is None else before.row())
        or before is not None
        and (
            before.resource_kind != "capability"
            or before.resource_id != invocation_id
            or before.binding_digest != binding_digest
        )
    ):
        raise OAuthResourceUseUnavailable
    binding = (
        None
        if row["projection_binding_binding_digest"] is None
        else {key: row["projection_binding_" + key] for key in BINDING_COLUMNS}
    )
    first = () if row["projection_first_id"] is None else ({"id": row["projection_first_id"]},)
    if binding is None:
        if before is not None or first:
            raise OAuthResourceUseUnavailable
    else:
        counts = tuple(binding[key] for key in ("held_refresh_count", "held_replacement_count"))
        if (
            binding["binding_digest"] != binding_digest
            or len(first) != 1
            or (first[0]["id"] != binding["first_event_id"])
            or any(type(value) is not int or value < 0 for value in counts)
            or counts[1] > counts[0]
        ):
            raise OAuthResourceUseUnavailable
    return _BeforeAppend(head, current, binding, first)


def resource_projection_inputs(access, event):
    kind, identity = resource_coordinate(event)
    if kind not in ("capability", "catalog", "tool"):
        raise OAuthResourceUseUnavailable
    bind, dialect = access.bind, access.dialect
    lineage = _bound(
        "SELECT id,sequence,oauth_use_binding FROM events WHERE oauth_use_kind="
        + bind("append_kind")
        + " AND oauth_use_identity="
        + bind("append_identity")
        + " ORDER BY sequence",
        MAX_RESOURCE_EVENTS + 1,
        dialect,
    )
    tails = _bound(
        "SELECT id,sequence FROM events WHERE oauth_use_present=1 ORDER BY sequence DESC",
        2,
        dialect,
    )
    first = _bound(
        "SELECT id FROM events WHERE oauth_use_binding=(SELECT binding_digest "
        "FROM append_binding) ORDER BY sequence",
        1,
        dialect,
    )
    constant = "SELECT 'state' AS record_role,'1' AS record_key,0 AS record_position"
    if dialect == "oracle":
        constant += " FROM dual"
    columns = (
        "k.record_role",
        "k.record_key",
        "k.record_position",
        "m.singleton AS marker_singleton",
        "m.format_version AS marker_version",
        "m.complete AS marker_complete",
        "g.singleton AS global_singleton",
        "g.last_event_id AS global_event_id",
        "g.last_sequence AS global_sequence",
        "f.id AS first_event_id",
        *("e." + key + " AS event_" + key for key in _EVENT),
        *("c." + key + " AS current_" + key for key in CURRENT_COLUMNS),
        *("b." + key + " AS binding_" + key for key in BINDING_COLUMNS),
    )
    binding_join, binding_match = "", "(SELECT binding_digest FROM append_binding)"
    if dialect == "oracle":
        binding_join = " LEFT JOIN append_binding binding_roots ON k.record_role='state'"
        binding_match = "binding_roots.binding_digest"
    sql = (
        "WITH append_lineage AS (" + lineage + "),append_binding AS ("
        "SELECT oauth_use_binding AS binding_digest FROM append_lineage WHERE sequence="
        "(SELECT MIN(sequence) FROM append_lineage)),append_tails AS ("
        + tails
        + "),append_first AS ("
        + first
        + "),append_keys AS ("
        + constant
        + " UNION ALL SELECT 'event',id,sequence FROM append_lineage"
        " UNION ALL SELECT 'tail',id,sequence FROM append_tails) SELECT "
        + ",".join(columns)
        + " FROM append_keys k"
        " LEFT JOIN " + MARKER + " m ON k.record_role='state' AND m.singleton=1"
        " LEFT JOIN " + GLOBAL + " g ON k.record_role='state' AND g.singleton=1"
        " LEFT JOIN "
        + CURRENT
        + " c ON k.record_role='state' AND c.resource_kind="
        + bind("append_kind")
        + " AND c.resource_id="
        + bind("append_identity")
        + binding_join
        + " LEFT JOIN "
        + BINDINGS
        + " b ON k.record_role='state' AND b.binding_digest="
        + binding_match
        + " LEFT JOIN append_first f ON k.record_role='state'"
        " LEFT JOIN events e ON k.record_role='event' AND e.id=k.record_key"
    )
    rows = access.read(
        sql, dict(append_kind=kind, append_identity=identity), MAX_RESOURCE_EVENTS + 5
    )
    states = tuple(row for row in rows if row["record_role"] == "state")
    if len(states) != 1 or any(
        row["record_role"] not in ("state", "event", "tail") for row in rows
    ):
        raise OAuthResourceUseUnavailable
    state = states[0]
    marker = {
        "singleton": state["marker_singleton"],
        "format_version": state["marker_version"],
        "complete": state["marker_complete"],
    }
    if marker != {"singleton": 1, "format_version": 1, "complete": 1}:
        raise OAuthResourceUseUnavailable
    head = dict(
        singleton=state["global_singleton"],
        last_event_id=state["global_event_id"],
        last_sequence=state["global_sequence"],
    )
    tails = tuple(
        sorted(
            (
                dict(id=row["record_key"], sequence=row["record_position"])
                for row in rows
                if row["record_role"] == "tail"
            ),
            key=lambda row: row["sequence"],
            reverse=True,
        )
    )
    events = tuple(
        sorted(
            (
                access.event({key: row["event_" + key] for key in _EVENT})
                for row in rows
                if row["record_role"] == "event"
            ),
            key=lambda value: value.sequence,
        )
    )
    current = (
        None
        if state["current_resource_kind"] is None
        else {key: state["current_" + key] for key in CURRENT_COLUMNS}
    )
    binding = (
        None
        if state["binding_binding_digest"] is None
        else {key: state["binding_" + key] for key in BINDING_COLUMNS}
    )
    first = () if state["first_event_id"] is None else ({"id": state["first_event_id"]},)
    return head, tails, events, (current, binding, first)
