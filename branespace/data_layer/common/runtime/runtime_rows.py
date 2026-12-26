"""Payload and projection decoding shared by the four server runtime stores."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
    RuntimeValidationError,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
)
from branespace.kernel.ports.extensions.runtime import RuntimeReadError


def _encode_payload(payload: Mapping[str, Any]) -> str:
    validate_payload(payload)
    try:
        return json.dumps(
            to_json_compatible(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise RuntimeValidationError("runtime payload must be JSON-serializable.") from exc


def _decode_payload(payload_json: str) -> Mapping[str, Any]:
    try:
        payload = to_json_compatible(
            json.loads(payload_json, object_pairs_hook=json_object_without_duplicate_keys)
        )
        validate_payload(payload)
        return payload
    except TypeError, ValueError, RecursionError:
        pass
    raise RuntimeValidationError("runtime payload must decode from valid JSON.")


def _require_inspection_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise RuntimeValidationError("limit must be between 1 and 100.")


def _materialize_runtime_rows(label, records, mapper):
    try:
        return tuple(mapper(record) for record in records)
    except TypeError, ValueError, RecursionError:
        pass
    raise RuntimeReadError(f"runtime {label} contain invalid data.")


def _run(record) -> Run:
    return Run(
        id=record["id"],
        job_id=record["job_id"],
        state=RunState(record["state"]),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )


def _job_record(record, decode_payload) -> Job:
    return Job(
        id=record["id"],
        job_type=record["job_type"],
        state=JobState(record["state"]),
        payload=decode_payload(record["payload_json"]),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )


def _move_record(record, decode_payload) -> Move:
    return Move(
        id=record["id"],
        run_id=record["run_id"],
        sequence=record["sequence"],
        move_type=record["move_type"],
        state=MoveState(record["state"]),
        payload=decode_payload(record["payload_json"]),
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )
