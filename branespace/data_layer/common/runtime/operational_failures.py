"""Projection checks shared by the operational failure stores."""

from __future__ import annotations

from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalStatusUnavailable,
    identity,
)


def read_ready_projection(store, read):
    """Revalidate raw facts on every use. Only the owned read phase can reuse them."""
    row = read_observed_record(
        store,
        participant="operational_failures",
        key=("projection_readiness",),
        read=read,
    )
    if (
        row is None
        or row["event_sequence"] != row["canonical_sequence"]
        or (row["event_sequence"] > 0 and not row["latest_present"])
        or bool(row["active_count"]) != bool(row["active_present"])
    ):
        raise OperationalStatusUnavailable("operational status projection is incomplete")
    return row


def require_complete_counts(row) -> None:
    if any(
        row[left] != row[right]
        for left, right in (
            ("episode_count", "actual_episodes"),
            ("active_count", "actual_active"),
            ("observation_count", "actual_observations"),
            ("request_count", "actual_requests"),
        )
    ):
        raise OperationalStatusUnavailable("operational status projection is incomplete")


def require_active_page(limit: int, after: str) -> None:
    if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not str:
        raise ValueError("operational failure page is invalid")
    if after:
        identity(after)


def require_history_page(failure_id: str, limit: int, after: int) -> None:
    identity(failure_id)
    if type(limit) is not int or not 1 <= limit <= 256 or type(after) is not int or after < 0:
        raise ValueError("operational failure history page is invalid")


def require_scope_page(operation: str, scope_id: str, plugin_id: str, limit: int) -> None:
    for value in (operation, scope_id, plugin_id):
        identity(value)
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("operational failure page is invalid")
