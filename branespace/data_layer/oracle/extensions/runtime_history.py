"""Bounded activation provenance from an already-owned Oracle snapshot."""

import json

from branespace.data_layer.oracle.database.statements import rows
from branespace.data_layer.oracle.substrate.events import _event
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.substrate.events import require_non_empty

_QUERY = """
WITH plugin_events AS (
    SELECT e.*,
        JSON_VALUE(payload_json,'$.runtime_artifact_revision.type()') AS runtime_type,
        JSON_VALUE(payload_json,'$.runtime_artifact_revision' RETURNING VARCHAR2(71) NULL ON ERROR)
            AS runtime_revision,
        JSON_VALUE(payload_json,'$.manifest_digest.type()') AS manifest_type,
        JSON_VALUE(payload_json,'$.manifest_digest' RETURNING VARCHAR2(71) NULL ON ERROR)
            AS manifest_digest,
        JSON_VALUE(payload_json,'$.provider_runtime_artifacts.type()') AS artifacts_type,
        JSON_VALUE(payload_json,'$.provider_runtime_artifacts.size()' RETURNING NUMBER NULL ON ERROR)
            AS artifacts_count,
        JSON_QUERY(payload_json,'$.provider_runtime_artifacts' RETURNING CLOB NULL ON ERROR)
            AS artifacts,
        CASE WHEN payload_json IS JSON STRICT WITH UNIQUE KEYS THEN 1 ELSE 0 END AS unique_keys
    FROM events e WHERE event_type IN (
        SELECT value FROM JSON_TABLE(:event_types, '$[*]' COLUMNS(value VARCHAR2(512 CHAR) PATH '$'))
    ) AND source=:source
      AND JSON_VALUE(payload_json,'$.plugin_id.type()')='string'
      AND DBMS_LOB.COMPARE(JSON_VALUE(payload_json,'$.plugin_id' RETURNING CLOB),:plugin)=0
), first_explicit_marker AS (
    SELECT MIN(sequence) AS sequence FROM plugin_events WHERE artifacts_type IS NOT NULL
), canonical_candidates AS (
    SELECT p.*, CASE WHEN artifacts_type='array' THEN 0 ELSE 1 END AS evidence_priority
    FROM plugin_events p
    WHERE unique_keys=1 AND runtime_type='string' AND LENGTH(runtime_revision)=71
      AND REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c')
      AND manifest_type='string' AND LENGTH(manifest_digest)=71
      AND REGEXP_LIKE(manifest_digest,'^sha256:[0-9a-f]{64}$','c')
      AND (manifest_digest<>:manifest OR (:scoped=1 AND artifacts_type='array' AND artifacts_count>0))
      AND ((artifacts_type='array' AND (artifacts_count=0 OR :scoped=1))
           OR (artifacts_type IS NULL AND sequence < (SELECT sequence FROM first_explicit_marker)))
), ranked_candidates AS (
    SELECT p.* FROM canonical_candidates p
    WHERE NOT EXISTS (
        SELECT 1 FROM canonical_candidates earlier
        WHERE earlier.runtime_revision=p.runtime_revision
          AND (:scoped=0 OR (earlier.artifacts IS NULL AND p.artifacts IS NULL)
               OR DBMS_LOB.COMPARE(earlier.artifacts,p.artifacts)=0)
          AND (earlier.evidence_priority<p.evidence_priority
               OR (earlier.evidence_priority=p.evidence_priority AND earlier.sequence<p.sequence))
    )
), malformed_witness AS (
    SELECT p.* FROM plugin_events p
    WHERE unique_keys<>1
       OR (artifacts_type IS NULL AND sequence >= (SELECT sequence FROM first_explicit_marker))
       OR runtime_type NOT IN ('string','null')
       OR (runtime_type='string' AND (runtime_revision IS NULL OR LENGTH(runtime_revision)<>71
           OR NOT REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c')))
       OR (runtime_type='string' AND LENGTH(runtime_revision)=71
           AND REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c') AND (
             manifest_type IS NULL OR manifest_type<>'string' OR manifest_digest IS NULL
             OR LENGTH(manifest_digest)<>71
             OR NOT REGEXP_LIKE(manifest_digest,'^sha256:[0-9a-f]{64}$','c')
             OR (artifacts_type IS NOT NULL AND artifacts_type<>'array')
             OR (manifest_digest=:manifest AND (artifacts_type IS NULL
                 OR (artifacts_type='array' AND artifacts_count=0
                     AND (:fallback IS NULL OR runtime_revision<>:fallback))))
           ))
    ORDER BY sequence FETCH FIRST 1 ROW ONLY
), bounded_results AS (
    SELECT sequence,id,event_type,actor_id,source,payload_json,created_at
    FROM ranked_candidates ORDER BY sequence FETCH FIRST :maximum ROWS ONLY
)
SELECT sequence,id,event_type,actor_id,source,payload_json,created_at,1 AS malformed
FROM malformed_witness
UNION ALL
SELECT sequence,id,event_type,actor_id,source,payload_json,created_at,0 AS malformed
FROM bounded_results ORDER BY sequence
"""


def read_runtime_history(
    connection,
    *,
    event_types,
    event_source,
    plugin_id,
    current_manifest_digest,
    limit,
    include_scoped=False,
    current_fallback_runtime_artifact_revision=None,
):
    if type(limit) is not int or not 1 <= limit <= 4097 or type(include_scoped) is not bool:
        raise ValueError("runtime provenance bounds are unavailable")
    if not event_types:
        return ()
    fallback = current_fallback_runtime_artifact_revision
    if fallback is not None:
        if not include_scoped:
            raise ValueError("current fallback requires semantic history inspection")
        fallback = validate_runtime_artifact_digest(fallback, field_name="current_fallback")
    records = rows(
        connection,
        _QUERY,
        {
            "event_types": json.dumps(
                [require_non_empty("event_type", value) for value in event_types]
            ),
            "source": require_non_empty("event_source", event_source),
            "plugin": require_non_empty("plugin_id", plugin_id),
            "manifest": require_non_empty("current_manifest_digest", current_manifest_digest),
            "maximum": limit,
            "scoped": int(include_scoped),
            "fallback": fallback,
        },
        clob_parameters=("event_types", "plugin"),
    )
    if any(record["malformed"] for record in records):
        raise ValueError("runtime provenance is unavailable")
    return tuple(_event(record) for record in records)
