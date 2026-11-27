"""Bounded idle-custody proof for the exact current binding.

Rows and counters are rebuildable projections maintained by the canonical append
owner. The independent event frontier detects omitted appends; these checks do
not claim to detect coordinated corruption of arbitrary historical projections.
"""

from dataclasses import dataclass

from branespace.data_layer.common.authorization_journal.resource.current_facts import (
    CURRENT_COLUMNS,
    MAX_RESOURCE_EVENTS,
    resource_current_fact,
)
from branespace.data_layer.common.authorization_journal.resource.current_projection import (
    BINDING_COLUMNS,
    BINDINGS,
    CURRENT,
    GLOBAL,
    MARKER,
    _bound,
    _components,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
)

EVENT_COLUMNS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


@dataclass(frozen=True, slots=True)
class ResourceIdleFacts:
    binding_digest: str
    held_refresh: int
    held_replacement: int
    frontier: tuple

    def require_idle(self, *, replacement=False):
        if type(replacement) is not bool or (
            self.held_replacement if replacement else self.held_refresh
        ):
            raise OAuthResourceUseUnavailable


def current_idle_query_parts(binding_digest, *, bind, dialect):
    digest(binding_digest)
    parameter = bind("resource_binding")
    ctes = [
        "resource_binding AS (SELECT * FROM "
        + BINDINGS
        + " WHERE binding_digest="
        + parameter
        + ")",
        "resource_current AS (SELECT r.* FROM "
        + CURRENT
        + " r JOIN resource_binding b ON r.resource_kind=b.last_resource_kind AND r.resource_id=b.last_resource_id)",
        "resource_first AS ("
        + _bound(
            "SELECT id,sequence FROM events WHERE oauth_use_binding="
            + parameter
            + " ORDER BY sequence",
            1,
            dialect,
        )
        + ")",
        "resource_global_tail AS ("
        + _bound(
            "SELECT id,sequence FROM events WHERE oauth_use_present=1 ORDER BY sequence DESC",
            1,
            dialect,
        )
        + ")",
        "resource_events AS ("
        + _bound(
            "SELECT id,sequence FROM events WHERE oauth_use_kind=(SELECT last_resource_kind FROM resource_binding) "
            "AND oauth_use_identity=(SELECT last_resource_id FROM resource_binding) ORDER BY sequence",
            MAX_RESOURCE_EVENTS + 1,
            dialect,
        )
        + ")",
    ]
    for flag in ("refresh", "replacement"):
        ctes.append(
            "resource_held_"
            + flag
            + " AS ("
            + _bound(
                "SELECT resource_id FROM "
                + CURRENT
                + " WHERE binding_digest="
                + parameter
                + " AND held_"
                + flag
                + "=1",
                1,
                dialect,
            )
            + ")"
        )
    keys = [
        "SELECT 'resource_state' AS record_role,'1' AS record_key,NULL AS record_position FROM "
        + MARKER
        + " WHERE singleton=1",
        "SELECT 'resource_event',id,sequence FROM resource_events",
        "SELECT 'resource_first',id,sequence FROM resource_first",
    ]
    columns = [
        "rm.singleton AS resource_marker_singleton",
        "rm.format_version AS resource_marker_version",
        "rm.complete AS resource_marker_complete",
        "rg.singleton AS resource_global_singleton",
        "rg.last_event_id AS resource_global_id",
        "rg.last_sequence AS resource_global_sequence",
        "rt.id AS resource_tail_id",
        "rt.sequence AS resource_tail_sequence",
        "rhf.resource_id AS resource_held_refresh",
        "rhr.resource_id AS resource_held_replacement",
    ]
    columns.extend("rb." + name + " AS resource_binding_" + name for name in BINDING_COLUMNS)
    columns.extend("rc." + name + " AS resource_current_" + name for name in CURRENT_COLUMNS)
    joins = [
        "LEFT JOIN " + MARKER + " rm ON k.record_role='resource_state' AND rm.singleton=1",
        "LEFT JOIN " + GLOBAL + " rg ON k.record_role='resource_state' AND rg.singleton=1",
        "LEFT JOIN resource_global_tail rt ON k.record_role='resource_state'",
        "LEFT JOIN resource_binding rb ON k.record_role='resource_state'",
        "LEFT JOIN resource_current rc ON k.record_role='resource_state'",
        "LEFT JOIN resource_held_refresh rhf ON k.record_role='resource_state'",
        "LEFT JOIN resource_held_replacement rhr ON k.record_role='resource_state'",
    ]
    # State and event roles are disjoint. Keep their native join plans separate:
    # the state projection needs no event payload join, and event rows need no
    # custody joins. The shared composer preserves one bounded SQL acquisition.
    return (
        (ctes, keys[:1], columns, joins, {"resource_binding": binding_digest}),
        (
            (),
            keys[1:],
            ["re." + name + " AS resource_event_" + name for name in EVENT_COLUMNS],
            [
                "LEFT JOIN events re ON k.record_role IN ('resource_event','resource_first') AND re.id=k.record_key"
            ],
            {},
        ),
    )


def _decode(records, *, binding_digest, event):
    digest(binding_digest)
    states = tuple(row for row in records if row["record_role"] == "resource_state")
    if len(states) != 1 or any(
        row["record_role"] not in ("resource_state", "resource_event", "resource_first")
        for row in records
    ):
        raise OAuthResourceUseUnavailable
    row = states[0]
    if (
        (row["record_key"], row["record_position"]) != ("1", None)
        or tuple(row["resource_marker_" + key] for key in ("singleton", "version", "complete"))
        != (1, 1, 1)
        or row["resource_global_singleton"] != 1
        or row["resource_global_id"] != row["resource_tail_id"]
        or row["resource_global_sequence"] != (row["resource_tail_sequence"] or 0)
    ):
        raise OAuthResourceUseUnavailable
    groups = {"resource_event": [], "resource_first": []}
    for record in records:
        if record["record_role"] == "resource_state":
            continue
        fact = event({name: record["resource_event_" + name] for name in EVENT_COLUMNS})
        if (record["record_key"], record["record_position"]) != (fact.id, fact.sequence):
            raise OAuthResourceUseUnavailable
        groups[record["record_role"]].append(fact)
    if len(groups["resource_first"]) > 1:
        raise OAuthResourceUseUnavailable
    current = {name: row["resource_current_" + name] for name in CURRENT_COLUMNS}
    binding = {name: row["resource_binding_" + name] for name in BINDING_COLUMNS}
    if binding["binding_digest"] is None:
        if (
            any(value is not None for value in (*current.values(), *binding.values()))
            or any(groups.values())
            or any(row["resource_held_" + flag] is not None for flag in ("refresh", "replacement"))
        ):
            raise OAuthResourceUseUnavailable
        return ResourceIdleFacts(binding_digest, 0, 0, (None,))
    if binding["binding_digest"] != binding_digest or len(groups["resource_first"]) != 1:
        raise OAuthResourceUseUnavailable
    first = groups["resource_first"][0]
    first_fact = resource_current_fact((first,))
    events = tuple(sorted(groups["resource_event"], key=lambda item: item.sequence))
    fact = resource_current_fact(events)
    if (
        first_fact is None
        or first_fact.binding_digest != binding_digest
        or first.id != binding["first_event_id"]
        or fact is None
        or fact.row() != current
        or fact.binding_digest != binding_digest
        or (fact.resource_kind, fact.resource_id, fact.last_event_id, fact.last_sequence)
        != tuple(
            binding[name]
            for name in ("last_resource_kind", "last_resource_id", "last_event_id", "last_sequence")
        )
        or fact.last_sequence > row["resource_global_sequence"]
    ):
        raise OAuthResourceUseUnavailable
    counts = tuple(binding["held_" + flag + "_count"] for flag in ("refresh", "replacement"))
    if (
        any(type(value) is not int or not 0 <= value < 2**63 for value in counts)
        or counts[1] > counts[0]
        or any(
            (count == 0) != (row["resource_held_" + flag] is None)
            for count, flag in zip(counts, ("refresh", "replacement"), strict=True)
        )
        or counts[0] < fact.held_refresh
        or counts[1] < fact.held_replacement
    ):
        raise OAuthResourceUseUnavailable
    return ResourceIdleFacts(
        binding_digest,
        *counts,
        tuple(binding.values()),
    )


def decode_current_idle_records(records, *, binding_digest, event, dialect):
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise OAuthResourceUseUnavailable
    try:
        return _decode(records, binding_digest=binding_digest, event=event)
    except OAuthResourceUseUnavailable:
        raise
    except KeyError, TypeError, ValueError, AttributeError:
        raise OAuthResourceUseUnavailable from None


def current_idle_facts(connection, binding_digest, *, dialect):
    from branespace.data_layer.common.authorization_journal.phase.queries import acquire

    access, _ = _components(connection, dialect)
    records = acquire(
        current_idle_query_parts(binding_digest, bind=access.bind, dialect=dialect),
        read=access.read,
        dialect=dialect,
    )
    return decode_current_idle_records(
        records, binding_digest=binding_digest, event=access.event, dialect=dialect
    )
