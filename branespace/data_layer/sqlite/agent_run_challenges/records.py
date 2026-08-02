"""Strict SQLite row adapters for initial sequential Run challenges."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallenge,
    revalidate_sequential_run_supervised_challenge,
)
from branespace.kernel.ports.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
)

CHALLENGE_COLUMNS = (
    "schema_id",
    "schema_version",
    "challenge_id",
    "invocation_id",
    "execution_profile",
    "state",
    "actor_id",
    "command_name",
    "command_origin",
    "authority_scope",
    "presenter_id",
    "approval_method",
    "warning_id",
    "presenter_nonce",
    "presenter_session_id",
    "host_generation_id",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "agent_runtime_artifact_revision",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "model_provider_class",
    "model_data_egress_class",
    "memory_mode",
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
    "resource_reference",
    "resource_descriptor_digest",
    "principal_class",
    "agent_binding_digest",
    "computer_binding_digest",
    "physical_resource_lock_id",
    "policy_digest",
    "limits_digest",
    "predicate_count",
    "computer_output_flow_id",
    "concurrency",
    "plan_commitment",
    "fingerprint",
    "request_schema_id",
    "computer_allowance",
    "delegation_lifetime_seconds",
    "issued_at",
    "expires_at",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "job_id",
    "run_id",
    "delegation_id",
    "invalidation_code",
)
CHALLENGE_COLUMNS_SQL = ",\n                ".join(CHALLENGE_COLUMNS)

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def challenge_from_required_row(
    row: sqlite3.Row | None,
) -> SequentialRunSupervisedChallenge:
    if row is None:
        raise SequentialRunChallengePersistenceError("initial Run challenge write returned no row.")
    return challenge_from_row(row)


def challenge_from_row(row: sqlite3.Row) -> SequentialRunSupervisedChallenge:
    try:
        return SequentialRunSupervisedChallenge(
            {column: row[column] for column in CHALLENGE_COLUMNS}
        )
    except (SequentialRunChallengeValidationError, IndexError, KeyError) as exc:
        raise SequentialRunChallengePersistenceError(
            "durable initial Run challenge is invalid."
        ) from exc


def revalidate_challenge(value: object) -> SequentialRunSupervisedChallenge:
    try:
        return revalidate_sequential_run_supervised_challenge(value)
    except SequentialRunChallengeValidationError as exc:
        raise SequentialRunChallengePersistenceError(
            "initial Run challenge is not an exact durable value."
        ) from exc


def payload_values(
    payload: Mapping[str, object],
    columns: tuple[str, ...] = CHALLENGE_COLUMNS,
) -> tuple[object, ...]:
    return tuple(payload[column] for column in columns)


def placeholders(columns: tuple[str, ...] = CHALLENGE_COLUMNS) -> str:
    return ", ".join("?" for _ in columns)


def require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise SequentialRunChallengePersistenceError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as exc:
        raise SequentialRunChallengePersistenceError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise SequentialRunChallengePersistenceError(f"{field_name} must be a canonical UUID.")
    return value


def require_timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise SequentialRunChallengePersistenceError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    try:
        parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise SequentialRunChallengePersistenceError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from exc
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise SequentialRunChallengePersistenceError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    return parsed
