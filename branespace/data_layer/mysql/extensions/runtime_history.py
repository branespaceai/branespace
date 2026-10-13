"""Bounded activation provenance from an already-owned MySQL snapshot."""

import json

from pymysql.cursors import SSDictCursor

from branespace.data_layer.mysql.database.statements import rows
from branespace.data_layer.mysql.substrate.events import _event
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.substrate.events import require_non_empty

_QUERY = (
    "\nWITH plugin_events AS (\n    SELECT e.*,\n        (CASE "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.runtime_artifact_revision')) COLLATE "
    "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN "
    "'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin)) END) AS runtime_type,\n     "
    "   (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) NOT IN "
    "('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
    "'$.runtime_artifact_revision')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.runtime_artifact_revision')) COLLATE "
    "utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.runtime_artifact_revision')) COLLATE "
    "utf8mb4_0900_bin) END END)\n            AS runtime_revision,\n        (CASE "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.manifest_digest')) COLLATE utf8mb4_0900_bin) "
    "WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' "
    "ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.manifest_digest')) COLLATE "
    "utf8mb4_0900_bin)) END) AS manifest_type,\n        (CASE WHEN CHAR_LENGTH(CASE WHEN "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.manifest_digest')) COLLATE utf8mb4_0900_bin) "
    "NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
    "'$.manifest_digest')) COLLATE utf8mb4_0900_bin) END)<=71 THEN CASE WHEN "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.manifest_digest')) COLLATE utf8mb4_0900_bin) "
    "NOT IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
    "'$.manifest_digest')) COLLATE utf8mb4_0900_bin) END END)\n            AS "
    "manifest_digest,\n        (CASE (JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.provider_runtime_artifacts')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN "
    "'number' WHEN 'DOUBLE' THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
    "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.provider_runtime_artifacts')) COLLATE "
    "utf8mb4_0900_bin)) END) AS artifacts_type,\n        "
    "JSON_LENGTH(JSON_EXTRACT(payload_json, '$.provider_runtime_artifacts'))\n            "
    "AS artifacts_count,\n        JSON_EXTRACT(payload_json, "
    "'$.provider_runtime_artifacts')\n            AS artifacts,\n        1 AS unique_keys\n   "
    " FROM events e WHERE event_type IN (\n        SELECT value FROM "
    "JSON_TABLE(%(event_types)s, '$[*]' COLUMNS(value VARCHAR(512) PATH '$')) kinds\n    ) "
    "AND source=%(source)s\n      AND (CASE (JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.plugin_id')) COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' "
    "THEN 'number' WHEN 'DECIMAL' THEN 'number' ELSE "
    "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.plugin_id')) COLLATE "
    "utf8mb4_0900_bin)) END)='string'\n      AND STRCMP((CASE WHEN "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.plugin_id')) COLLATE utf8mb4_0900_bin) NOT "
    "IN ('NULL','ARRAY','OBJECT') THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
    "'$.plugin_id')) COLLATE utf8mb4_0900_bin) END),%(plugin)s)=0\n), first_explicit_marker "
    "AS (\n    SELECT MIN(sequence) AS sequence FROM plugin_events WHERE artifacts_type IS "
    "NOT NULL\n), canonical_candidates AS (\n    SELECT p.*, CASE WHEN "
    "artifacts_type='array' THEN 0 ELSE 1 END AS evidence_priority\n    FROM plugin_events "
    "p\n    WHERE unique_keys=1 AND runtime_type='string' AND "
    "CHAR_LENGTH(runtime_revision)=71\n      AND REGEXP_LIKE(runtime_revision,'^sha256:[0-9a"
    "-f]{64}$','c')\n      AND manifest_type='string' AND CHAR_LENGTH(manifest_digest)=71\n  "
    "    AND REGEXP_LIKE(manifest_digest,'^sha256:[0-9a-f]{64}$','c')\n      AND "
    "(manifest_digest<>%(manifest)s OR (%(scoped)s=1 AND artifacts_type='array' AND "
    "artifacts_count>0))\n      AND ((artifacts_type='array' AND (artifacts_count=0 OR "
    "%(scoped)s=1))\n           OR (artifacts_type IS NULL AND sequence < (SELECT sequence "
    "FROM first_explicit_marker)))\n), ranked_candidates AS (\n    SELECT p.* FROM "
    "canonical_candidates p\n    WHERE NOT EXISTS (\n        SELECT 1 FROM "
    "canonical_candidates earlier\n        WHERE earlier.runtime_revision=p.runtime_revision"
    "\n          AND (%(scoped)s=0 OR (earlier.artifacts IS NULL AND p.artifacts IS NULL)\n  "
    "             OR STRCMP(earlier.artifacts,p.artifacts)=0)\n          AND "
    "(earlier.evidence_priority<p.evidence_priority\n               OR "
    "(earlier.evidence_priority=p.evidence_priority AND earlier.sequence<p.sequence))\n    "
    ")\n), malformed_witness AS (\n    SELECT p.* FROM plugin_events p\n    WHERE "
    "unique_keys<>1\n       OR (artifacts_type IS NULL AND sequence >= (SELECT sequence "
    "FROM first_explicit_marker))\n       OR runtime_type NOT IN ('string','null')\n       "
    "OR (runtime_type='string' AND (runtime_revision IS NULL OR "
    "CHAR_LENGTH(runtime_revision)<>71\n           OR NOT "
    "REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c')))\n       OR "
    "(runtime_type='string' AND CHAR_LENGTH(runtime_revision)=71\n           AND "
    "REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c') AND (\n             "
    "manifest_type IS NULL OR manifest_type<>'string' OR manifest_digest IS NULL\n          "
    "   OR CHAR_LENGTH(manifest_digest)<>71\n             OR NOT "
    "REGEXP_LIKE(manifest_digest,'^sha256:[0-9a-f]{64}$','c')\n             OR "
    "(artifacts_type IS NOT NULL AND artifacts_type<>'array')\n             OR "
    "(manifest_digest=%(manifest)s AND (artifacts_type IS NULL\n                 OR "
    "(artifacts_type='array' AND artifacts_count=0\n                     AND (%(fallback)s "
    "IS NULL OR runtime_revision<>%(fallback)s))))\n           ))\n    ORDER BY sequence "
    "LIMIT 1\n), bounded_results AS (\n    SELECT sequence,id,event_type,actor_id,source,payl"
    "oad_json,created_at\n    FROM ranked_candidates ORDER BY sequence LIMIT "
    "%(maximum)s\n)\nSELECT sequence,id,event_type,actor_id,source,payload_json,created_at,1 "
    "AS malformed\nFROM malformed_witness\nUNION ALL\nSELECT "
    "sequence,id,event_type,actor_id,source,payload_json,created_at,0 AS malformed\nFROM "
    "bounded_results ORDER BY sequence\n"
)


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
    event_types = tuple(require_non_empty("event_type", value) for value in event_types)
    event_source = require_non_empty("event_source", event_source)
    plugin_id = require_non_empty("plugin_id", plugin_id)

    # MySQL JSON operators normalize duplicate object keys. Inspect retained text
    # before native candidate ranking, including a duplicated plugin selector that
    # native JSON_EXTRACT could otherwise hide. This runs in the caller's snapshot.
    class ObjectPairs(list):
        pass

    with connection.cursor(SSDictCursor) as cursor:
        cursor.execute(
            "SELECT * FROM events WHERE event_type IN ("
            + ",".join("%s" for _ in event_types)
            + ") AND source=%s ORDER BY sequence",
            (*event_types, event_source),
        )
        for record in cursor:
            payload = json.loads(record["payload_json"], object_pairs_hook=ObjectPairs)
            if isinstance(payload, ObjectPairs) and any(
                key == "plugin_id" and value == plugin_id for key, value in payload
            ):
                _event(record)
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
    )
    if any(record["malformed"] for record in records):
        raise ValueError("runtime provenance is unavailable")
    return tuple(_event(record) for record in records)
