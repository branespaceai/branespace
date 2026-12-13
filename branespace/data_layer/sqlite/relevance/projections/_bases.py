"""Read and validate exact promoted lineage for projection successors."""

import sqlite3

from branespace.data_layer.common.relevance.current.projection_checks import _text
from branespace.data_layer.sqlite.relevance.projections._records import COLUMNS, record_from_row
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionJobAuthorization,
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
    connection: sqlite3.Connection,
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
                WHERE source_authority_id = ?
                    AND source_corpus_id = ?
                    AND json_extract(authorization_json, '$.source_plugin_id') = ?
                    AND provider_id = ?
                    AND provider_plugin_id = ?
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
    connection: sqlite3.Connection,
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
        WHERE job_id = ? AND lifecycle_state = 'promoted'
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
