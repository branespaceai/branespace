"""Bounded canonical settings endpoints for a retained projection Job."""

from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.extensions.settings import MySQLPluginSettingsStore
from branespace.data_layer.mysql.substrate.events import _event
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsSnapshot,
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_revision,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    JobState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def read_source_settings_at_job(connection, *, transactions, job, source_plugin_id):
    """Decode only the two endpoints; never turn historical evidence into authority."""
    try:
        transactions.require_readable(connection)
    except TransactionScopeError:
        raise ValueError("source settings require a coherent snapshot") from None
    if type(job) is not Job:
        raise ValueError("projection settings evidence is unavailable")
    plugin_id = validate_plugin_settings_plugin_id(source_plugin_id)
    rows = native_rows(
        connection,
        (
            "SELECT sequence,id,event_type,actor_id,source,payload_json,created_at\nFROM "
            "events WHERE ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.job_id')) "
            "COLLATE utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
            "'number' WHEN 'DECIMAL' THEN 'number' ELSE "
            "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.job_id')) COLLATE "
            "utf8mb4_0900_bin)) END)='string' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.job_id')) COLLATE utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = "
            "%(job_id)s)\nAND event_type=%(event_type)s ORDER BY sequence LIMIT 2"
        ),
        {"job_id": job.id, "event_type": JOB_CREATED_EVENT_TYPE},
    )
    if len(rows) != 1:
        raise ValueError("projection Job creation evidence is unavailable")
    event = _event(rows[0])
    if event.source != RUNTIME_EVENT_SOURCE or event.payload != {
        "job_id": job.id,
        "job_type": job.job_type,
        "state": JobState.QUEUED.value,
        "payload": job.payload,
    }:
        raise ValueError("projection Job creation evidence differs")
    rows = native_rows(
        connection,
        (
            "WITH endpoints(slot,sequence) AS (\n    SELECT 'historical',(SELECT "
            "MAX(sequence) FROM events WHERE event_type=%(event_type)s\n        AND "
            "STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.plugin_id')) "
            "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
            "n, '$.plugin_id')) COLLATE utf8mb4_0900_bin) END),%(plugin_id)s)=0\n        "
            "AND sequence<=%(job_sequence)s) FROM dual\n    UNION ALL\n    SELECT "
            "'current',(SELECT MAX(sequence) FROM events WHERE event_type=%(event_type)s\n  "
            "      AND STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
            "'$.plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.plugin_id')) COLLATE "
            "utf8mb4_0900_bin) END),%(plugin_id)s)=0) FROM dual\n)\nSELECT "
            "endpoints.slot,events.*,(\n    SELECT id FROM events preceding WHERE "
            "preceding.event_type=%(event_type)s\n        AND STRCMP((CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(preceding.payload_json, '$.plugin_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(preceding.payload_j"
            "son, '$.plugin_id')) COLLATE utf8mb4_0900_bin) END),%(plugin_id)s)=0\n        "
            "AND preceding.sequence<events.sequence\n        ORDER BY preceding.sequence "
            "DESC LIMIT 1\n) AS preceding_revision\nFROM endpoints LEFT JOIN events ON "
            "events.sequence=endpoints.sequence"
        ),
        {
            "event_type": PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            "plugin_id": plugin_id,
            "job_sequence": event.sequence,
        },
    )
    endpoints = {row["slot"]: _settings_endpoint(row, plugin_id) for row in rows}
    current = endpoints["current"]
    projection = MySQLPluginSettingsStore(connection, transactions).get(plugin_id=plugin_id)
    if (current is None) != (projection is None) or (
        current is not None
        and any(
            getattr(current, field) != getattr(projection, field)
            for field in ("plugin_id", "plugin_version", "manifest_digest", "revision", "settings")
        )
    ):
        raise ValueError("source settings projection differs from canonical evidence")
    return (endpoints["historical"], current)


def _settings_endpoint(row, plugin_id):
    if row["sequence"] is None:
        return None
    event = _event(row)
    payload = event.payload
    if (
        event.source != PLUGIN_SETTINGS_EVENT_SOURCE
        or set(payload)
        != {"plugin_id", "plugin_version", "manifest_digest", "previous_revision", "settings"}
        or payload["plugin_id"] != plugin_id
        or (
            validate_plugin_settings_revision(payload["previous_revision"])
            != row["preceding_revision"]
        )
    ):
        raise ValueError("source settings event is invalid")
    return PluginSettingsSnapshot(
        plugin_id=plugin_id,
        plugin_version=payload["plugin_version"],
        manifest_digest=payload["manifest_digest"],
        revision=event.id,
        settings=payload["settings"],
        created_at=event.created_at,
        updated_at=event.created_at,
    )
