"""One fixed read of progress ownership and status; original validators still decide."""

from importlib import import_module
from sys import modules as loaded_modules

from branespace.data_layer.common.agent_custody.context_currentness.graph import ContextGraphAdapter
from branespace.data_layer.common.agent_custody.context_journal import operation_link
from branespace.data_layer.common.agent_custody.graph_sets.read import _rows
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.fact_readers import (
    fixed_fact_program,
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import native_readers_match
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    LocalIdentityUnavailable,
    PrincipalScope,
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


def read_owned_status(session, principal, conversation_id, operation_id, *, dialect):
    """Use the public view's existing, admitted private read snapshot."""
    session.require_coherent_read()
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not None
        or type(principal) is not PrincipalScope
        or type(conversation_id) is not str
        or type(operation_id) is not str
    ):
        return NotImplemented
    if conversation_id == operation_id:
        raise ResourceAuthorityError("Context operation is unavailable.")
    cut = phase.read_checkpoint(None)
    events = read_progress_events(
        session,
        principal,
        conversation_id,
        operation_id,
        phase.observation,
        dialect=dialect,
        implementations=_IMPLEMENTATIONS,
    )
    phase.require_read_unchanged(None, cut)
    return events


def _eligible(session, dialect, history, implementations, *, selected_adapter=None):
    module = loaded_modules.get(type(session).__module__)
    adapter = (
        getattr(module, "_CONTEXT_GRAPH", None) if selected_adapter is None else selected_adapter
    )
    if (
        type(adapter) is not ContextGraphAdapter
        or adapter.dialect != dialect
        or history.transition_event_id is not None
        or not command_implementations_current(_IMPLEMENTATIONS)
        or not command_implementations_current(implementations)
    ):
        return None
    owners = (
        session.personal_turns,
        session.turns,
        session.local_identity,
        session.history,
        session.ownership,
        session.branes,
        session.events,
        session.function_tool_turns,
    )
    if (
        not native_readers_match(owners, adapter.readers, session._connection)
        or not native_readers_match(
            (session.branes, session.events, session.relations),
            adapter.source_readers,
            session._connection,
        )
        or getattr(session.relations, "_transactions", session.transactions)
        is not session.transactions
        or not command_implementations_current(_LINK_IMPLEMENTATIONS)
        or any(
            getattr(module, name) is not original for module, name, original in adapter.functions
        )
        or any(
            getattr(owner, "_transactions", session.transactions) is not session.transactions
            for owner in owners
        )
        or session.ownership._local_identity is not session.local_identity
    ):
        return None
    return adapter


def read_progress_events(
    session,
    principal,
    conversation_id,
    operation_id,
    observation,
    *,
    dialect,
    implementations,
    publication=False,
    generation_namespace=None,
    entry=None,
):
    """Read fresh rows in this serialized writer, or retain every supplied reader.

    Overflow or restored-history evidence uses the ordinary unbounded path.
    No read is retained and this helper cannot acknowledge any mutation.
    """
    history = observation.history if entry is None else session._expected_history
    if history is None:
        return NotImplemented
    adapter = _eligible(session, dialect, history, implementations)
    if adapter is None:
        return NotImplemented
    parts = _parts(
        principal,
        conversation_id,
        dialect,
        adapter.ownership._FACT_COLUMNS,
        operation_id,
        publication=publication,
        writer_entry=entry is not None,
    )
    components = installed_fact_components(dialect)
    if not fixed_fact_program(components):
        return NotImplemented
    from .records import CHECKPOINT_INTERVAL, publication_window_part

    bound = _MAXIMUM_ROWS + 16
    if generation_namespace is not None:
        parts = (*parts, publication_window_part(dialect, generation_namespace))
        bound += CHECKPOINT_INTERVAL + 1
    parts = (components.identity_parts(), *parts)
    if entry is not None:
        from branespace.data_layer.common.transactions.admission import writer_entry_records

        acquired = writer_entry_records(entry, components, parts, bound)
        if acquired is NotImplemented:
            return NotImplemented
        observation, rows = acquired
    else:
        sql, parameters = statement(
            parts, dialect=dialect, maximum_rows=bound, independent_owners=True
        )
        rows = _rows(session._connection, sql, parameters, dialect)
    result = _decode_scoped_progress(
        session,
        principal,
        conversation_id,
        operation_id,
        adapter,
        rows,
        components,
        generation_namespace,
    )
    return result if entry is None else (observation, result)


def _decode_scoped_progress(
    session,
    principal,
    conversation_id,
    operation_id,
    adapter,
    rows,
    components,
    generation_namespace,
):
    from .records import CHECKPOINT_INTERVAL

    if generation_namespace is not None:
        window = sorted(
            (row for row in rows if row["record_role"] == "publication_window"),
            key=lambda row: row["record_position"],
            reverse=True,
        )
        if len(window) > CHECKPOINT_INTERVAL + 1:
            return NotImplemented
        rows = tuple(row for row in rows if row["record_role"] != "publication_window")
    identity_rows = tuple(row for row in rows if row["record_role"].startswith("identity_"))
    rows = tuple(row for row in rows if not row["record_role"].startswith("identity_"))
    if len(rows) > _MAXIMUM_ROWS or len(identity_rows) > 16:
        return NotImplemented
    try:
        local = components.identity_decode(identity_rows)
    except LocalIdentityUnavailable:
        local = None
    if local is None or (local.principal_id, local.private_space_id) != (
        principal.principal_id,
        principal.private_space_id,
    ):
        session.ownership.require_private_scope(principal)
    events = decode_progress_events(
        session, principal, conversation_id, operation_id, adapter, rows
    )
    if generation_namespace is None or events is NotImplemented:
        return events
    fields = (*operation_link._EVENT, "operation_facts")
    return events, tuple({name: row["window_" + name] for name in fields} for row in window)


def decode_progress_events(session, principal, conversation_id, operation_id, adapter, rows):
    """Apply the original ownership, operation-link and canonical event checks to acquired rows."""
    flags = tuple(row for row in rows if row["record_role"] == "progress_exclusions")
    if len(flags) != 1 or flags[0]["progress_excluded"] != 0:
        return NotImplemented
    for ordinal, resource_id, kind in (
        (0, conversation_id, "core.conversation"),
        (1, operation_id, CONTEXT_OPERATION_BRANE),
    ):
        records = sorted(
            (row for row in rows if row["record_role"] == f"progress_owned_{ordinal}"),
            key=lambda row: row["record_position"],
        )
        if not records:
            raise ResourceAuthorityError("Context resource is unavailable.")
        ownership = ResourceOwnership(
            **{name: records[0][f"owned{ordinal}_{name}"] for name in _OWNERSHIP_FIELDS}
        )
        if ownership.resource_id != resource_id:
            raise ResourceAuthorityError("Context ownership differs from its selector.")
        names = tuple(
            f"{alias}_{name}"
            for alias, fields in adapter.ownership._FACT_COLUMNS.items()
            for name in fields
        ) + ("candidate_count", "candidate_id")
        resource = session.ownership._require_ownership_records(
            ownership,
            tuple({name: row[f"owned{ordinal}_{name}"] for name in names} for row in records)
            if records[0][f"owned{ordinal}_n_id"] is not None
            else (),
        )
        if resource.brane_type != kind:
            raise ResourceAuthorityError("Private resource has a different brane type.")
    operation_link.require_link(rows, conversation_id, operation_id, adapter.ownership._event)
    events = sorted(
        (row for row in rows if row["record_role"] == "progress_status"),
        key=lambda row: row["record_position"],
    )
    return tuple(
        adapter.ownership._event({name: row["progress_event_" + name] for name in _EVENT_FIELDS})
        for row in events
    )


def _parts(
    principal,
    conversation_id,
    dialect,
    columns,
    operation_id,
    *,
    publication,
    turn_lookup=False,
    include_status=True,
    writer_entry=False,
):
    def table(name):
        return f"[__core__].[{name}]" if dialect == "sqlserver" else name

    def bind(name):
        return ":" + name if dialect in {"sqlite", "oracle"} else f"%({name})s"

    def bounded(sql, count):
        return (
            sql.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
            if dialect == "sqlserver"
            else sql
            + (f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}")
        )

    parts = [
        operation_link.query_part(
            operation_id, dialect=dialect, table=table, bind=bind, bounded=bounded
        )
    ]
    for ordinal, resource_id in enumerate((conversation_id, operation_id)):
        prefix = f"owned{ordinal}"
        candidate = bounded(
            f"SELECT r.id FROM {table('relation_participants')} p "
            + ("CROSS JOIN" if dialect == "sqlite" else "JOIN")
            + f" {table('relations')} r ON r.id=p.relation_id "
            "WHERE p.target_type='brane' AND p.role='resource' "
            f"AND p.target_id={bind(prefix + '_id')} AND r.relation_type={bind(prefix + '_kind')}",
            2,
        )
        fields = [f"o.{name} AS {prefix}_{name}" for name in _OWNERSHIP_FIELDS]
        fields += [
            f"{alias}.{name} AS {prefix}_{alias}_{name}"
            for alias, names in columns.items()
            for name in names
        ]
        fields += [
            f"(SELECT COUNT(*) FROM {prefix}_candidates) AS {prefix}_candidate_count",
            f"(SELECT MIN(id) FROM {prefix}_candidates) AS {prefix}_candidate_id",
        ]
        graph = bounded(
            "SELECT " + ",".join(fields) + f" FROM {table('resource_ownerships')} o "
            f"LEFT JOIN {table('branes')} n ON n.id=o.resource_id "
            f"LEFT JOIN {table('events')} c ON c.id=n.source_event_id "
            f"LEFT JOIN {table('relations')} r ON r.id=o.ownership_relation_id "
            f"LEFT JOIN {table('events')} e ON e.id=o.source_event_id "
            f"LEFT JOIN {table('relation_participants')} p ON p.relation_id=r.id "
            f"WHERE o.resource_id={bind(prefix + '_id')} AND o.principal_id={bind(prefix + '_principal')} "
            f"AND o.private_space_id={bind(prefix + '_space')} ORDER BY p.position",
            4,
        )
        names = tuple(f"{prefix}_{name}" for name in _OWNERSHIP_FIELDS)
        names += tuple(
            f"{prefix}_{alias}_{name}" for alias, names in columns.items() for name in names
        )
        names += (prefix + "_candidate_count", prefix + "_candidate_id")
        parts.append(
            (
                [f"{prefix}_candidates AS ({candidate})", f"{prefix}_graph AS ({graph})"],
                [
                    f"SELECT 'progress_owned_{ordinal}' AS record_role,{prefix}_resource_id AS record_key,"
                    f"COALESCE({prefix}_p_position,0) AS record_position FROM {prefix}_graph"
                ],
                [f"{prefix}.{name} AS {name}" for name in names],
                [
                    f"LEFT JOIN {prefix}_graph {prefix} ON k.record_role='progress_owned_{ordinal}' "
                    f"AND {prefix}.{prefix}_resource_id=k.record_key "
                    f"AND COALESCE({prefix}.{prefix}_p_position,0)=k.record_position"
                ],
                {
                    prefix + "_id": resource_id,
                    prefix + "_principal": None if turn_lookup else principal.principal_id,
                    prefix + "_space": None if turn_lookup else principal.private_space_id,
                    prefix + "_kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
                },
            )
        )
    if dialect == "sqlite":
        matching = (
            "json_type(payload_json,'$.operation_id')='text' AND "
            "json_extract(payload_json,'$.operation_id')=:operation_id"
        )
    elif dialect == "postgresql":
        matching = (
            "jsonb_typeof(payload_json::jsonb->'operation_id')='string' AND "
            "(payload_json::jsonb->>'operation_id') COLLATE \"C\"=%(operation_id)s"
        )
    else:
        events = import_module(f"branespace.data_layer.{dialect}.substrate.events")
        matching = (
            events._correlation("operation_id", operation_id)
            if dialect == "oracle"
            else events._correlation("operation_id")
        )
    kinds = {"progress_status_kind": CONTEXT_OPERATION_STATUS}
    if publication:
        kinds["progress_start_kind"] = CONTEXT_OPERATION_STARTED
    status_query = (
        f"SELECT id,sequence FROM {table('events')} "
        f"WHERE event_type IN ({','.join(bind(name) for name in kinds)}) AND {matching}"
    )
    if writer_entry:
        # One excess row forces full replay without crowding out the storage evidence.
        status_query = bounded(status_query, _MAXIMUM_ROWS + 1)
    status = (
        [f"progress_status AS ({status_query})"],
        [
            "SELECT 'progress_status' AS record_role,id AS record_key,sequence AS record_position FROM progress_status"
        ],
        [f"progress_event.{name} AS progress_event_{name}" for name in _EVENT_FIELDS],
        [
            f"LEFT JOIN {table('events')} progress_event ON k.record_role='progress_status' "
            "AND progress_event.id=k.record_key"
        ],
        {"operation_id": operation_id, **kinds},
    )
    if include_status:
        parts.append(status)
    parts.append(
        (
            [],
            [
                "SELECT 'progress_exclusions' AS record_role,'1' AS record_key,0 AS record_position"
                + (" FROM dual" if dialect == "oracle" else "")
            ],
            [
                f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
                f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('progress_exclusion_kind')}) "
                "THEN 1 ELSE 0 END AS progress_excluded"
            ],
            [],
            {"progress_exclusion_kind": RESTORED_DELETION_EVENT},
        )
    )
    if not turn_lookup:
        return tuple(parts)
    # Both identities are acquired in the same statement as the private turn.
    # The decoder validates the actual local identity, the selected operation's
    # start event and both complete ownership graphs before returning its status.
    keys = dict.fromkeys(
        ("operation_anchor", "operation_id", "owned1_id"),
        "(SELECT operation_id FROM view_starts WHERE ordinal=1)",
    )
    for index in (0, 1):
        keys[f"owned{index}_principal"] = "(SELECT principal_id FROM iv_ownership)"
        keys[f"owned{index}_space"] = "(SELECT private_space_id FROM iv_ownership)"
    result = []
    for *fragments, values in parts:
        replacements = {bind(name): source for name, source in keys.items() if name in values}

        def resolve(sql, replacements=replacements):
            for key, source in replacements.items():
                sql = sql.replace(key, source)
            return sql

        result.append(
            (
                *([resolve(sql) for sql in group] for group in fragments),
                {name: value for name, value in values.items() if name not in keys},
            )
        )
    return tuple(result)


_IMPLEMENTATIONS = capture_command_implementations(globals())
_LINK_IMPLEMENTATIONS = capture_command_implementations(vars(operation_link))


class NativeContextJournalReads:
    """Read context evidence through the owning native conversation session."""

    def read_turn_answer_inputs(self, conversation_id, turn_id, terminal_id, invocation_id):
        from .answer import read_turn_answer_inputs

        return read_turn_answer_inputs(
            self,
            conversation_id,
            turn_id,
            terminal_id,
            invocation_id,
            dialect=type(self)._context_journal_dialect,
        )

    _ordinary_answer_inputs = read_turn_answer_inputs

    def read_answer_with_dispatch(
        self,
        conversation_id,
        turn_id,
        terminal_id,
        invocation_id,
        registry,
        dispatch_scope,
        dispatch_key,
    ):
        if (
            getattr(self.read_turn_answer_inputs, "__func__", None)
            is not type(self)._ordinary_answer_inputs
        ):
            return NotImplemented
        from .answer import read_turn_answer_inputs

        return read_turn_answer_inputs(
            self,
            conversation_id,
            turn_id,
            terminal_id,
            invocation_id,
            dialect=type(self)._context_journal_dialect,
            dispatch=(registry, dispatch_scope, dispatch_key),
        )

    def read_recorded_generation_use(self, terminal_id, invocation_id):
        from .generation_use import read_generation_use

        return read_generation_use(
            self, terminal_id, invocation_id, dialect=type(self)._context_journal_dialect
        )

    _ordinary_answer_dispatch = read_answer_with_dispatch

    def read_answer_publication(
        self, conversation_id, turn_id, terminal_id, locator, registry, dispatch_scope, dispatch_key
    ):
        if (
            getattr(self.read_turn_answer_inputs, "__func__", None)
            is not type(self)._ordinary_answer_inputs
            or getattr(self.read_answer_with_dispatch, "__func__", None)
            is not type(self)._ordinary_answer_dispatch
        ):
            return NotImplemented
        from .answer import read_turn_answer_inputs

        return read_turn_answer_inputs(
            self,
            conversation_id,
            turn_id,
            terminal_id,
            None,
            dialect=type(self)._context_journal_dialect,
            locator=locator,
            dispatch=(registry, dispatch_scope, dispatch_key),
        )

    _ordinary_answer_publication = read_answer_publication

    def read_answer_history(
        self,
        conversation_id,
        turn_id,
        terminal_id,
        locator,
        registry,
        dispatch_scope,
        dispatch_key,
        *,
        turn_ids,
        graph,
    ):
        if (
            getattr(self.read_answer_publication, "__func__", None)
            is not type(self)._ordinary_answer_publication
            or getattr(self.read_turn_answer_inputs, "__func__", None)
            is not type(self)._ordinary_answer_inputs
            or getattr(self.read_answer_with_dispatch, "__func__", None)
            is not type(self)._ordinary_answer_dispatch
        ):
            return NotImplemented
        from .answer import read_turn_answer_inputs

        return read_turn_answer_inputs(
            self,
            conversation_id,
            turn_id,
            terminal_id,
            None,
            dialect=type(self)._context_journal_dialect,
            locator=locator,
            dispatch=(registry, dispatch_scope, dispatch_key),
            history=(turn_ids, graph),
        )

    def read_owned_context_status(self, principal, conversation_id, operation_id):
        return read_owned_status(
            self,
            principal,
            conversation_id,
            operation_id,
            dialect=type(self)._context_journal_dialect,
        )

    def read_model_settlement_inputs(
        self,
        principal,
        conversation_id,
        operation_id,
        terminal_id,
        invocation_id,
        generation_id,
        *,
        scope,
    ):
        from .generation_use import read_model_settlement_inputs

        return read_model_settlement_inputs(
            self,
            principal,
            conversation_id,
            operation_id,
            terminal_id,
            invocation_id,
            generation_id,
            scope=scope,
            dialect=type(self)._context_journal_dialect,
        )

    def append_single_model_start(self, intent, started, *, scope):
        from branespace.data_layer.common.agent_custody.terminal.model_settlement import (
            append_single_model_start,
        )

        return append_single_model_start(
            self, intent, started, scope=scope, dialect=type(self)._context_journal_dialect
        )

    def append_context_model_use(self, use, actor_id, *, scope, returning=()):
        from .generation_use import append_context_model_use

        return append_context_model_use(
            self,
            use,
            actor_id,
            scope=scope,
            dialect=type(self)._context_journal_dialect,
            returning=returning,
        )
