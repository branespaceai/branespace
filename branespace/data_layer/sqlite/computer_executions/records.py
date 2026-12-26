from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from branespace.data_layer.common.agent_custody.computer.columns import (
    _AUTHORITY_COLUMNS,
    _CHALLENGE_COLUMNS,
    _OPERATION_COLUMNS,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    parse_computer_execution_operation_record,
    revalidate_computer_execution_operation_record,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    parse_computer_supervised_authority,
    parse_computer_supervised_challenge,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionSupervisionValidationError,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


_CHALLENGE_COLUMNS_SQL = ",\n                ".join(_CHALLENGE_COLUMNS)
_AUTHORITY_COLUMNS_SQL = ",\n                ".join(_AUTHORITY_COLUMNS)
_OPERATION_COLUMNS_SQL = ",\n                ".join(_OPERATION_COLUMNS)


def _challenge_from_required_row(
    row: sqlite3.Row | None,
) -> ComputerSupervisedChallenge:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "supervised challenge write returned no durable record."
        )
    return _challenge_from_row(row)


def _challenge_from_row(row: sqlite3.Row) -> ComputerSupervisedChallenge:
    try:
        return parse_computer_supervised_challenge(
            {column: row[column] for column in _CHALLENGE_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError("durable supervised challenge is invalid.") from exc


def _authority_from_required_row(
    row: sqlite3.Row | None,
) -> ComputerSupervisedAuthority:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "supervised authority write returned no durable record."
        )
    return _authority_from_row(row)


def _authority_from_row(row: sqlite3.Row) -> ComputerSupervisedAuthority:
    try:
        return parse_computer_supervised_authority(
            {column: row[column] for column in _AUTHORITY_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError("durable supervised authority is invalid.") from exc


def _operation_from_required_row(
    row: sqlite3.Row | None,
) -> ComputerExecutionOperationRecord:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "computer execution operation write returned no durable record."
        )
    return _operation_from_row(row)


def _operation_from_row(row: sqlite3.Row) -> ComputerExecutionOperationRecord:
    try:
        return parse_computer_execution_operation_record(
            {column: row[column] for column in _OPERATION_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError(
            "durable computer execution operation is invalid."
        ) from exc


def _payload_values(
    payload: dict[str, object],
    columns: tuple[str, ...],
) -> tuple[object, ...]:
    return tuple(payload[column] for column in columns)


def _placeholders(columns: tuple[str, ...]) -> str:
    return ", ".join("?" for _ in columns)


def _revalidate_challenge(value: object) -> ComputerSupervisedChallenge:
    try:
        return revalidate_computer_supervised_challenge(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised challenge is not an exact durable value."
        ) from exc


def _revalidate_authority(value: object) -> ComputerSupervisedAuthority:
    try:
        return revalidate_computer_supervised_authority(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised authority is not an exact durable value."
        ) from exc


def _revalidate_operation(value: object) -> ComputerExecutionOperationRecord:
    try:
        return revalidate_computer_execution_operation_record(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution operation is not an exact durable value."
        ) from exc


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.")
    return value


def _require_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical SHA-256 digest.")
    return value


def _require_timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UTC timestamp.")
    try:
        parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ComputerExecutionPersistenceError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from exc
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UTC timestamp.")
    return parsed


def _timestamp_value(value: str) -> datetime:
    return _require_timestamp("timestamp", value)
