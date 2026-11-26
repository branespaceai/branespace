"""Read and validate exact promoted lineage for projection successors."""

from psycopg import Connection

from branespace.data_layer.postgresql.relevance.projection_operations import _text
from branespace.data_layer.postgresql.relevance.projection_records import (
    COLUMNS,
    JsonCodecError,
    decode_json,
    record_from_row,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)

_SOURCE_PROVIDER_FIELDS = (
    "source_authority_id",
    "source_corpus_id",
    "source_plugin_id",
    "provider_id",
    "provider_plugin_id",
)


def get_promoted_source_generation(
    connection: Connection,
    *,
    source_authority_id: str,
    source_corpus_id: str,
    source_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
) -> RelevanceHostProjectionCoordinationRecord | None:
    query, parameters = promoted_source_query(
        source_authority_id=source_authority_id,
        source_corpus_id=source_corpus_id,
        source_plugin_id=source_plugin_id,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
    )
    row = connection.execute(query, parameters).fetchone()
    return None if row is None else record_from_row(row)


def promoted_source_query(
    *,
    source_authority_id,
    source_corpus_id,
    source_plugin_id,
    provider_id,
    provider_plugin_id,
):
    """The original finite source selector, also composable by a closed owner."""
    return (
        f"""
                SELECT {COLUMNS}
                FROM relevance_host_projection_coordination
                WHERE source_authority_id = %s
                    AND source_corpus_id = %s
                    AND (authorization_json::jsonb #>> '{{source_plugin_id}}' COLLATE "C") = %s
                    AND provider_id = %s
                    AND provider_plugin_id = %s
                    AND lifecycle_state = 'promoted'
                    AND NOT EXISTS (
                        SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                        WHERE abandoned.job_id = relevance_host_projection_coordination.job_id
                    )
                ORDER BY target_generation DESC
                LIMIT 1
                """,
        tuple(
            _text(field, value)
            for field, value in zip(
                _SOURCE_PROVIDER_FIELDS,
                (
                    source_authority_id,
                    source_corpus_id,
                    source_plugin_id,
                    provider_id,
                    provider_plugin_id,
                ),
                strict=True,
            )
        ),
    )


def require_matching_base(
    connection: Connection,
    authorization: RelevanceHostProjectionJobAuthorization,
    target_corpus_revision: int,
) -> None:
    base = authorization.base_generation
    if base is None:
        return
    row = connection.execute(
        f"""
        SELECT {COLUMNS}
        FROM relevance_host_projection_coordination
        WHERE job_id = %s AND lifecycle_state = 'promoted'
            AND NOT EXISTS (
                SELECT 1 FROM relevance_host_projection_abandonments AS abandoned
                WHERE abandoned.job_id = relevance_host_projection_coordination.job_id
            )
        """,
        (base.job_id,),
    ).fetchone()
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "base relevance generation is not currently Core-promoted."
        )
    record = record_from_row(row)
    # The application owner proves semantic release compatibility before Job
    # creation. Recheck immutable lineage here; old/new release-bearing route,
    # privacy and tenant hashes stay distinct in their exact authorizations.
    if (
        record.as_promoted_base_generation() != base
        or any(
            record.authorization.payload[field] != authorization.payload[field]
            for field in _SOURCE_PROVIDER_FIELDS
        )
        or record.facet_set != authorization.facet_set
        or base.projection_space_digest != authorization.target_generation.projection_space_digest
        or base.generation >= authorization.target_generation.generation
        or base.indexed_through_revision > target_corpus_revision
    ):
        raise RelevanceHostProjectionValidationError(
            "base relevance generation does not match the successor authorization."
        )


def require_matching_job(
    connection,
    authorization: RelevanceHostProjectionJobAuthorization,
) -> None:
    row = connection.execute(
        """
        SELECT job_type, state, payload_json
        FROM jobs
        WHERE id = %s
        """,
        (authorization.job_id,),
    ).fetchone()
    if (
        row is None
        or row["job_type"] != RELEVANCE_HOST_PROJECTION_JOB_TYPE
        or row["state"] not in {JobState.QUEUED.value, JobState.RUNNING.value}
    ):
        raise RelevanceHostProjectionValidationError(
            "host relevance projection authorization requires its exact nonterminal Job."
        )
    try:
        metadata = RelevanceHostProjectionJobMetadata.from_payload(decode_json(row["payload_json"]))
    except (JsonCodecError, RelevanceHostProjectionValidationError) as exc:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job metadata is invalid."
        ) from exc
    expected = RelevanceHostProjectionJobAuthorization.from_metadata(
        job_id=authorization.job_id,
        metadata=metadata,
    )
    if expected.payload != authorization.payload:
        raise RelevanceHostProjectionValidationError(
            "host relevance projection Job metadata does not match authorization."
        )
