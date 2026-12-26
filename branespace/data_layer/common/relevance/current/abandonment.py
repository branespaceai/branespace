"""Bounded canonical promotion evidence for automatic retirement reads only."""

from branespace.data_layer.common.relevance.commands.automatic_recovery import _completed, _job_join

EVENT_COLUMNS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
ABANDONMENT_COLUMNS = (
    "event_id",
    "request_digest",
    "provider_receipt_digest",
    "provider_runtime_artifact_digest",
)


def extend_abandonment_columns(columns: list[str]) -> None:
    columns.extend(
        "operation_abandoned." + name + " AS operation_abandoned_" + name
        for name in ABANDONMENT_COLUMNS
    )
    columns.extend(
        "operation_abandonment_event." + name + " AS operation_abandonment_event_" + name
        for name in EVENT_COLUMNS
    )
    columns.extend(
        "operation_automatic_claim." + name + " AS operation_automatic_claim_" + name
        for name in EVENT_COLUMNS
    )


def _json_string(dialect, expression, field):
    if dialect == "sqlite":
        return f"json_extract({expression},'$.{field}')"
    if dialect == "postgresql":
        return f"{expression}::jsonb->>'{field}'"
    if dialect == "mysql":
        return f"JSON_UNQUOTE(JSON_EXTRACT({expression},'$.{field}'))"
    if dialect == "oracle":
        return f"JSON_VALUE({expression},'$.{field}.stringOnly()' RETURNING VARCHAR2(512))"
    return f"[__core__].core_json_scalar({expression},N'$',N'{field}',N'1')"


def promotion_query_parts(dialect, coordination_columns, event_columns):
    prefix = "operation_ap"
    columns = [
        *(f"{prefix}.{name} AS {prefix}_record_{name}" for name in coordination_columns),
        *(f"{prefix}_event.{name} AS {prefix}_event_{name}" for name in event_columns),
        *(f"{prefix}_job.{name} AS {prefix}_job_{name}" for name in ("id", "job_type", "state")),
    ]
    predicate = (
        _job_join(dialect)
        .replace("e.payload_json", "terminal.payload_json")
        .replace("e.correlation_job_id", "terminal.correlation_job_id")
        .replace("c.job_id", prefix + ".job_id")
    )
    completed = _completed(dialect).replace("e.payload_json", "terminal.payload_json")
    events = (
        "events terminal INDEXED BY events_job_identity_idx"
        if dialect == "sqlite"
        else "events terminal"
    )
    columns.append(
        "(SELECT COUNT(*) FROM "
        + events
        + " WHERE "
        + predicate
        + " AND terminal.event_type='kernel.job.state_changed' AND terminal.source='kernel.runtime'"
        + " AND "
        + completed
        + ") AS "
        + prefix
        + "_terminal_count"
    )
    claim_epoch = _json_string(
        dialect, "operation_automatic_claim.payload_json", "promotion_event_id"
    )
    event_job = _json_string(dialect, prefix + "_event.payload_json", "job_id")
    joins = [
        f"LEFT JOIN events {prefix}_event ON k.record_role='operation_abandoned' "
        f"AND {prefix}_event.id={claim_epoch}",
        f"LEFT JOIN relevance_host_projection_coordination {prefix} ON k.record_role='operation_abandoned' "
        f"AND {prefix}.job_id={event_job}",
        f"LEFT JOIN jobs {prefix}_job ON k.record_role='operation_abandoned' "
        f"AND {prefix}_job.id={prefix}.job_id",
    ]
    return columns, joins


def decode_promotion_parts(row, coordination_columns, event_columns, record_decoder, event_decoder):
    prefix = "operation_ap"
    record = {name: row[prefix + "_record_" + name] for name in coordination_columns}
    event = {name: row[prefix + "_event_" + name] for name in event_columns}
    job = {name: row[prefix + "_job_" + name] for name in ("id", "job_type", "state")}
    count = row[prefix + "_terminal_count"]
    if record["job_id"] is None and event["id"] is None and job["id"] is None and count == 0:
        if any(value is not None for values in (record, event, job) for value in values.values()):
            raise ValueError("Absent automatic promotion contains conflicting evidence")
        return None
    return (
        None if event["id"] is None else event_decoder(event),
        None if record["job_id"] is None else record_decoder(record),
        None if job["id"] is None else job,
        count,
    )
