"""Bounded canonical settings endpoints for a retained projection Job."""

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.extensions.settings import PostgreSQLPluginSettingsStore
from branespace.data_layer.postgresql.substrate.events import _event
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
    if connection.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("source settings evidence requires a coherent snapshot")
    try:
        transactions.require_writable(connection)
    except TransactionScopeError:
        isolation = connection.execute("SHOW transaction_isolation").fetchone()
        if isolation["transaction_isolation"] not in ("repeatable read", "serializable"):
            raise ValueError("source settings evidence requires a coherent snapshot") from None
    if type(job) is not Job:
        raise ValueError("projection settings evidence is unavailable")
    plugin_id = validate_plugin_settings_plugin_id(source_plugin_id)
    rows = connection.execute(
        """
        SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
        FROM events WHERE jsonb_typeof(payload_json::jsonb->'job_id') = 'string'
          AND (payload_json::jsonb->>'job_id') COLLATE "C" = %s
          AND event_type = %s ORDER BY sequence LIMIT 2
        """,
        (job.id, JOB_CREATED_EVENT_TYPE),
    ).fetchall()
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
    rows = connection.execute(
        """
        WITH endpoints(slot, sequence) AS (
            SELECT 'historical', (
                SELECT sequence FROM events WHERE event_type = %(event_type)s
                  AND jsonb_typeof(payload_json::jsonb->'plugin_id') = 'string'
                  AND (payload_json::jsonb->>'plugin_id') COLLATE "C" = %(plugin_id)s
                  AND sequence <= %(job_sequence)s ORDER BY sequence DESC LIMIT 1
            )
            UNION ALL
            SELECT 'current', (
                SELECT sequence FROM events WHERE event_type = %(event_type)s
                  AND jsonb_typeof(payload_json::jsonb->'plugin_id') = 'string'
                  AND (payload_json::jsonb->>'plugin_id') COLLATE "C" = %(plugin_id)s
                ORDER BY sequence DESC LIMIT 1
            )
        )
        SELECT endpoints.slot, events.*, (
            SELECT id FROM events AS preceding
            WHERE preceding.event_type = %(event_type)s
              AND jsonb_typeof(preceding.payload_json::jsonb->'plugin_id') = 'string'
              AND (preceding.payload_json::jsonb->>'plugin_id') COLLATE "C" = %(plugin_id)s
              AND preceding.sequence < events.sequence
            ORDER BY preceding.sequence DESC LIMIT 1
        ) AS preceding_revision
        FROM endpoints LEFT JOIN events ON events.sequence = endpoints.sequence
        """,
        {
            "event_type": PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            "plugin_id": plugin_id,
            "job_sequence": event.sequence,
        },
    ).fetchall()
    endpoints = {row["slot"]: _settings_endpoint(row, plugin_id) for row in rows}
    current = endpoints["current"]
    projection = PostgreSQLPluginSettingsStore(connection, transactions).get(plugin_id=plugin_id)
    if (current is None) != (projection is None) or (
        current is not None
        and any(
            getattr(current, field) != getattr(projection, field)
            for field in ("plugin_id", "plugin_version", "manifest_digest", "revision", "settings")
        )
    ):
        raise ValueError("source settings projection differs from canonical evidence")
    return endpoints["historical"], current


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
        or validate_plugin_settings_revision(payload["previous_revision"])
        != row["preceding_revision"]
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
