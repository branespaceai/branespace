from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    RuntimeValidationError,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
    MemoryRevectorizeJobMetadata,
    validate_memory_revectorize_job_authorization_state,
    validate_memory_revectorize_job_authorization_transition,
)
from branespace.kernel.domain.memory.revectorization_primitives import (
    MEMORY_REVECTORIZE_JOB_TYPE,
    MemoryRevectorizationValidationError,
)
from branespace.kernel.ports.memory.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationRecord,
)

MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT = 64

_LIVE_JOB_STATES = frozenset((JobState.QUEUED, JobState.RUNNING))
_LIVE_AUTHORIZATION_STATES = frozenset(
    (
        MemoryRevectorizeJobAuthorizationState.ACTIVE,
        MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
        MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
    )
)

_AUTHORIZATION_COLUMNS = """
    job_id,
    authorization_json,
    authorization_digest,
    provider_id,
    provider_plugin_id,
    provider_activated_manifest_digest,
    provider_runtime_artifact_revision,
    memory_scope_id,
    memory_scope_digest,
    authority_scope_schema_id,
    authority_scope_digest,
    binding_schema_id,
    binding_digest,
    state,
    acquisition_generation,
    created_at,
    updated_at,
    last_acquired_at,
    cancel_requested_at,
    cutover_reserved_at,
    invalidated_at
"""

_LIVE_SCAN_COLUMNS = """
    jobs.id AS live_job_id,
    jobs.job_type AS live_job_type,
    jobs.state AS live_job_state,
    jobs.payload_json AS live_job_payload_json,
    jobs.created_at AS live_job_created_at,
    jobs.updated_at AS live_job_updated_at,
    authorizations.job_id AS job_id,
    authorizations.authorization_json AS authorization_json,
    authorizations.authorization_digest AS authorization_digest,
    authorizations.provider_id AS provider_id,
    authorizations.provider_plugin_id AS provider_plugin_id,
    authorizations.provider_activated_manifest_digest AS provider_activated_manifest_digest,
    authorizations.provider_runtime_artifact_revision AS provider_runtime_artifact_revision,
    authorizations.memory_scope_id AS memory_scope_id,
    authorizations.memory_scope_digest AS memory_scope_digest,
    authorizations.authority_scope_schema_id AS authority_scope_schema_id,
    authorizations.authority_scope_digest AS authority_scope_digest,
    authorizations.binding_schema_id AS binding_schema_id,
    authorizations.binding_digest AS binding_digest,
    authorizations.state AS state,
    authorizations.acquisition_generation AS acquisition_generation,
    authorizations.created_at AS created_at,
    authorizations.updated_at AS updated_at,
    authorizations.last_acquired_at AS last_acquired_at,
    authorizations.cancel_requested_at AS cancel_requested_at,
    authorizations.cutover_reserved_at AS cutover_reserved_at,
    authorizations.invalidated_at AS invalidated_at
"""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizeLiveJobAuthorizationRecord:
    """One exact, immutable startup-recovery candidate."""

    job: Job
    metadata: MemoryRevectorizeJobMetadata
    authorization_record: MemoryRevectorizeJobAuthorizationRecord

    def __post_init__(self) -> None:
        _validate_live_job_authorization_record(self)


class SQLiteMemoryRevectorizeJobAuthorizationStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def latest_job_id(self, *, provider_id: str, memory_scope_id: str) -> str | None:
        row = self._connection.execute(
            """SELECT job_id FROM memory_revectorization_job_authorizations
               WHERE provider_id = ? AND memory_scope_id = ?
               ORDER BY created_at DESC, rowid DESC LIMIT 1""",
            (provider_id, memory_scope_id),
        ).fetchone()
        return None if row is None else row["job_id"]

    def create(
        self,
        *,
        authorization: MemoryRevectorizeJobAuthorization,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        exact_authorization = _require_authorization(authorization)
        exact_now = _require_timestamp("now", now)
        self._require_matching_nonterminal_job(exact_authorization)
        payload = exact_authorization.payload
        provider = payload["provider"]
        memory_scope = payload["memory_scope"]
        authority_scope = payload["authority_scope"]
        binding = payload["binding"]
        try:
            authorization_json = encode_canonical_json(dict(payload))
        except JsonCodecError as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization must be JSON-serializable."
            ) from exc
        row = self._connection.execute(
            f"""
            INSERT INTO memory_revectorization_job_authorizations (
                job_id,
                authorization_json,
                authorization_digest,
                provider_id,
                provider_plugin_id,
                provider_activated_manifest_digest,
                provider_runtime_artifact_revision,
                memory_scope_id,
                memory_scope_digest,
                authority_scope_schema_id,
                authority_scope_digest,
                binding_schema_id,
                binding_digest,
                state,
                acquisition_generation,
                created_at,
                updated_at,
                last_acquired_at,
                cancel_requested_at,
                cutover_reserved_at,
                invalidated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, NULL, NULL, NULL, NULL)
            RETURNING {_AUTHORIZATION_COLUMNS}
            """,
            (
                exact_authorization.job_id,
                authorization_json,
                exact_authorization.digest,
                provider["provider_id"],
                provider["provider_plugin_id"],
                provider["activated_manifest_digest"],
                provider["runtime_artifact_revision"],
                memory_scope["memory_scope_id"],
                memory_scope["digest"],
                authority_scope["schema_id"],
                authority_scope["digest"],
                binding["schema_id"],
                binding["digest"],
                exact_now,
                exact_now,
            ),
        ).fetchone()
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization was not persisted."
            )
        return _record_from_row(row)

    def get(self, job_id: str) -> MemoryRevectorizeJobAuthorizationRecord | None:
        exact_job_id = _require_text("job_id", job_id)
        row = self._connection.execute(
            f"""
            SELECT {_AUTHORIZATION_COLUMNS}
            FROM memory_revectorization_job_authorizations
            WHERE job_id = ?
            """,
            (exact_job_id,),
        ).fetchone()
        return None if row is None else _record_from_row(row)

    def list_live(
        self,
        *,
        limit: int,
    ) -> tuple[MemoryRevectorizeLiveJobAuthorizationRecord, ...]:
        """Return one bounded, deterministic startup-recovery snapshot."""

        exact_limit = _require_live_scan_limit(limit)
        rows = self._connection.execute(
            f"""
            SELECT {_LIVE_SCAN_COLUMNS}
            FROM jobs
            LEFT JOIN memory_revectorization_job_authorizations AS authorizations
                ON authorizations.job_id = jobs.id
            WHERE jobs.job_type = ?
                AND jobs.state IN (?, ?)
            ORDER BY
                authorizations.last_acquired_at IS NOT NULL,
                authorizations.last_acquired_at,
                jobs.created_at,
                jobs.id
            LIMIT ?
            """,
            (
                MEMORY_REVECTORIZE_JOB_TYPE,
                JobState.QUEUED.value,
                JobState.RUNNING.value,
                exact_limit,
            ),
        ).fetchall()
        if len(rows) > exact_limit:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization live scan exceeded its limit."
            )

        records: list[MemoryRevectorizeLiveJobAuthorizationRecord] = []
        previous_ordering_key: tuple[int, str, str, str] | None = None
        seen_job_ids: set[str] = set()
        for row in rows:
            record = _live_record_from_row(row)
            last_acquired_at = record.authorization_record.last_acquired_at
            ordering_key = (
                int(last_acquired_at is not None),
                "" if last_acquired_at is None else last_acquired_at,
                record.job.created_at,
                record.job.id,
            )
            if record.job.id in seen_job_ids or (
                previous_ordering_key is not None and ordering_key <= previous_ordering_key
            ):
                raise MemoryRevectorizationValidationError(
                    "Memory revectorization live scan evidence is duplicate or unordered."
                )
            seen_job_ids.add(record.job.id)
            previous_ordering_key = ordering_key
            records.append(record)
        return tuple(records)

    def acquire(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_state: MemoryRevectorizeJobAuthorizationState,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        exact_job_id = _require_text("job_id", job_id)
        exact_digest = _require_digest("authorization_digest", authorization_digest)
        exact_state = validate_memory_revectorize_job_authorization_state(expected_state)
        if exact_state is MemoryRevectorizeJobAuthorizationState.INVALIDATED:
            raise MemoryRevectorizationValidationError(
                "invalidated Memory revectorization authority cannot be acquired."
            )
        exact_now = _require_timestamp("now", now)
        row = self._connection.execute(
            f"""
            UPDATE memory_revectorization_job_authorizations
            SET acquisition_generation = acquisition_generation + 1,
                last_acquired_at = ?,
                updated_at = ?
            WHERE job_id = ?
                AND authorization_digest = ?
                AND state = ?
                AND EXISTS (
                    SELECT 1
                    FROM jobs
                    WHERE jobs.id = memory_revectorization_job_authorizations.job_id
                        AND jobs.job_type = ?
                        AND jobs.state IN ('queued', 'running')
                )
            RETURNING {_AUTHORIZATION_COLUMNS}
            """,
            (
                exact_now,
                exact_now,
                exact_job_id,
                exact_digest,
                exact_state.value,
                MEMORY_REVECTORIZE_JOB_TYPE,
            ),
        ).fetchone()
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization is unavailable for acquisition."
            )
        return _record_from_row(row)

    def reserve_cutover(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_acquisition_generation: int,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        exact_job_id = _require_text("job_id", job_id)
        exact_digest = _require_digest("authorization_digest", authorization_digest)
        exact_generation = _require_generation(expected_acquisition_generation)
        exact_now = _require_timestamp("now", now)
        row = self._connection.execute(
            f"""
            UPDATE memory_revectorization_job_authorizations
            SET state = 'cutover_reserved',
                updated_at = ?,
                cutover_reserved_at = ?
            WHERE job_id = ?
                AND authorization_digest = ?
                AND state = 'active'
                AND acquisition_generation = ?
                AND EXISTS (
                    SELECT 1
                    FROM settings
                    WHERE settings.scope_type = ?
                        AND settings.scope_id =
                            memory_revectorization_job_authorizations.provider_plugin_id
                        AND settings.key = ?
                        AND json_valid(settings.value_json)
                        AND json_type(settings.value_json) = 'object'
                        AND json_type(settings.value_json, '$.revision') = 'text'
                        AND json_extract(settings.value_json, '$.revision') = json_extract(
                            memory_revectorization_job_authorizations.authorization_json,
                            '$.desired_settings_revision'
                        )
                )
            RETURNING {_AUTHORIZATION_COLUMNS}
            """,
            (
                exact_now,
                exact_now,
                exact_job_id,
                exact_digest,
                exact_generation,
                PLUGIN_SETTINGS_SCOPE_TYPE,
                PLUGIN_SETTINGS_DOCUMENT_KEY,
            ),
        ).fetchone()
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization cutover reservation lost its settings or lifecycle fence."
            )
        return _record_from_row(row)

    def transition(
        self,
        *,
        job_id: str,
        authorization_digest: str,
        expected_state: MemoryRevectorizeJobAuthorizationState,
        expected_acquisition_generation: int,
        state: MemoryRevectorizeJobAuthorizationState,
        now: str,
    ) -> MemoryRevectorizeJobAuthorizationRecord:
        exact_job_id = _require_text("job_id", job_id)
        exact_digest = _require_digest("authorization_digest", authorization_digest)
        exact_expected_state = validate_memory_revectorize_job_authorization_state(expected_state)
        exact_generation = _require_generation(expected_acquisition_generation)
        exact_state = validate_memory_revectorize_job_authorization_state(state)
        if exact_state is MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED:
            raise MemoryRevectorizationValidationError(
                "cutover reservation requires reserve_cutover."
            )
        validate_memory_revectorize_job_authorization_transition(
            exact_expected_state,
            exact_state,
        )
        exact_now = _require_timestamp("now", now)

        timestamp_assignment = {
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: (
                "cancel_requested_at = ?",
                (exact_now,),
            ),
            MemoryRevectorizeJobAuthorizationState.INVALIDATED: (
                "invalidated_at = ?",
                (exact_now,),
            ),
        }.get(exact_state)
        if timestamp_assignment is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization cannot transition to active."
            )
        assignment, assignment_parameters = timestamp_assignment
        row = self._connection.execute(
            f"""
            UPDATE memory_revectorization_job_authorizations
            SET state = ?,
                updated_at = ?,
                {assignment}
            WHERE job_id = ?
                AND authorization_digest = ?
                AND state = ?
                AND acquisition_generation = ?
            RETURNING {_AUTHORIZATION_COLUMNS}
            """,
            (
                exact_state.value,
                exact_now,
                *assignment_parameters,
                exact_job_id,
                exact_digest,
                exact_expected_state.value,
                exact_generation,
            ),
        ).fetchone()
        if row is None:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization transition lost its fence."
            )
        return _record_from_row(row)

    def _require_matching_nonterminal_job(
        self,
        authorization: MemoryRevectorizeJobAuthorization,
    ) -> None:
        row = self._connection.execute(
            """
            SELECT job_type, state, payload_json
            FROM jobs
            WHERE id = ?
            """,
            (authorization.job_id,),
        ).fetchone()
        if (
            row is None
            or row["job_type"] != MEMORY_REVECTORIZE_JOB_TYPE
            or row["state"] not in ("queued", "running")
        ):
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job authorization requires its exact nonterminal Job."
            )
        try:
            metadata = MemoryRevectorizeJobMetadata.from_payload(decode_json(row["payload_json"]))
        except (JsonCodecError, MemoryRevectorizationValidationError) as exc:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job metadata is invalid."
            ) from exc
        if metadata.digest != authorization.payload["job_metadata_digest"]:
            raise MemoryRevectorizationValidationError(
                "Memory revectorization Job metadata does not match authorization."
            )
        authorization_payload = authorization.payload
        metadata_payload = metadata.payload
        for field_name in (
            "job_type",
            "provider",
            "memory_scope",
            "target_embedding",
            "desired_settings_revision",
            "binding",
            "authority_scope",
        ):
            if authorization_payload[field_name] != metadata_payload[field_name]:
                raise MemoryRevectorizationValidationError(
                    "Memory revectorization Job metadata does not match authorization."
                )


def _live_record_from_row(
    row: sqlite3.Row,
) -> MemoryRevectorizeLiveJobAuthorizationRecord:
    try:
        job = Job(
            id=row["live_job_id"],
            job_type=row["live_job_type"],
            state=JobState(row["live_job_state"]),
            payload=decode_json(row["live_job_payload_json"]),
            created_at=row["live_job_created_at"],
            updated_at=row["live_job_updated_at"],
        )
        metadata = MemoryRevectorizeJobMetadata.from_payload(job.payload)
        authorization_record = _record_from_row(row)
        return MemoryRevectorizeLiveJobAuthorizationRecord(
            job=job,
            metadata=metadata,
            authorization_record=authorization_record,
        )
    except MemoryRevectorizationValidationError:
        raise
    except (
        IndexError,
        JsonCodecError,
        KeyError,
        RuntimeValidationError,
        TypeError,
        ValueError,
    ) as exc:
        raise MemoryRevectorizationValidationError(
            "persisted Memory revectorization live scan evidence is invalid."
        ) from exc


def _validate_live_job_authorization_record(
    record: MemoryRevectorizeLiveJobAuthorizationRecord,
) -> None:
    if type(record.job) is not Job:
        raise MemoryRevectorizationValidationError(
            "live Memory revectorization record requires an exact Job."
        )
    if type(record.metadata) is not MemoryRevectorizeJobMetadata:
        raise MemoryRevectorizationValidationError(
            "live Memory revectorization record requires exact Job metadata."
        )
    if type(record.authorization_record) is not MemoryRevectorizeJobAuthorizationRecord:
        raise MemoryRevectorizationValidationError(
            "live Memory revectorization record requires an exact authorization record."
        )

    job = record.job
    metadata = record.metadata
    authorization_record = record.authorization_record
    authorization = authorization_record.authorization
    if (
        job.job_type != MEMORY_REVECTORIZE_JOB_TYPE
        or job.state not in _LIVE_JOB_STATES
        or authorization_record.state not in _LIVE_AUTHORIZATION_STATES
        or job.id != authorization_record.job_id
        or metadata.payload != job.payload
        or metadata.digest != authorization.payload["job_metadata_digest"]
    ):
        raise MemoryRevectorizationValidationError(
            "live Memory revectorization Job and authorization do not match."
        )
    for field_name in (
        "job_type",
        "provider",
        "memory_scope",
        "target_embedding",
        "desired_settings_revision",
        "binding",
        "authority_scope",
    ):
        if authorization.payload[field_name] != metadata.payload[field_name]:
            raise MemoryRevectorizationValidationError(
                "live Memory revectorization Job and authorization do not match."
            )


def _record_from_row(row: sqlite3.Row) -> MemoryRevectorizeJobAuthorizationRecord:
    try:
        authorization = MemoryRevectorizeJobAuthorization.from_payload(
            decode_json(row["authorization_json"])
        )
    except (JsonCodecError, MemoryRevectorizationValidationError) as exc:
        raise MemoryRevectorizationValidationError(
            "persisted Memory revectorization Job authorization is invalid."
        ) from exc
    _require_row_identity(row, authorization)
    return MemoryRevectorizeJobAuthorizationRecord(
        authorization=authorization,
        authorization_digest=row["authorization_digest"],
        state=row["state"],
        acquisition_generation=row["acquisition_generation"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_acquired_at=row["last_acquired_at"],
        cancel_requested_at=row["cancel_requested_at"],
        cutover_reserved_at=row["cutover_reserved_at"],
        invalidated_at=row["invalidated_at"],
    )


def _require_row_identity(
    row: sqlite3.Row,
    authorization: MemoryRevectorizeJobAuthorization,
) -> None:
    payload = authorization.payload
    provider = payload["provider"]
    memory_scope = payload["memory_scope"]
    authority_scope = payload["authority_scope"]
    binding = payload["binding"]
    expected: dict[str, Any] = {
        "job_id": authorization.job_id,
        "authorization_digest": authorization.digest,
        "provider_id": provider["provider_id"],
        "provider_plugin_id": provider["provider_plugin_id"],
        "provider_activated_manifest_digest": provider["activated_manifest_digest"],
        "provider_runtime_artifact_revision": provider["runtime_artifact_revision"],
        "memory_scope_id": memory_scope["memory_scope_id"],
        "memory_scope_digest": memory_scope["digest"],
        "authority_scope_schema_id": authority_scope["schema_id"],
        "authority_scope_digest": authority_scope["digest"],
        "binding_schema_id": binding["schema_id"],
        "binding_digest": binding["digest"],
    }
    if any(row[field_name] != expected_value for field_name, expected_value in expected.items()):
        raise MemoryRevectorizationValidationError(
            "persisted Memory revectorization Job authorization identity is inconsistent."
        )


def _require_authorization(value: object) -> MemoryRevectorizeJobAuthorization:
    if type(value) is not MemoryRevectorizeJobAuthorization:
        raise MemoryRevectorizationValidationError(
            "authorization must be a MemoryRevectorizeJobAuthorization."
        )
    return value


def _require_text(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a non-empty unpadded string."
        )
    return value


def _require_timestamp(field_name: str, value: object) -> str:
    return _require_text(field_name, value)


def _require_digest(field_name: str, value: object) -> str:
    digest = _require_text(field_name, value)
    if (
        len(digest) != 71
        or not digest.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in digest[7:])
    ):
        raise MemoryRevectorizationValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    return digest


def _require_generation(value: object) -> int:
    if type(value) is not int or value < 0:
        raise MemoryRevectorizationValidationError(
            "expected_acquisition_generation must be a non-negative integer."
        )
    return value


def _require_live_scan_limit(value: object) -> int:
    if type(value) is not int or value < 1 or value > MEMORY_REVECTORIZATION_LIVE_SCAN_MAX_LIMIT:
        raise MemoryRevectorizationValidationError(
            "limit must be a positive integer within the Memory revectorization live-scan bound."
        )
    return value
