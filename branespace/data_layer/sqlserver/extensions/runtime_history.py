"""Bounded activation provenance from an already-owned SQLServer snapshot."""

import json

from branespace.data_layer.sqlserver.database.statements import iter_rows, rows
from branespace.data_layer.sqlserver.substrate.events import _event
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_digest
from branespace.kernel.domain.substrate.events import require_non_empty

_QUERY = (
    "\nWITH plugin_events AS (\n    SELECT e.*,\n        (CASE "
    "[__core__].core_json_type(payload_json,N'$',N'runtime_artifact_revision') WHEN 0 THEN "
    "'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
    "'array' WHEN 5 THEN 'object' END) AS runtime_type,\n        CASE WHEN "
    "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'runtime_artifact_revision',N'1,"
    "2,3') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=71 THEN "
    "([__core__].core_json_scalar(payload_json,N'$',N'runtime_artifact_revision',N'1,2,3') "
    "COLLATE Latin1_General_100_BIN2_UTF8) END\n            AS runtime_revision,\n        "
    "(CASE [__core__].core_json_type(payload_json,N'$',N'manifest_digest') WHEN 0 THEN "
    "'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN "
    "'array' WHEN 5 THEN 'object' END) AS manifest_type,\n        CASE WHEN "
    "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'manifest_digest',N'1,2,3') "
    "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=71 THEN "
    "([__core__].core_json_scalar(payload_json,N'$',N'manifest_digest',N'1,2,3') COLLATE "
    "Latin1_General_100_BIN2_UTF8) END\n            AS manifest_digest,\n        (CASE "
    "[__core__].core_json_type(payload_json,N'$',N'provider_runtime_artifacts') WHEN 0 "
    "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 "
    "THEN 'array' WHEN 5 THEN 'object' END) AS artifacts_type,\n        (SELECT COUNT(*) "
    "FROM OPENJSON(payload_json,N'$.provider_runtime_artifacts'))\n            AS "
    "artifacts_count,\n        JSON_QUERY(payload_json,'$.provider_runtime_artifacts')\n     "
    "       AS artifacts,\n        1 AS unique_keys\n    FROM events e WHERE event_type IN "
    "(\n        SELECT value FROM (SELECT j.[value] AS value FROM OPENJSON(%(event_types)s) "
    "j) AS derived_0\n    ) AND source=%(source)s\n      AND (CASE "
    "[__core__].core_json_type(payload_json,N'$',N'plugin_id') WHEN 0 THEN 'null' WHEN 1 "
    "THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN 'boolean' WHEN 4 THEN 'array' WHEN 5 "
    "THEN 'object' END)='string'\n      AND (CASE WHEN "
    "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'plugin_id',N'1"
    ",2,3') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(plugin)s) THEN "
    "0 WHEN ([__core__].core_json_scalar(payload_json,N'$',N'plugin_id',N'1,2,3') COLLATE "
    "Latin1_General_100_BIN2_UTF8) IS NULL OR %(plugin)s IS NULL THEN NULL ELSE 1 "
    "END)=0\n), first_explicit_marker AS (\n    SELECT MIN(sequence) AS sequence FROM "
    "plugin_events WHERE artifacts_type IS NOT NULL\n), canonical_candidates AS (\n    "
    "SELECT p.*, CASE WHEN artifacts_type='array' THEN 0 ELSE 1 END AS evidence_priority\n  "
    "  FROM plugin_events p\n    WHERE unique_keys=1 AND runtime_type='string' AND "
    "(LEN((runtime_revision)+N'#')-1)=71\n      AND "
    "REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c')\n      AND "
    "manifest_type='string' AND (LEN((manifest_digest)+N'#')-1)=71\n      AND "
    "REGEXP_LIKE(manifest_digest,'^sha256:[0-9a-f]{64}$','c')\n      AND "
    "(manifest_digest<>%(manifest)s OR (%(scoped)s=1 AND artifacts_type='array' AND "
    "artifacts_count>0))\n      AND ((artifacts_type='array' AND (artifacts_count=0 OR "
    "%(scoped)s=1))\n           OR (artifacts_type IS NULL AND sequence < (SELECT sequence "
    "FROM first_explicit_marker)))\n), ranked_candidates AS (\n    SELECT p.* FROM "
    "canonical_candidates p\n    WHERE NOT EXISTS (\n        SELECT 1 FROM "
    "canonical_candidates earlier\n        WHERE earlier.runtime_revision=p.runtime_revision"
    "\n          AND (%(scoped)s=0 OR (earlier.artifacts IS NULL AND p.artifacts IS NULL)\n  "
    "             OR (CASE WHEN CONVERT(varbinary(max),earlier.artifacts)=CONVERT(varbinary"
    "(max),p.artifacts) THEN 0 WHEN earlier.artifacts IS NULL OR p.artifacts IS NULL THEN "
    "NULL ELSE 1 END)=0)\n          AND (earlier.evidence_priority<p.evidence_priority\n     "
    "          OR (earlier.evidence_priority=p.evidence_priority AND "
    "earlier.sequence<p.sequence))\n    )\n), malformed_witness AS (\n    SELECT p.* FROM "
    "plugin_events p\n    WHERE unique_keys<>1\n       OR (artifacts_type IS NULL AND "
    "sequence >= (SELECT sequence FROM first_explicit_marker))\n       OR runtime_type NOT "
    "IN ('string','null')\n       OR (runtime_type='string' AND (runtime_revision IS NULL "
    "OR (LEN((runtime_revision)+N'#')-1)<>71\n           OR NOT "
    "REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c')))\n       OR "
    "(runtime_type='string' AND (LEN((runtime_revision)+N'#')-1)=71\n           AND "
    "REGEXP_LIKE(runtime_revision,'^sha256:[0-9a-f]{64}$','c') AND (\n             "
    "manifest_type IS NULL OR manifest_type<>'string' OR manifest_digest IS NULL\n          "
    "   OR (LEN((manifest_digest)+N'#')-1)<>71\n             OR NOT "
    "REGEXP_LIKE(manifest_digest,'^sha256:[0-9a-f]{64}$','c')\n             OR "
    "(artifacts_type IS NOT NULL AND artifacts_type<>'array')\n             OR "
    "(manifest_digest=%(manifest)s AND (artifacts_type IS NULL\n                 OR "
    "(artifacts_type='array' AND artifacts_count=0\n                     AND (%(fallback)s "
    "IS NULL OR runtime_revision<>%(fallback)s))))\n           ))\n    ORDER BY sequence "
    "OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY\n), bounded_results AS (\n    SELECT "
    "sequence,id,event_type,actor_id,source,payload_json,created_at\n    FROM "
    "ranked_candidates ORDER BY sequence OFFSET 0 ROWS FETCH NEXT %(maximum)s ROWS "
    "ONLY\n)\nSELECT sequence,id,event_type,actor_id,source,payload_json,created_at,1 AS "
    "malformed\nFROM malformed_witness\nUNION ALL\nSELECT "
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

    class ObjectPairs(list):
        pass

    binds = {"kind" + str(i): value for i, value in enumerate(event_types)}
    for record in iter_rows(
        connection,
        "SELECT * FROM events WHERE event_type IN ("
        + ",".join("%(" + key + ")s" for key in binds)
        + ") AND source=%(source)s ORDER BY sequence",
        binds | {"source": event_source},
    ):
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
