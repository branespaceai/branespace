"""Canonical computer-execution evidence row selection and decoding."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)

_EVENT_COLUMNS_SQL = "sequence, id, event_type, actor_id, source, payload_json, created_at"


_RUN_OPERATION_COLUMNS = (
    "schema_id",
    "schema_version",
    "operation_id",
    "invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "move_sequence",
    "delegation_id",
    "delegation_scope_digest",
    "allowance_ordinal",
    "physical_resource_lock_id",
    "binding_digest",
    "policy_digest",
    "limits_digest",
    "plan_commitment",
    "operation_request_commitment",
    "state",
    "intent_event_id",
    "terminal_event_id",
    "provider_outcome",
    "created_at",
    "updated_at",
)


_RUN_OPERATION_COLUMNS_SQL = ", ".join(_RUN_OPERATION_COLUMNS)


def _canonical_event_from_row(
    row: sqlite3.Row,
    *,
    expected_event_id: str | None,
    expected_type: str,
    expected_actor_id: str | None,
    expected_source: str,
) -> Event:
    try:
        event = event_from_row(row)
        canonical_payload = encode_canonical_json(dict(event.payload))
    except (EventValidationError, JsonCodecError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event is invalid."
        ) from exc
    if (
        (expected_event_id is not None and event.id != expected_event_id)
        or event.event_type != expected_type
        or event.source != expected_source
        or (expected_actor_id is not None and event.actor_id != expected_actor_id)
        or row["payload_json"] != canonical_payload
    ):
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event identity is invalid."
        )
    return event
