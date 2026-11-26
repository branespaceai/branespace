"""Canonical, source-wide automatic retirement allowance under the Core writer.

All five adapters serialize Core writers before yielding their transaction scope.
The read/append below therefore admits one claim per source promotion epoch without
a second mutable authority. Output is bounded and Job-event validation is keyed;
the source selector uses each adapter's existing access path, which is not indexed
by source on every engine.
"""

from importlib import import_module

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)

CLAIMED = "kernel.relevance.projection.automatic_recovery_claimed"
SOURCE = "kernel.relevance.projection_maintenance"
ACTOR = "kernel.relevance.projection_maintenance.automatic"
_SOURCE_FIELDS = ("source_authority_id", "source_corpus_id", "source_plugin_id")


def _events(store, dialect):
    module = import_module(
        f"branespace.data_layer.{dialect}.substrate.events"
        + (".store" if dialect == "sqlite" else "")
    )
    name = {
        "sqlite": "SQLite",
        "postgresql": "PostgreSQL",
        "mysql": "MySQL",
        "oracle": "Oracle",
        "sqlserver": "SQLServer",
    }[dialect] + "EventStore"
    return getattr(module, name)(store._connection, transactions=store._transactions)


def _read(store, dialect, sql, values):
    if dialect in {"sqlite", "postgresql"}:
        return tuple(dict(row) for row in store._connection.execute(sql, values).fetchall())
    native = import_module(f"branespace.data_layer.{dialect}.database.statements")
    return tuple(native.rows(store._connection, sql, values))


def _bounded(sql, dialect, limit):
    if dialect == "sqlserver":
        return sql.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
    return sql + (f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}")


def _source_predicate(dialect):
    def bind(key):
        return ":" + key if dialect in {"sqlite", "oracle"} else f"%({key})s"

    if dialect == "oracle":
        return (
            "c.source_coordinate_key=projection_source_coordinate("
            + ",".join(bind(key) for key in _SOURCE_FIELDS)
            + ") AND "
            + " AND ".join(f"DBMS_LOB.COMPARE(c.{key},{bind(key)})=0" for key in _SOURCE_FIELDS[:2])
            + " AND DBMS_LOB.COMPARE(JSON_VALUE(c.authorization_json, "
            "'$.source_plugin_id.stringOnly()' RETURNING CLOB),:source_plugin_id)=0"
        )
    if dialect == "sqlserver":
        return (
            "c.source_coordinate_key=[__core__].core_scoped_grant_coordinate("
            + ",".join(bind(key) for key in _SOURCE_FIELDS)
            + ",N'relevance.projection.source',N'v1') AND "
            + " AND ".join(
                f"CONVERT(varbinary(max),c.{key})=CONVERT(varbinary(max),{bind(key)})"
                for key in _SOURCE_FIELDS[:2]
            )
            + " AND CONVERT(varbinary(max),[__core__].core_json_scalar(c.authorization_json,"
            "N'$',N'source_plugin_id',N'1'))=CONVERT(varbinary(max),%(source_plugin_id)s)"
        )
    plugin = {
        "sqlite": "json_extract(c.authorization_json,'$.source_plugin_id')",
        "postgresql": "(c.authorization_json::jsonb->>'source_plugin_id') COLLATE \"C\"",
        "mysql": "JSON_UNQUOTE(JSON_EXTRACT(c.authorization_json,'$.source_plugin_id')) COLLATE utf8mb4_0900_bin",
    }[dialect]
    fields = (
        *((f"c.{key}", bind(key)) for key in _SOURCE_FIELDS[:2]),
        (plugin, bind("source_plugin_id")),
    )
    return " AND ".join(
        f"STRCMP({left},{right})=0" if dialect == "mysql" else f"{left}={right}"
        for left, right in fields
    )


def _job_join(dialect):
    if dialect == "sqlite":
        return (
            "json_extract(e.payload_json,'$.job_id')=c.job_id AND "
            "json_extract(e.payload_json,'$.job_id') IS NOT NULL"
        )
    if dialect == "postgresql":
        return (
            "(e.payload_json::jsonb->>'job_id') COLLATE \"C\"=c.job_id AND "
            "jsonb_typeof(e.payload_json::jsonb->'job_id')='string'"
        )
    if dialect == "mysql":
        return (
            "e.correlation_job_id=UNHEX(SHA2(c.job_id,256)) AND "
            "STRCMP(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.job_id')) "
            "COLLATE utf8mb4_0900_bin,c.job_id)=0"
        )
    if dialect == "sqlserver":
        return (
            "e.correlation_job_id=CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),c.job_id))) "
            "AND CONVERT(varbinary(max),[__core__].core_json_scalar(e.payload_json,N'$',N'job_id',N'1'))"
            "=CONVERT(varbinary(max),c.job_id)"
        )
    return (
        "(CASE WHEN e.payload_json IS JSON WITH UNIQUE KEYS THEN CASE WHEN "
        "JSON_EXISTS(e.payload_json,'$?(@.job_id.type() == \"string\")') THEN "
        "COALESCE(JSON_VALUE(e.payload_json,'$.job_id.stringOnly()' RETURNING VARCHAR2(512) NULL ON ERROR),'?') "
        "END ELSE '?' END)=c.job_id AND DBMS_LOB.COMPARE(JSON_VALUE(e.payload_json,"
        "'$.job_id.stringOnly()' RETURNING CLOB),c.job_id)=0"
    )


def _completed(dialect):
    return {
        "sqlite": "json_extract(e.payload_json,'$.to_state')='completed'",
        "postgresql": "e.payload_json::jsonb->>'to_state'='completed'",
        "mysql": (
            "STRCMP(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.to_state')) "
            "COLLATE utf8mb4_0900_bin,'completed')=0"
        ),
        "oracle": "JSON_VALUE(e.payload_json,'$.to_state.stringOnly()')='completed'",
        "sqlserver": "[__core__].core_json_scalar(e.payload_json,N'$',N'to_state',N'1')='completed'",
    }[dialect]


def _epoch(dialect):
    return {
        "sqlite": "json_extract(e.payload_json,'$.promotion_event_id')",
        "postgresql": "e.payload_json::jsonb->>'promotion_event_id'",
        "mysql": (
            "NULLIF(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.promotion_event_id')) "
            "COLLATE utf8mb4_0900_bin,'null')"
        ),
        "oracle": "JSON_VALUE(e.payload_json,'$.promotion_event_id.stringOnly()' RETURNING VARCHAR2(512))",
        "sqlserver": "[__core__].core_json_scalar(e.payload_json,N'$',N'promotion_event_id',N'1')",
    }[dialect]


def claim_queries(dialect):
    """Closed statements, also exposed for native query-plan conformance tests."""
    source = _source_predicate(dialect)
    base = " FROM relevance_host_projection_coordination c "
    bind = ":claim_type" if dialect in {"sqlite", "oracle"} else "%(claim_type)s"
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    events = "events e INDEXED BY events_job_identity_idx" if dialect == "sqlite" else "events e"
    hint = (
        "/*+ LEADING(c e) USE_NL(e) INDEX(e events_job_identity) */ " if dialect == "oracle" else ""
    )
    promotion = _bounded(
        "SELECT "
        + hint
        + "e.id,c.job_id"
        + base
        + join
        + " "
        + events
        + " ON "
        + _job_join(dialect)
        + " WHERE "
        + source
        + " AND c.promoted_at IS NOT NULL AND e.event_type='kernel.job.state_changed'"
        + " AND e.source='kernel.runtime' AND "
        + _completed(dialect)
        + " ORDER BY e.sequence DESC",
        dialect,
        2,
    )
    epoch_bind = (
        ":promotion_event_id" if dialect in {"sqlite", "oracle"} else "%(promotion_event_id)s"
    )
    job_bind = ":claim_job_id" if dialect in {"sqlite", "oracle"} else "%(claim_job_id)s"
    epoch = _epoch(dialect)
    claims = _bounded(
        "SELECT "
        + hint
        + "e.id,c.job_id"
        + base
        + join
        + " "
        + events
        + " ON "
        + _job_join(dialect)
        + " WHERE "
        + source
        + " AND e.event_type="
        + bind
        + f" AND (({epoch}={epoch_bind}) OR ({epoch} IS NULL AND {epoch_bind} IS NULL)"
        + f" OR c.job_id={job_bind}) ORDER BY e.sequence DESC",
        dialect,
        3,
    )
    return promotion, claims


def _claim_payload(record, promotion_event_id):
    return {
        "schema_version": 1,
        "job_id": record.job_id,
        "authorization_digest": record.authorization_digest,
        "operation_digest": record.inflight_operation.digest,
        "target_generation_digest": record.target_generation_digest,
        "promotion_event_id": promotion_event_id,
        **{key: record.authorization.payload[key] for key in _SOURCE_FIELDS},
    }


def require_automatic_recovery_claim(store, *, dialect, record, claim_id, include_promotion=False):
    """A receipt cannot borrow another generation's automatic allowance."""
    event = _events(store, dialect).get_event(claim_id)
    validate_claim(event, record, claim_id)
    proof = None
    if event.payload["promotion_event_id"] is not None:
        proof = _read_promotion(store, dialect, event.payload["promotion_event_id"], record)
        promotion = proof[0]
        if promotion.sequence >= event.sequence:
            raise ValueError("automatic index recovery predates its promotion proof")
    return (event, proof) if include_promotion else event


def validate_claim(event, record, claim_id):
    """Validate canonical claim evidence supplied by either ordinary or set reads."""
    if (
        event is None
        or record.inflight_operation is None
        or event.event_type != CLAIMED
        or event.id != claim_id
        or event.source != SOURCE
        or event.actor_id != ACTOR
        or set(event.payload) != set(_claim_payload(record, None))
        or event.payload != _claim_payload(record, event.payload.get("promotion_event_id"))
        or (
            event.payload["promotion_event_id"] is not None
            and type(event.payload["promotion_event_id"]) is not str
        )
    ):
        raise ValueError("automatic index recovery claim is unavailable")


def validate_abandonment_claim(event, record, claim, promotion_proof=None):
    claim_id = event.payload.get("automatic_recovery_claim_id")
    if claim_id is None:
        if claim is not None or event.actor_id == ACTOR:
            raise ValueError("automatic index retirement lacks its claim")
        return
    if event.actor_id != ACTOR:
        raise ValueError("automatic index retirement actor is unavailable")
    validate_claim(claim, record, claim_id)
    promotion_id = claim.payload["promotion_event_id"]
    if promotion_id is not None:
        if promotion_proof is None:
            raise ValueError("automatic retirement promotion proof is unavailable")
        validate_promotion(*promotion_proof, record, promotion_id)
        if promotion_proof[0].sequence >= claim.sequence:
            raise ValueError("automatic index recovery predates its promotion proof")
    elif promotion_proof is not None:
        raise ValueError("automatic retirement has unexpected promotion proof")
    if claim.sequence >= event.sequence:
        raise ValueError("automatic index retirement predates its claim")


def _require_promotion(store, dialect, event_id, record):
    return _read_promotion(store, dialect, event_id, record)[0]


def _read_promotion(store, dialect, event_id, record):
    event = _events(store, dialect).get_event(event_id)
    if event is None or type(event.payload.get("job_id")) is not str:
        raise ValueError("automatic recovery promotion event is unavailable")
    promoted = store.get(event.payload["job_id"])
    bind = ":job_id" if dialect in {"sqlite", "oracle"} else "%(job_id)s"
    values = {"job_id": event.payload["job_id"]}
    jobs = _read(store, dialect, "SELECT id,job_type,state FROM jobs WHERE id=" + bind, values)
    sql = _bounded(
        "SELECT e.id FROM relevance_host_projection_coordination c JOIN events e ON "
        + _job_join(dialect)
        + " WHERE c.job_id="
        + bind
        + " AND e.event_type='kernel.job.state_changed' AND e.source='kernel.runtime' AND "
        + _completed(dialect)
        + " ORDER BY e.sequence",
        dialect,
        2,
    )
    completed = _read(store, dialect, sql, values)
    if completed and completed[0]["id"] != event.id:
        raise ValueError("automatic recovery promotion has duplicate terminal events")
    proof = event, promoted, jobs[0] if len(jobs) == 1 else None, len(completed)
    validate_promotion(*proof, record, event_id)
    return proof


def validate_promotion(event, promoted, job, terminal_count, record, event_id):
    if (
        event is None
        or event.id != event_id
        or event.event_type != "kernel.job.state_changed"
        or event.source != "kernel.runtime"
        or set(event.payload) != {"job_id", "from_state", "to_state"}
        or event.payload["from_state"] != "running"
        or event.payload["to_state"] != "completed"
    ):
        raise ValueError("automatic recovery promotion event is unavailable")
    if (
        promoted is None
        or promoted.job_id != event.payload["job_id"]
        or promoted.promotion is None
        or promoted.promotion.promoted_at is None
        or any(
            promoted.authorization.payload[key] != record.authorization.payload[key]
            for key in _SOURCE_FIELDS
        )
    ):
        raise ValueError("automatic recovery promotion proof is unavailable")
    if job != {
        "id": promoted.job_id,
        "job_type": "relevance.projection.host_local.v1",
        "state": "completed",
    }:
        raise ValueError("automatic recovery promotion Job is not completed")
    if type(terminal_count) is not int or terminal_count != 1:
        raise ValueError("automatic recovery promotion has duplicate terminal events")


def claim_automatic_recovery(store, *, dialect, scope, record):
    """Return (proof, newly_claimed); existing proof permits only receipt lookup.

    None means another generation already consumed this source's allowance. The
    caller must commit the new claim before any provider retirement request.
    """
    store._transactions.require_active_for_connection(scope, connection=store._connection)
    if (
        record.lifecycle_state is not Lifecycle.OUTCOME_UNKNOWN
        or record.inflight_operation is None
        or store.get(record.job_id) != record
        or store.read_abandonment(record) is not None
    ):
        raise ValueError("automatic index recovery target changed")
    previous, available, promotion_id = _existing_claim(store, dialect, record)
    if previous is not None or not available:
        return previous, False
    return _events(store, dialect).append(
        event_type=CLAIMED,
        actor_id=ACTOR,
        source=SOURCE,
        payload=_claim_payload(record, promotion_id),
    ), True


def automatic_recovery_available(store, *, dialect, record):
    """A negative budget hint only; the admitted writer always checks again."""
    if record.lifecycle_state is not Lifecycle.OUTCOME_UNKNOWN or record.inflight_operation is None:
        return False
    return _existing_claim(store, dialect, record)[1]


def _existing_claim(store, dialect, record):
    values = {key: record.authorization.payload[key] for key in _SOURCE_FIELDS}
    promotion_sql, claims_sql = claim_queries(dialect)
    promotions = _read(store, dialect, promotion_sql, values)
    promotion_id = None if not promotions else promotions[0]["id"]
    if promotion_id is not None:
        _require_promotion(store, dialect, promotion_id, record)
        if len(promotions) > 1 and promotions[0]["job_id"] == promotions[1]["job_id"]:
            raise ValueError("automatic recovery promotion has duplicate terminal events")
    rows = _read(
        store,
        dialect,
        claims_sql,
        values
        | {
            "claim_type": CLAIMED,
            "promotion_event_id": promotion_id,
            "claim_job_id": record.job_id,
        },
    )
    claims = []
    for row in rows:
        claimed_record = record if row["job_id"] == record.job_id else store.get(row["job_id"])
        if claimed_record is None:
            raise ValueError("automatic recovery claim target is unavailable")
        claims.append(
            require_automatic_recovery_claim(
                store, dialect=dialect, record=claimed_record, claim_id=row["id"]
            )
        )
    current = [item for item in claims if item.payload["promotion_event_id"] == promotion_id]
    if len(current) > 1:
        raise ValueError("automatic recovery allowance has duplicate claims")
    if current:
        same_job = current[0].payload["job_id"] == record.job_id
        return (current[0] if same_job else None), same_job, promotion_id
    if any(item.payload["job_id"] == record.job_id for item in claims):
        raise ValueError("automatic recovery claim has another promotion epoch")
    return None, True, promotion_id
