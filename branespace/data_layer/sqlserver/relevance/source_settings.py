"""Bounded canonical settings endpoints for a retained projection Job."""

from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.extensions.settings import SQLServerPluginSettingsStore
from branespace.data_layer.sqlserver.substrate.events import _event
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
            "events WHERE ((CASE [__core__].core_json_type(payload_json,N'$',N'job_id') "
            "WHEN 0 THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
            "'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
            "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'job_id"
            "',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(job_id"
            ")s))\nAND event_type=%(event_type)s ORDER BY sequence OFFSET 0 ROWS FETCH NEXT "
            "2 ROWS ONLY"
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
            "MAX(sequence) FROM events WHERE event_type=%(event_type)s\n        AND (CASE "
            "WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'p"
            "lugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),"
            "%(plugin_id)s) THEN 0 WHEN ([__core__].core_json_scalar(payload_json,N'$',N'pl"
            "ugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(plugin_id)s "
            "IS NULL THEN NULL ELSE 1 END)=0\n        AND sequence<=%(job_sequence)s) \n    "
            "UNION ALL\n    SELECT 'current',(SELECT MAX(sequence) FROM events WHERE "
            "event_type=%(event_type)s\n        AND (CASE WHEN "
            "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'plugin"
            "_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(plu"
            "gin_id)s) THEN 0 WHEN ([__core__].core_json_scalar(payload_json,N'$',N'plugin_"
            "id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(plugin_id)s IS "
            "NULL THEN NULL ELSE 1 END)=0) \n)\nSELECT endpoints.slot,events.*,(\n    SELECT "
            "id FROM events preceding WHERE preceding.event_type=%(event_type)s\n        "
            "AND (CASE WHEN CONVERT(varbinary(max),([__core__].core_json_scalar(preceding.p"
            "ayload_json,N'$',N'plugin_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),%(plugin_id)s) THEN 0 "
            "WHEN ([__core__].core_json_scalar(preceding.payload_json,N'$',N'plugin_id',N'1"
            "') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(plugin_id)s IS NULL "
            "THEN NULL ELSE 1 END)=0\n        AND preceding.sequence<events.sequence\n       "
            " ORDER BY preceding.sequence DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY\n) AS "
            "preceding_revision\nFROM endpoints LEFT JOIN events ON "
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
    projection = SQLServerPluginSettingsStore(connection, transactions).get(plugin_id=plugin_id)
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
