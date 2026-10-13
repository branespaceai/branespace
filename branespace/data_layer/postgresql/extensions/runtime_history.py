"""Bounded canonical activation provenance in a caller-owned native snapshot."""

from branespace.data_layer.postgresql.substrate.events import _event
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.substrate.events import require_non_empty

_QUERY = """
WITH source_events AS (
    SELECT *, payload_json::json AS document
    FROM events WHERE event_type = ANY(%(event_types)s) AND source = %(source)s
), plugin_events AS (
    SELECT *,
        json_typeof(document->'runtime_artifact_revision') AS runtime_type,
        document->>'runtime_artifact_revision' AS runtime_revision,
        json_typeof(document->'manifest_digest') AS manifest_type,
        document->>'manifest_digest' AS manifest_digest,
        json_typeof(document->'provider_runtime_artifacts') AS artifacts_type,
        CASE WHEN json_typeof(document->'provider_runtime_artifacts') = 'array'
             THEN json_array_length(document->'provider_runtime_artifacts') ELSE 0 END AS artifacts_count,
        (SELECT count(*) FROM json_each(document)) AS key_count,
        (SELECT count(DISTINCT key) FROM json_each(document)) AS distinct_key_count
    FROM source_events
    WHERE EXISTS (
        SELECT 1 FROM json_each(document) AS entry
        WHERE entry.key = 'plugin_id' AND json_typeof(entry.value) = 'string'
          AND entry.value #>> '{}' = %(plugin)s
    )
), first_explicit_marker AS (
    SELECT min(sequence) AS sequence FROM plugin_events WHERE artifacts_type IS NOT NULL
), canonical_candidates AS (
    SELECT *, CASE WHEN artifacts_type = 'array' THEN 0 ELSE 1 END AS evidence_priority
    FROM plugin_events
    WHERE key_count = distinct_key_count
      AND runtime_type = 'string' AND length(runtime_revision) = 71
      AND runtime_revision ~ '^sha256:[0-9a-f]{64}$'
      AND manifest_type = 'string' AND length(manifest_digest) = 71
      AND manifest_digest ~ '^sha256:[0-9a-f]{64}$'
      AND (manifest_digest <> %(manifest)s
           OR (%(scoped)s AND artifacts_type = 'array' AND artifacts_count > 0))
      AND ((artifacts_type = 'array' AND (artifacts_count = 0 OR %(scoped)s))
           OR (artifacts_type IS NULL AND sequence < (SELECT sequence FROM first_explicit_marker)))
), ranked_candidates AS (
    SELECT *, row_number() OVER (
        PARTITION BY runtime_revision,
            CASE WHEN %(scoped)s THEN (document->'provider_runtime_artifacts')::text ELSE '' END
        ORDER BY evidence_priority, sequence
    ) AS candidate_rank FROM canonical_candidates
), malformed_witness AS (
    SELECT * FROM plugin_events
    WHERE key_count <> distinct_key_count
       OR (artifacts_type IS NULL AND sequence >= (SELECT sequence FROM first_explicit_marker))
       OR runtime_type NOT IN ('string', 'null')
       OR (runtime_type = 'string' AND (
            length(runtime_revision) <> 71 OR runtime_revision !~ '^sha256:[0-9a-f]{64}$'))
       OR (runtime_type = 'string' AND length(runtime_revision) = 71
            AND runtime_revision ~ '^sha256:[0-9a-f]{64}$' AND (
            manifest_type IS NULL OR manifest_type <> 'string'
            OR length(manifest_digest) <> 71 OR manifest_digest !~ '^sha256:[0-9a-f]{64}$'
            OR (artifacts_type IS NOT NULL AND artifacts_type <> 'array')
            OR (manifest_digest = %(manifest)s AND (
                artifacts_type IS NULL OR (artifacts_type = 'array' AND artifacts_count = 0
                AND NOT (%(fallback)s::text IS NOT NULL AND runtime_revision = %(fallback)s))
            ))
       ))
    ORDER BY sequence LIMIT 1
), bounded_results AS (
    SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
    FROM ranked_candidates WHERE candidate_rank = 1 ORDER BY sequence LIMIT %(limit)s
)
SELECT sequence, id, event_type, actor_id, source, payload_json, created_at, true AS malformed
FROM malformed_witness
UNION ALL
SELECT sequence, id, event_type, actor_id, source, payload_json, created_at, false AS malformed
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
    rows = connection.execute(
        _QUERY,
        {
            "event_types": [require_non_empty("event_type", value) for value in event_types],
            "source": require_non_empty("event_source", event_source),
            "plugin": require_non_empty("plugin_id", plugin_id),
            "manifest": require_non_empty("current_manifest_digest", current_manifest_digest),
            "limit": limit,
            "scoped": include_scoped,
            "fallback": fallback,
        },
    ).fetchall()
    if any(row["malformed"] for row in rows):
        raise ValueError("runtime provenance is unavailable")
    return tuple(_event(row) for row in rows)
