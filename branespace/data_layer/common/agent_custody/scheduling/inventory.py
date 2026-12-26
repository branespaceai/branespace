"""Closed candidate selectors preserve canonical/projection union before limits."""

from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    ScheduleConflict,
    identity,
)


def inventory_columns(kind, key, order_key):
    fields = (
        (key, order_key, "state", "definition_id", "turn_id")
        if kind == "occurrence"
        else (key, order_key, "state")
    )
    columns = ", ".join(
        f"record_id AS {field}"
        if field == key
        else f"ordering AS {field}"
        if field == order_key
        else field
        for field in fields
    )
    return fields, columns


def schedule_rows(store, *, predicate, args, limit):
    return tuple(
        store._inventory(
            kind="schedule",
            key="schedule_id",
            table="scheduled_tasks",
            order_key="next_at",
            predicate=predicate,
            args=args,
            limit=limit,
        )
    )


def occurrence_rows(store, where, args, *, active, limit):
    return store._inventory(
        kind="occurrence",
        key="occurrence_id",
        table="scheduled_occurrences",
        order_key="due_at",
        predicate=" AND ".join(where) or "1 = 1",
        args=args,
        limit=None if active else limit,
        descending=True,
    )


def schedule_ids(reader, request):
    placeholder = (
        "?"
        if reader.engine == "sqlite"
        else "%s"
        if reader.engine == "postgresql"
        else reader.bind("due_at")
    )
    args = (
        (() if request.due_at is None else (request.due_at,))
        if reader.engine in ("sqlite", "postgresql")
        else ({} if request.due_at is None else {"due_at": request.due_at})
    )
    rows = schedule_rows(
        reader.store,
        predicate="state != 'deleted'"
        if request.due_at is None
        else "state='active' AND next_at<=" + placeholder,
        args=args,
        limit=MAX_SCHEDULES + 1,
    )
    if len(rows) > MAX_SCHEDULES:
        raise ScheduleConflict("Schedule inventory exceeds its bound.")
    return tuple(identity(row["identity"]) for row in rows)


def occurrence_ids(reader, parents, limit):
    if not parents or limit == 0:
        return {identity: () for identity in parents}
    values = {"s" + str(index): identity for index, identity in enumerate(parents)}
    bindings = ",".join(reader.bind(name) for name in values)
    if reader.engine == "sqlite":
        schedule = "json_extract(e.payload_json,'$.schedule_id')"
        ordering = "ordering DESC NULLS FIRST,item_id"
    elif reader.engine == "postgresql":
        schedule = "(e.payload_json::jsonb->>'schedule_id') COLLATE \"C\""
        ordering = 'ordering DESC NULLS FIRST,item_id COLLATE "C"'
    elif reader.engine == "mysql":
        schedule = (
            "JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.schedule_id')) COLLATE utf8mb4_0900_bin"
        )
        ordering = "ordering IS NOT NULL,ordering DESC,item_id COLLATE utf8mb4_0900_bin"
    elif reader.engine == "oracle":
        schedule = "JSON_VALUE(e.payload_json,'$.schedule_id' RETURNING VARCHAR2(36) NULL ON ERROR)"
        ordering = "ordering DESC NULLS FIRST,item_id COLLATE BINARY NULLS FIRST"
    else:
        schedule = "JSON_VALUE(e.payload_json,'$.schedule_id') COLLATE Latin1_General_100_BIN2_UTF8"
        ordering = "ordering DESC,item_id COLLATE Latin1_General_100_BIN2_UTF8"
    definitions, events = reader.table("scheduled_task_definitions"), reader.table("events")
    heads, occurrences = (
        reader.table("scheduled_current_events"),
        reader.table("scheduled_occurrences"),
    )
    if reader.engine in ("mysql", "oracle", "sqlserver"):
        # These native inventories admit malformed canonical IDs independently
        # of the parent predicate. Do not lose that failure witness in the join.
        anomalies = reader.read(
            f"SELECT record_key FROM {heads} WHERE kind='occurrence' "
            "AND record_id IS NULL ORDER BY record_key",
            {},
            limit=1,
        )
        if anomalies:
            raise ScheduleConflict("Occurrence inventory is inconsistent.")
    sql = f"""WITH definitions AS (
        SELECT definition_id,schedule_id FROM {definitions} WHERE schedule_id IN ({bindings})
        UNION SELECT e.id AS definition_id,{schedule} AS schedule_id FROM {events} e
        WHERE e.event_type='kernel.scheduling.definition' AND {schedule} IN ({bindings})
    ), states AS (
        SELECT record_id AS item_id,definition_id,ordering FROM {heads} WHERE kind='occurrence'
        UNION SELECT occurrence_id AS item_id,definition_id,due_at AS ordering FROM {occurrences}
    ), candidates AS (
        SELECT d.schedule_id,s.item_id,MIN(s.ordering) AS ordering FROM states s
        JOIN definitions d ON d.definition_id=s.definition_id GROUP BY d.schedule_id,s.item_id
    ), ranked AS (
        SELECT schedule_id,item_id,ROW_NUMBER() OVER(PARTITION BY schedule_id ORDER BY {ordering}) AS ordinal
        FROM candidates
    ) SELECT schedule_id,item_id,ordinal FROM ranked WHERE ordinal<={limit} ORDER BY schedule_id,ordinal"""
    result = {identity: [] for identity in parents}
    for row in reader.read(sql, values, limit=len(parents) * limit):
        if row["schedule_id"] not in result:
            raise ScheduleConflict("Unrequested schedule occurrence parent.")
        result[row["schedule_id"]].append(identity(row["item_id"]))
    return {key: tuple(items) for key, items in result.items()}
