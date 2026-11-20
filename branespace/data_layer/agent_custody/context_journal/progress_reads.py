"""One fixed read of progress ownership and status; original validators still decide."""

from importlib import import_module
from sys import modules as loaded_modules

from branespace.data_layer.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.agent_custody.graph_sets.read import _rows
from branespace.data_layer.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.transactions.observations import native_readers_match
from branespace.data_layer.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    ResourceAuthorityError,
    ResourceOwnership,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_OPERATION_BRANE,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_OPERATION_STATUS,
)

_MAXIMUM_ROWS = 256
_OWNERSHIP_FIELDS = tuple(ResourceOwnership.__dataclass_fields__)
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def _eligible(session, dialect, observation, implementations):
    module = loaded_modules.get(type(session).__module__)
    adapter = getattr(module, "_CONTEXT_GRAPH", None)
    if (type(adapter) is not ContextGraphAdapter or adapter.dialect != dialect
            or observation.history.transition_event_id is not None
            or not command_implementations_current(_IMPLEMENTATIONS)
            or not command_implementations_current(implementations)):
        return None
    owners = (session.personal_turns, session.turns, session.local_identity, session.history,
              session.ownership, session.branes, session.events, session.function_tool_turns)
    if (not native_readers_match(owners, adapter.readers, session._connection)
            or any(getattr(module, name) is not original for module, name, original in adapter.functions)
            or any(getattr(owner, "_transactions", session.transactions) is not session.transactions
                   for owner in owners)
            or session.ownership._local_identity is not session.local_identity):
        return None
    return adapter


def read_progress_events(session, command, observation, *, dialect, implementations, publication=False):
    """Read fresh rows in this serialized writer, or retain every supplied reader.

    Overflow or restored-history evidence uses the ordinary unbounded path.
    No read is retained and this helper cannot acknowledge any mutation.
    """
    adapter = _eligible(session, dialect, observation, implementations)
    if adapter is None:
        return NotImplemented
    session.ownership.require_private_scope(command.principal)
    operation_id = command.operation_id if publication else command.progress.operation_id
    parts = _parts(command, dialect, adapter.ownership._FACT_COLUMNS, operation_id, publication=publication)
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=_MAXIMUM_ROWS)
    rows = _rows(session._connection, sql, parameters, dialect)
    if len(rows) > _MAXIMUM_ROWS:
        return NotImplemented
    flags = tuple(row for row in rows if row["record_role"] == "progress_exclusions")
    if len(flags) != 1 or flags[0]["progress_excluded"] != 0:
        return NotImplemented
    for ordinal, resource_id, kind in (
        (0, command.conversation_id, "core.conversation"),
        (1, operation_id, CONTEXT_OPERATION_BRANE),
    ):
        records = sorted((row for row in rows if row["record_role"] == f"progress_owned_{ordinal}"),
                         key=lambda row: row["record_position"])
        if not records:
            raise ResourceAuthorityError("Context resource is unavailable.")
        ownership = ResourceOwnership(**{name: records[0][f"owned{ordinal}_{name}"]
                                         for name in _OWNERSHIP_FIELDS})
        if ownership.resource_id != resource_id:
            raise ResourceAuthorityError("Context ownership differs from its selector.")
        names = tuple(f"{alias}_{name}" for alias, fields in adapter.ownership._FACT_COLUMNS.items()
                      for name in fields) + ("candidate_count", "candidate_id")
        resource = session.ownership._require_ownership_records(ownership, tuple(
            {name: row[f"owned{ordinal}_{name}"] for name in names} for row in records
        ) if records[0][f"owned{ordinal}_n_id"] is not None else ())
        if resource.brane_type != kind:
            raise ResourceAuthorityError("Private resource has a different brane type.")
    events = sorted((row for row in rows if row["record_role"] == "progress_status"),
                    key=lambda row: row["record_position"])
    return tuple(adapter.ownership._event({name: row["progress_event_" + name] for name in _EVENT_FIELDS})
                 for row in events)


def _parts(command, dialect, columns, operation_id, *, publication):
    def table(name):
        return f"[__core__].[{name}]" if dialect == "sqlserver" else name
    def bind(name):
        return ":" + name if dialect in {"sqlite", "oracle"} else f"%({name})s"
    def bounded(sql, count):
        return (sql.replace("SELECT ", f"SELECT TOP ({count}) ", 1) if dialect == "sqlserver"
                else sql + (f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}"))
    parts = []
    for ordinal, resource_id in enumerate((command.conversation_id, operation_id)):
        prefix = f"owned{ordinal}"
        candidate = bounded(f"SELECT r.id FROM {table('relation_participants')} p "
            + ("CROSS JOIN" if dialect == "sqlite" else "JOIN") + f" {table('relations')} r ON r.id=p.relation_id "
            "WHERE p.target_type='brane' AND p.role='resource' "
            f"AND p.target_id={bind(prefix + '_id')} AND r.relation_type={bind(prefix + '_kind')}", 2)
        fields = [f"o.{name} AS {prefix}_{name}" for name in _OWNERSHIP_FIELDS]
        fields += [f"{alias}.{name} AS {prefix}_{alias}_{name}" for alias, names in columns.items() for name in names]
        fields += [f"(SELECT COUNT(*) FROM {prefix}_candidates) AS {prefix}_candidate_count",
                   f"(SELECT MIN(id) FROM {prefix}_candidates) AS {prefix}_candidate_id"]
        graph = bounded("SELECT " + ",".join(fields) + f" FROM {table('resource_ownerships')} o "
            f"LEFT JOIN {table('branes')} n ON n.id=o.resource_id "
            f"LEFT JOIN {table('events')} c ON c.id=n.source_event_id "
            f"LEFT JOIN {table('relations')} r ON r.id=o.ownership_relation_id "
            f"LEFT JOIN {table('events')} e ON e.id=o.source_event_id "
            f"LEFT JOIN {table('relation_participants')} p ON p.relation_id=r.id "
            f"WHERE o.resource_id={bind(prefix + '_id')} AND o.principal_id={bind(prefix + '_principal')} "
            f"AND o.private_space_id={bind(prefix + '_space')} ORDER BY p.position", 4)
        names = tuple(f"{prefix}_{name}" for name in _OWNERSHIP_FIELDS)
        names += tuple(f"{prefix}_{alias}_{name}" for alias, names in columns.items() for name in names)
        names += (prefix + "_candidate_count", prefix + "_candidate_id")
        parts.append((
            [f"{prefix}_candidates AS ({candidate})", f"{prefix}_graph AS ({graph})"],
            [f"SELECT 'progress_owned_{ordinal}' AS record_role,{prefix}_resource_id AS record_key,"
             f"COALESCE({prefix}_p_position,0) AS record_position FROM {prefix}_graph"],
            [f"{prefix}.{name} AS {name}" for name in names],
            [f"LEFT JOIN {prefix}_graph {prefix} ON k.record_role='progress_owned_{ordinal}' "
             f"AND {prefix}.{prefix}_resource_id=k.record_key "
             f"AND COALESCE({prefix}.{prefix}_p_position,0)=k.record_position"],
            {prefix + "_id": resource_id, prefix + "_principal": command.principal.principal_id,
             prefix + "_space": command.principal.private_space_id, prefix + "_kind": RESOURCE_OWNERSHIP_RELATION_TYPE},
        ))
    if dialect == "sqlite":
        matching = ("json_type(payload_json,'$.operation_id')='text' AND "
                    "json_extract(payload_json,'$.operation_id')=:operation_id")
    elif dialect == "postgresql":
        matching = ("jsonb_typeof(payload_json::jsonb->'operation_id')='string' AND "
                    "(payload_json::jsonb->>'operation_id') COLLATE \"C\"=%(operation_id)s")
    else:
        events = import_module(f"branespace.data_layer.{dialect}.substrate.events")
        matching = (events._correlation("operation_id", operation_id) if dialect == "oracle"
                    else events._correlation("operation_id"))
    kinds = {"progress_status_kind": CONTEXT_OPERATION_STATUS}
    if publication:
        kinds["progress_start_kind"] = CONTEXT_OPERATION_STARTED
    parts.append((
        [f"progress_status AS (SELECT id,sequence FROM {table('events')} "
         f"WHERE event_type IN ({','.join(bind(name) for name in kinds)}) AND {matching})"],
        ["SELECT 'progress_status' AS record_role,id AS record_key,sequence AS record_position FROM progress_status"],
        [f"progress_event.{name} AS progress_event_{name}" for name in _EVENT_FIELDS],
        [f"LEFT JOIN {table('events')} progress_event ON k.record_role='progress_status' "
         "AND progress_event.id=k.record_key"],
        {"operation_id": operation_id, **kinds},
    ))
    parts.append(([], ["SELECT 'progress_exclusions' AS record_role,'1' AS record_key,0 AS record_position"
                      + (" FROM dual" if dialect == "oracle" else "")],
        [f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
         f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('progress_exclusion_kind')}) "
         "THEN 1 ELSE 0 END AS progress_excluded"], [], {"progress_exclusion_kind": RESTORED_DELETION_EVENT}))
    return tuple(parts)


_IMPLEMENTATIONS = capture_command_implementations(globals())
