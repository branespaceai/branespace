"""Bounded native facts for one exact host projection operation."""

from branespace.data_layer.common.relevance.current.abandonment import (
    decode_promotion_parts,
    promotion_query_parts,
)
from branespace.data_layer.sqlite.extensions.runtime.store import job_from_row
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    current_grant_query_parts,
    decode_current_grant_records,
)
from branespace.data_layer.sqlite.relevance.projections._records import (
    COLUMN_NAMES,
    record_from_row,
)
from branespace.data_layer.sqlite.relevance.projections.abandonments import (
    abandonment_from_rows,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantRecord

JOB_COLUMNS = ("id", "job_type", "state", "payload_json", "created_at", "updated_at")
GRANT_KEY = (
    "caller_plugin_id",
    "capability_name",
    "risk_class",
    "authority_scope_schema_id",
    "authority_scope_digest",
)
GRANT_COLUMNS = (
    *GRANT_KEY,
    "authority_scope_json",
    "status",
    "granted_by",
    "granted_at",
    "revoked_by",
    "revoked_at",
)
EVENT_COLUMNS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
ABANDONMENT_COLUMNS = (
    "event_id",
    "request_digest",
    "provider_receipt_digest",
    "provider_runtime_artifact_digest",
)


def query_parts(request, *, known_grant_head=None):
    record = request.record
    parameters = {
        "operation_job": record.job_id,
        **{
            "operation_" + name: record.authorization.payload[name]
            for name in ("source_authority_id", "source_corpus_id", "source_plugin_id")
        },
    }
    ctes = [
        "operation_frozen AS (SELECT * FROM relevance_host_projection_coordination c "
        "WHERE source_authority_id=:operation_source_authority_id "
        "AND source_corpus_id=:operation_source_corpus_id "
        "AND json_extract(authorization_json,'$.source_plugin_id')=:operation_source_plugin_id "
        "AND lifecycle_state='outcome_unknown' AND NOT EXISTS (SELECT 1 "
        "FROM relevance_host_projection_abandonments a WHERE a.job_id=c.job_id) "
        "ORDER BY job_id LIMIT 2)",
    ]
    keys = [
        "SELECT 'operation_durable' AS record_role,:operation_job AS record_key,"
        "NULL AS record_position",
        "SELECT 'operation_frozen',job_id,NULL FROM operation_frozen",
        "SELECT 'operation_job',:operation_job,NULL",
    ]
    columns = [
        *("operation_durable." + name + " AS operation_durable_" + name for name in COLUMN_NAMES),
        *("operation_frozen." + name + " AS operation_frozen_" + name for name in COLUMN_NAMES),
        *("operation_job." + name + " AS operation_job_" + name for name in JOB_COLUMNS),
    ]
    joins = [
        "LEFT JOIN relevance_host_projection_coordination operation_durable "
        "ON k.record_role='operation_durable' AND operation_durable.job_id=k.record_key",
        "LEFT JOIN operation_frozen ON k.record_role='operation_frozen' "
        "AND operation_frozen.job_id=k.record_key",
        "LEFT JOIN jobs operation_job ON k.record_role='operation_job' "
        "AND operation_job.id=k.record_key",
    ]
    if request.grant is not None:
        grant_parts = current_grant_query_parts(request.grant, known_head=known_grant_head)
        for destination, part in zip((ctes, keys, columns, joins), grant_parts[:4], strict=True):
            destination.extend(part)
        parameters.update(grant_parts[4])
    if request.mode == "abandon_generation":
        keys.append("SELECT 'operation_abandoned',:operation_job,NULL")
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
        joins.extend(
            (
                "LEFT JOIN relevance_host_projection_abandonments operation_abandoned "
                "ON k.record_role='operation_abandoned' AND operation_abandoned.job_id=k.record_key",
                "LEFT JOIN events operation_abandonment_event ON k.record_role='operation_abandoned' "
                "AND operation_abandonment_event.id=operation_abandoned.event_id",
                "LEFT JOIN events operation_automatic_claim ON k.record_role='operation_abandoned' "
                "AND operation_automatic_claim.id="
                "json_extract(operation_abandonment_event.payload_json,'$.automatic_recovery_claim_id')",
            )
        )
        promotion_columns, promotion_joins = promotion_query_parts(
            "sqlite", COLUMN_NAMES, EVENT_COLUMNS
        )
        columns.extend(promotion_columns)
        joins.extend(promotion_joins)
    return ctes, keys, columns, joins, parameters


def decode_records(records, request, *, retained_grant=None):
    groups = {name: [] for name in ("durable", "frozen", "job", "grant", "abandoned")}
    for row in records:
        role = row["record_role"].removeprefix("operation_")
        if role not in groups:
            raise ValueError("Projection operation facts have an unexpected role.")
        groups[role].append(row)

    def one(role, names):
        rows = groups[role]
        if len(rows) != 1:
            raise ValueError("Projection operation facts are missing or ambiguous.")
        return {name: rows[0]["operation_" + role + "_" + name] for name in names}

    durable = one("durable", COLUMN_NAMES)
    job = one("job", JOB_COLUMNS)
    if len(groups["frozen"]) > 1:
        raise ValueError("Source has ambiguous durable relevance projection coordination.")
    frozen = one("frozen", COLUMN_NAMES) if groups["frozen"] else None
    grant = grant_revision = abandoned = None
    if retained_grant is not None:
        if (
            request.grant is None
            or groups["grant"]
            or type(retained_grant) is not tuple
            or len(retained_grant) != 2
            or type(retained_grant[0]) is not ScopedPermissionGrantRecord
            or any(
                getattr(retained_grant[0], key) != getattr(request.grant, key) for key in GRANT_KEY
            )
            or type(retained_grant[1]) is not int
            or retained_grant[1] < 1
        ):
            raise ValueError("Retained grant evidence belongs to another exact selector.")
        grant, grant_revision = retained_grant
    elif request.grant is not None:
        grant, grant_revision = decode_current_grant_records(groups["grant"], request.grant)
    elif groups["grant"]:
        raise ValueError("Recovery cannot acquire a maintenance grant.")
    if request.mode == "abandon_generation":
        row = one("abandoned", ABANDONMENT_COLUMNS)
        event_row = {
            name: groups["abandoned"][0]["operation_abandonment_event_" + name]
            for name in EVENT_COLUMNS
        }
        event = None if event_row["id"] is None else event_from_row(event_row)
        claim_row = {
            name: groups["abandoned"][0]["operation_automatic_claim_" + name]
            for name in EVENT_COLUMNS
        }
        claim = None if claim_row["id"] is None else event_from_row(claim_row)
        promotion = decode_promotion_parts(
            groups["abandoned"][0], COLUMN_NAMES, EVENT_COLUMNS, record_from_row, event_from_row
        )
        abandoned = abandonment_from_rows(
            row if row["event_id"] is not None else None, event, request.record, claim, promotion
        )
    elif groups["abandoned"]:
        raise ValueError("Ordinary operation cannot acquire retirement evidence.")
    return dict(
        durable=None if durable["job_id"] is None else record_from_row(durable),
        frozen=None if frozen is None else record_from_row(frozen),
        job=None if job["id"] is None else job_from_row(job),
        grant=grant,
        grant_revision=grant_revision,
        abandoned=abandoned,
    )
