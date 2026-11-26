"""Bounded independent event windows under the caller's existing native owner."""

from importlib import import_module

from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.substrate.events import EventReadWindow

from .read import _rows

_CORRELATIONS = (
    "move_id",
    "invocation_id",
    "job_id",
    "run_id",
    "operation_id",
    "parent_operation_id",
    "capability_name",
    "agent_run_invocation_id",
    "child_model_invocation_id",
    "relation_type",
    "turn_id",
    "source_id",
    "plugin_id",
)


def read_agent_relation_events(connection, targets, *, dialect, decode):
    """Canonical single-Move relation facts, including missing projections.

    The candidate table comes from event participants, never relation rows.
    Canonical validators still prove types, positions and complete provenance.
    Noncanonical target IDs keep the old diagnostic acquisition.
    """
    from uuid import UUID

    family = "core.move.attempted_model_inference"
    identities = tuple(sorted({identity for _, identity in targets}))
    try:
        if any(str(UUID(identity)) != identity for identity in identities):
            raise ValueError
    except ValueError, TypeError, AttributeError:
        identities = None
    bind = (
        (lambda name: ":" + name) if dialect in ("sqlite", "oracle") else lambda name: f"%({name})s"
    )
    found = {}
    batches = (
        (None,)
        if identities is None
        else tuple(identities[offset : offset + 100] for offset in range(0, len(identities), 100))
    )
    for batch in batches:
        after = 0
        while True:
            values = {"agent_relation_family": family, "agent_relation_after": after}
            predicate = "e.event_type='kernel.relation.created' AND e.sequence>" + bind(
                "agent_relation_after"
            )
            if batch is None:
                family_match = _correlation(
                    "relation_type", bind("agent_relation_family"), dialect, family
                )
                predicate += " AND " + family_match.replace("payload_json", "e.payload_json")
            else:
                values.pop("agent_relation_family")
            if batch is not None:
                keys = {f"agent_target_{i}": identity for i, identity in enumerate((*batch, "?"))}
                values.update(keys)
                predicate += (
                    " AND e.sequence IN (SELECT event_sequence FROM agent_relation_targets "
                    "WHERE target_id IN ("
                )
                predicate += ",".join(bind(name) for name in keys) + "))"
            sql = (
                "SELECT "
                + ("TOP (256) " if dialect == "sqlserver" else "")
                + "e.* FROM events e WHERE "
            )
            sql += predicate + " ORDER BY e.sequence"
            if dialect == "oracle":
                sql += " FETCH FIRST 256 ROWS ONLY"
            elif dialect != "sqlserver":
                sql += " LIMIT 256"
            records = _rows(connection, sql, values, dialect)
            for record in records:
                event = decode(record)
                if event.sequence <= after:
                    raise EventValidationError("Agent relation event cursor did not advance.")
                after = event.sequence
                found[event.id] = event
            if len(records) < 256:
                break
    return tuple(sorted(found.values(), key=lambda event: event.sequence))


def _correlation(field, parameter, dialect, content=None):
    if dialect == "sqlite":
        return (
            f"json_type(payload_json, '$.{field}')='text' AND "
            f"json_extract(payload_json, '$.{field}')={parameter}"
        )
    if dialect == "postgresql":
        return (
            f"jsonb_typeof(payload_json::jsonb->'{field}')='string' AND "
            f"(payload_json::jsonb->>'{field}') COLLATE \"C\"={parameter}"
        )
    # Preserve each native adapter's exact JSON-string equality, including
    # SQL Server's padding and Oracle's typed JSON_EXISTS comparison.
    native = import_module(f"branespace.data_layer.{dialect}.substrate.events")
    placeholder = ":" + field if dialect == "oracle" else f"%({field})s"
    predicate = (
        native._correlation(field, content) if dialect == "oracle" else native._correlation(field)
    )
    return predicate.replace(placeholder, parameter)


def event_window_parts(windows, dialect):
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: "%(" + name + ")s")
    )
    parameters, ctes, selections = {}, [], []
    for index, window in enumerate(windows):

        def value(name, content, index=index):
            key = f"event_window_{index}_{name}"
            parameters[key] = content
            return bind(key)

        predicates = [
            "event_type IN ("
            + ",".join(
                value(f"kind_{position}", kind) for position, kind in enumerate(window.event_types)
            )
            + ")"
            if window.event_types
            else "1=0"
        ]
        for field in _CORRELATIONS:
            if (content := getattr(window, field)) is not None:
                predicates.append(_correlation(field, value(field, content), dialect, content))
        if window.after_sequence is not None:
            predicates.append("sequence>" + value("after_sequence", window.after_sequence))
        selected = "SELECT sequence FROM events WHERE " + " AND ".join(predicates)
        selected += " ORDER BY sequence"
        if dialect == "sqlserver":
            selected = selected.replace("SELECT ", f"SELECT TOP ({window.limit}) ", 1)
        elif dialect == "oracle":
            selected += f" FETCH FIRST {window.limit} ROWS ONLY"
        else:
            selected += f" LIMIT {window.limit}"
        ctes.append(f"event_window_{index} AS ({selected})")
        selections.append(f"SELECT {index} AS window_index,sequence FROM event_window_{index}")
    ctes.append("event_windows AS (" + " UNION ALL ".join(selections) + ")")
    return ctes, parameters


def _query(windows, dialect):
    ctes, parameters = event_window_parts(windows, dialect)
    # Union only bounded sequence keys; do not union/cast Oracle CLOB payloads.
    return (
        "WITH "
        + ",".join(ctes)
        + " SELECT w.window_index,e.sequence,e.id,e.event_type,e.actor_id,e.source,"
        "e.payload_json,e.created_at FROM event_windows w JOIN events e ON e.sequence=w.sequence "
        "ORDER BY w.window_index,e.sequence",
        parameters,
    )


def read_event_windows(connection, windows, *, dialect, decode):
    """One native query per 16 windows, at most 4096 rows.

    No cache or new acquisition: repeated calls see preceding writes. Empty
    groups and overlapping selections keep their input positions and evidence.
    """
    if dialect not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
        raise ValueError("Event window adapter is unavailable.")
    if type(windows) is not tuple or any(type(window) is not EventReadWindow for window in windows):
        raise ValueError("Event windows require exact typed selections.")
    for window in windows:
        window.__post_init__()
    results = []
    for offset in range(0, len(windows), 16):
        batch = windows[offset : offset + 16]
        groups = [[] for _ in batch]
        sql, parameters = _query(batch, dialect)
        for row in _rows(connection, sql, parameters, dialect):
            index = row["window_index"]
            if not 0 <= index < len(batch):
                raise EventValidationError("Event window result is invalid.")
            group, window = groups[index], batch[index]
            event = decode(row)
            if len(group) >= window.limit or event.sequence <= (
                group[-1].sequence if group else window.after_sequence or 0
            ):
                raise EventValidationError("Event window bound or ordering is invalid.")
            group.append(event)
        results.extend(tuple(group) for group in groups)
    return tuple(results)
