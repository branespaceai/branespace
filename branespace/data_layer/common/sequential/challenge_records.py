"""Canonical mapping-row adapters for initial sequential Run challenges."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_DISPLAY_BYTES,
    AgentRunSequentialResponseConstructionDisplay,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunResponseConstructionSupervisedChallenge,
    revalidate_sequential_run_response_construction_supervised_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    REMOTE_RUN_CHALLENGE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallenge,
    revalidate_sequential_run_supervised_challenge,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES,
    SequentialRunChallengePersistenceError,
    SequentialRunDurableSupervisedChallenge,
)

CHALLENGE_PAYLOAD_COLUMNS = (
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
CHALLENGE_COLUMNS = (
    *CHALLENGE_PAYLOAD_COLUMNS,
    "response_construction_json",
    "response_construction_display_digest",
    "remote_channel_json",
)
CHALLENGE_COLUMNS_INLINE = ", ".join(CHALLENGE_COLUMNS)
CHALLENGE_COLUMNS_SQL = ",\n                ".join(CHALLENGE_COLUMNS)
_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def require_identity_coordinates(authority_scope, physical_resource_lock_id) -> None:
    if any(
        type(value) is not str or not value
        for value in (authority_scope, physical_resource_lock_id)
    ):
        raise SequentialRunChallengePersistenceError("Shared challenge identity input is invalid.")


def active_challenge_identity(rows) -> tuple[str, str] | None:
    if len(rows) > 1:
        raise SequentialRunChallengePersistenceError(
            "Shared active challenge identity is ambiguous."
        )
    if not rows:
        return None
    profile, challenge_id = rows[0]["profile"], rows[0]["challenge_id"]
    if profile not in {"direct", "sequential"}:
        raise SequentialRunChallengePersistenceError("Shared active challenge profile is invalid.")
    return profile, require_uuid("challenge_id", challenge_id)


def active_challenge_count(row) -> int:
    if row is None or type(row["active_count"]) is not int:
        raise SequentialRunChallengePersistenceError(
            "active supervised challenge cardinality is unavailable."
        )
    count = row["active_count"]
    if not 0 <= count <= SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
        raise SequentialRunChallengePersistenceError(
            "active supervised challenge cardinality exceeds its limit."
        )
    return count


def challenge_from_required_row(
    row: Mapping[str, object] | None,
) -> SequentialRunDurableSupervisedChallenge:
    if row is None:
        raise SequentialRunChallengePersistenceError("initial Run challenge write returned no row.")
    challenge = _challenge_from_row_or_none(row)
    del row
    if challenge is None:
        raise SequentialRunChallengePersistenceError(
            "durable initial Run challenge is invalid."
        ) from None
    return challenge


def challenge_from_row(row: Mapping[str, object]) -> SequentialRunDurableSupervisedChallenge:
    challenge = _challenge_from_row_or_none(row)
    del row
    if challenge is None:
        raise SequentialRunChallengePersistenceError(
            "durable initial Run challenge is invalid."
        ) from None
    return challenge


def _challenge_from_row_or_none(
    row: Mapping[str, object],
) -> SequentialRunDurableSupervisedChallenge | None:
    try:
        payload = {column: row[column] for column in CHALLENGE_PAYLOAD_COLUMNS}
        response_construction_json = row["response_construction_json"]
        response_construction_display_digest = row["response_construction_display_digest"]
        remote = payload["schema_id"] == REMOTE_RUN_CHALLENGE_SCHEMA_ID
        if remote:
            context = json.loads(row["remote_channel_json"])
            if canonical_json_bytes(context).decode("utf-8") != row["remote_channel_json"]:
                raise ValueError
            payload["remote_channel"] = context
        elif row["remote_channel_json"] is not None:
            raise ValueError
        if payload["schema_id"] == SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID or remote:
            if (
                response_construction_json is not None
                or response_construction_display_digest is not None
            ):
                raise SequentialRunChallengePersistenceError(
                    "durable v1 initial Run challenge contains construction state."
                )
            return SequentialRunSupervisedChallenge(payload)
        if (
            payload["schema_id"]
            != SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID
            or type(response_construction_json) is not str
            or type(response_construction_display_digest) is not str
        ):
            raise SequentialRunChallengePersistenceError(
                "durable initial Run challenge family is invalid."
            )
        if (
            len(response_construction_json.encode("utf-8"))
            > AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_DISPLAY_BYTES
        ):
            raise SequentialRunChallengePersistenceError(
                "durable response construction display exceeds its byte limit."
            )
        response_construction = json.loads(
            response_construction_json, parse_constant=_reject_noncanonical_json_constant
        )
        if (
            type(response_construction) is not dict
            or canonical_json_bytes(response_construction).decode("utf-8")
            != response_construction_json
        ):
            raise SequentialRunChallengePersistenceError(
                "durable response construction display is not canonical."
            )
        payload["response_construction"] = response_construction
        payload["response_construction_display_digest"] = response_construction_display_digest
        return SequentialRunResponseConstructionSupervisedChallenge(payload)
    except Exception:
        return None


def revalidate_challenge(value: object) -> SequentialRunDurableSupervisedChallenge:
    try:
        if type(value) is SequentialRunSupervisedChallenge:
            return revalidate_sequential_run_supervised_challenge(value)
        if type(value) is SequentialRunResponseConstructionSupervisedChallenge:
            return revalidate_sequential_run_response_construction_supervised_challenge(value)
        raise SequentialRunChallengeValidationError(
            "initial Run challenge must be an exact durable value."
        )
    except SequentialRunChallengeValidationError as exc:
        raise SequentialRunChallengePersistenceError(
            "initial Run challenge is not an exact durable value."
        ) from exc


def payload_values(
    payload: Mapping[str, object], columns: tuple[str, ...] = CHALLENGE_COLUMNS
) -> tuple[object, ...]:
    if columns != CHALLENGE_COLUMNS:
        return tuple(payload[column] for column in columns)
    values = {column: payload[column] for column in CHALLENGE_PAYLOAD_COLUMNS}
    schema_id = values["schema_id"]
    values["remote_channel_json"] = (
        canonical_json_bytes(payload["remote_channel"]).decode("utf-8")
        if schema_id == REMOTE_RUN_CHALLENGE_SCHEMA_ID
        else None
    )
    if schema_id in (SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID, REMOTE_RUN_CHALLENGE_SCHEMA_ID):
        values["response_construction_json"] = None
        values["response_construction_display_digest"] = None
    elif schema_id == SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID:
        display = AgentRunSequentialResponseConstructionDisplay(payload["response_construction"])
        values["response_construction_json"] = canonical_json_bytes(display.payload).decode("utf-8")
        values["response_construction_display_digest"] = payload[
            "response_construction_display_digest"
        ]
    else:
        raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")
    return tuple(values[column] for column in columns)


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


def _reject_noncanonical_json_constant(value: str) -> object:
    del value
    raise ValueError("non-canonical JSON constant")
