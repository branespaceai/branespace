"""Read and validate exact promoted lineage for projection successors."""

from pyodbc import Connection

from branespace.data_layer.common.relevance.current.projection_checks import _text
from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.relevance.projection_records import COLUMNS, record_from_row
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
    row = native_row(connection, query, parameters)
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
        f"SELECT "
        f"{COLUMNS}"
        f" FROM relevance_host_projection_coordination WHERE "
        f"source_coordinate_key=[__core__].core_scoped_grant_coordinate("
        f"%(1)s,%(2)s,%(3)s,N'relevance.projection.source',N'v1') AND (CASE WHEN "
        f"CONVERT(varbinary(max),source_authority_id)=CONVERT(varbinary(max),%(1)s) THEN 0 "
        f"WHEN source_authority_id IS NULL OR %(1)s IS NULL THEN NULL ELSE 1 END)=0 AND "
        f"(CASE WHEN CONVERT(varbinary(max),source_corpus_id)=CONVERT(varbinary(max),%(2)s) "
        f"THEN 0 WHEN source_corpus_id IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)=0 AND "
        f"(CASE WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(authorization_json,"
        f"N'$',N'source_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varb"
        f"inary(max),%(3)s) THEN 0 WHEN ([__core__].core_json_scalar(authorization_json,N'$'"
        f",N'source_plugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(3)s "
        f"IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
        f"CONVERT(varbinary(max),provider_id)=CONVERT(varbinary(max),%(4)s) THEN 0 WHEN "
        f"provider_id IS NULL OR %(4)s IS NULL THEN NULL ELSE 1 END)=0 AND (CASE WHEN "
        f"CONVERT(varbinary(max),provider_plugin_id)=CONVERT(varbinary(max),%(5)s) THEN 0 "
        f"WHEN provider_plugin_id IS NULL OR %(5)s IS NULL THEN NULL ELSE 1 END)=0 AND "
        f"lifecycle_state = 'promoted' AND NOT EXISTS ( SELECT 1 FROM "
        f"relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
        f"relevance_host_projection_coordination.job_id ) ORDER BY target_generation DESC "
        f"OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY",
        native_bindings(
            tuple(
                (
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
                )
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
    row = native_row(
        connection,
        (
            f"SELECT "
            f"{COLUMNS}"
            f" FROM relevance_host_projection_coordination WHERE job_id = %(1)s AND "
            f"lifecycle_state = 'promoted' AND NOT EXISTS ( SELECT 1 FROM "
            f"relevance_host_projection_abandonments abandoned WHERE abandoned.job_id = "
            f"relevance_host_projection_coordination.job_id )"
        ),
        native_bindings((base.job_id,)),
    )
    if row is None:
        raise RelevanceHostProjectionValidationError(
            "base relevance generation is not currently Core-promoted."
        )
    record = record_from_row(row)
    if (
        record.as_promoted_base_generation() != base
        or any(
            record.authorization.payload[field] != authorization.payload[field]
            for field in _SOURCE_PROVIDER_FIELDS
        )
        or record.facet_set != authorization.facet_set
        or (base.projection_space_digest != authorization.target_generation.projection_space_digest)
        or (base.generation >= authorization.target_generation.generation)
        or (base.indexed_through_revision > target_corpus_revision)
    ):
        raise RelevanceHostProjectionValidationError(
            "base relevance generation does not match the successor authorization."
        )
