"""Bounded descending read over the indexed parent_operation_id event tail."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.substrate.events import Event, require_non_empty

_MAX_CORRELATED_TAIL_LIMIT = 32


def read_latest_correlated_events(
    connection: Any,
    *,
    parent_operation_id: str,
    event_type: str,
    limit: int,
    dialect: str,
    decode: Callable[[Any], Event],
) -> tuple[Event, ...]:
    """Read at most ``limit`` newest events for one exact parent_operation_id."""
    require_non_empty("parent_operation_id", parent_operation_id)
    require_non_empty("event_type", event_type)
    if type(limit) is not int or not 1 <= limit <= _MAX_CORRELATED_TAIL_LIMIT:
        raise ValueError("Correlated tail limit is invalid.")
    native = _Native(dialect)
    bind = native.bind
    predicate = native.match("parent_operation_id", value=bind("tail_parent"))
    query = (
        f"SELECT e.* FROM {native.table('events')} e "
        f"WHERE e.event_type={bind('tail_type')} AND ({predicate}) "
        "ORDER BY e.sequence DESC"
    )
    query += (
        f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
        if dialect == "sqlserver"
        else f" FETCH FIRST {limit} ROWS ONLY"
        if dialect == "oracle"
        else f" LIMIT {limit}"
    )
    rows = _read(
        connection,
        query,
        {"tail_parent": parent_operation_id, "tail_type": event_type},
        dialect=dialect,
        bound=limit,
    )
    return tuple(decode(row) for row in rows)
