"""Operational failure projections shared by native stores."""

from __future__ import annotations

import json

from branespace.data_layer.common.transactions.phase import read_observed_record
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalFailure,
    OperationalStatusUnavailable,
    RecoveryRequest,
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


# The four server stores use strict JSON. SQLite keeps its own payload codecs.
def request_from_row(row) -> RecoveryRequest | None:
    try:
        return None if row is None else RecoveryRequest.from_payload(_json(row["payload_json"]))
    except (TypeError, ValueError, KeyError) as exc:
        raise OperationalStatusUnavailable("operational recovery projection is invalid") from exc


def decode_failure(payload: str) -> OperationalFailure:
    try:
        return OperationalFailure.from_payload(_json(payload))
    except (TypeError, ValueError, KeyError) as exc:
        raise OperationalStatusUnavailable("operational failure projection is invalid") from exc


def encode_payload(payload: dict) -> str:
    return json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def _json(value):
    return json.loads(value, object_pairs_hook=json_object_without_duplicate_keys)


def event_from_row(row) -> Event:
    return Event(
        sequence=row["sequence"],
        id=row["id"],
        event_type=row["event_type"],
        actor_id=row["actor_id"],
        source=row["source"],
        payload=_json(row["payload_json"]),
        created_at=row["created_at"],
    )
