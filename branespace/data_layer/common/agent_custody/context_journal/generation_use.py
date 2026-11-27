"""Acquire the selected model input edge, generation and canonical use in one snapshot."""

from branespace.data_layer.common.agent_custody.context_journal import (
    operation_link,
    progress_reads,
)
from branespace.data_layer.common.agent_custody.context_journal.progress_reads import _eligible
from branespace.data_layer.common.agent_custody.currentness.parents import _read
from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
    CONTEXT_OPERATION_STARTED,
    CONTEXT_UNIT_RECORDED,
    GENERATION_MODEL_INPUT,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.models.context_journal import RecordedGenerationUse

_BRANE = ("id", "brane_type", "source_event_id", "created_at")
_BOUND = 12


def read_model_settlement_inputs(
    session,
    principal,
    conversation_id,
    operation_id,
    terminal_id,
    invocation_id,
    generation_id,
    *,
    scope,
    dialect,
    require_generation=False,
):
    """Read the model writer's exact terminal, prior use and private operation graph together."""
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not scope
        or scope is None
        or type(principal) is not PrincipalScope
        or not all(
            type(key) is str
            for key in (conversation_id, operation_id, terminal_id, invocation_id, generation_id)
        )
    ):
        return NotImplemented
    if conversation_id == operation_id:
        raise ResourceAuthorityError("Context operation is unavailable.")
    adapter = _eligible(session, dialect, phase.observation.history, _IMPLEMENTATIONS)
    if adapter is None:
        return NotImplemented
    phase.require_scope(scope)
    session.ownership.require_private_scope(principal)
    baseline = phase.read_checkpoint(scope)
    parts = progress_reads._parts(
        principal,
        conversation_id,
        dialect,
        adapter.ownership._FACT_COLUMNS,
        operation_id,
        publication=False,
        include_status=False,
    )
    native = _Native(dialect)
    table, bind = native.table("events"), native.bind
    parts += (
        _settlement_event_part(native, table, bind, operation_id, terminal_id, invocation_id),
        (
            [],
            [
                f"SELECT 'use_generation' AS record_role,g.id AS record_key,0 AS record_position "
                f"FROM {native.table('branes')} g WHERE g.id={bind('use_generation_id')}"
            ],
            [],
            [],
            {"use_generation_id": generation_id},
        ),
    )
    bound = 24
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=bound)
    rows = _read(session._connection, sql, parameters, dialect=dialect, bound=bound + 1)
    phase.require_read_unchanged(scope, baseline)
    if (
        len(rows) > bound
        or progress_reads.decode_progress_events(
            session,
            principal,
            conversation_id,
            operation_id,
            adapter,
            rows,
        )
        is NotImplemented
    ):
        return NotImplemented
    groups = {}
    decode = event_decoder(dialect)
    for row in rows:
        if row["record_role"] in ("use_terminal", "use_publication", "use_prior"):
            event = decode({name: row["use_" + name] for name in operation_link._EVENT})
            groups.setdefault(row["record_role"], []).append(event)
    terminal = groups.get("use_terminal", ())
    generation_present = [
        r["record_key"] for r in rows if r["record_role"] == "use_generation"
    ] == [generation_id]
    if require_generation and not generation_present:
        return NotImplemented
    if (
        not groups.get("use_prior")
        and len(terminal) <= 1
        and len(groups.get("use_publication", ())) == 1
        and generation_present
    ):
        published = groups["use_publication"][0]
        selector = (
            phase.read_checkpoint(scope),
            operation_id,
            invocation_id,
            terminal_id,
            generation_id,
            published.payload.get("request_digest"),
            published.payload.get("generation_id"),
            bool(terminal),
        )
        phase._context_use_inputs = (
            selector,
            principal,
            conversation_id,
            published,
            terminal[0] if terminal else None,
        )
    return (
        terminal[0] if len(terminal) == 1 else None,
        tuple(groups.get("use_publication", ())),
        tuple(groups.get("use_prior", ())),
    )


def append_context_model_use(session, use, actor_id, *, scope, dialect, returning=()):
    from branespace.data_layer.common.agent_custody.context_journal.publication_graph import (
        preserved_context_domains,
    )
    from branespace.data_layer.common.agent_custody.graph_sets.command import write_graph
    from branespace.data_layer.common.agent_custody.graph_sets.write import RelationProjectionWriter
    from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.common.transactions.phase import (
        poison_failed_fragment,
        repository_write,
    )
    from branespace.kernel.domain.model_context.persistence import CONTEXT_EVENT_SOURCE
    from branespace.kernel.domain.substrate.branes import (
        RELATION_CREATED_EVENT_TYPE,
        RELATION_EVENT_SOURCE,
        RelationDraft,
    )
    from branespace.kernel.domain.substrate.events import validate_optional_actor_id
    from branespace.kernel.services.branes.service import prepare_relation_creation_events

    phase = session.transactions._storage_phase
    supports_graph = getattr(session.brane_commands, "supports_linked_brane_creation", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not scope
        or scope is None
        or type(use) is not dict
        or supports_graph is None
        or not supports_graph(scope)
    ):
        return NotImplemented
    generation, terminal = use["generation_id"], use["terminal_event_id"]
    binding = (
        phase.read_checkpoint(scope),
        use["operation_id"],
        use["invocation_id"],
        terminal,
        generation,
        use["request_digest"],
        generation,
        not returning,
    )
    observed = getattr(phase, "_context_use_inputs", None)
    if observed is None or observed[0] != binding:
        return NotImplemented
    _, principal, conversation_id, published, original_terminal = observed
    phase._context_use_inputs = None
    actor_id = validate_optional_actor_id(actor_id)
    draft = RelationDraft(
        GENERATION_MODEL_INPUT,
        (
            RelationParticipant("generation", RelationTargetType.BRANE, generation, 1),
            RelationParticipant("model_invocation", RelationTargetType.EVENT, terminal, 2),
        ),
    )
    (edge,) = prepare_relation_creation_events(
        drafts=(draft,), existing_brane_ids=(generation,), actor_id=actor_id
    )
    fields = dict(
        event_type=CONTEXT_GENERATION_USED,
        source=CONTEXT_EVENT_SOURCE,
        actor_id=actor_id,
        payload=use,
    )
    allowed = {
        (CONTEXT_GENERATION_USED, CONTEXT_EVENT_SOURCE),
        (RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE),
    }
    if (
        type(returning) is not tuple
        or len(returning) > 2
        or any(type(fields) is not dict for fields in returning)
    ):
        raise ResourceAuthorityError(
            "Model return requires an ordered terminal and optional trace."
        )
    if returning:
        from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        )
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            MODEL_INVOCATION_EVENT_SOURCE,
            MODEL_INVOCATION_FAILED_EVENT_TYPE,
            MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            parse_model_invocation_terminal_payload,
        )

        fact = returning[0]
        payload = parse_model_invocation_terminal_payload(fact["payload"])
        expected_kind = {
            "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
            "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
        }[payload["terminal_state"]]
        if (
            fact["source"] != MODEL_INVOCATION_EVENT_SOURCE
            or fact["actor_id"] != payload["caller_plugin_id"]
            or fact["event_type"] != expected_kind
            or payload["invocation_id"] != use["invocation_id"]
        ):
            raise ResourceAuthorityError("Model return does not identify the selected context use.")
        allowed.add((fact["event_type"], MODEL_INVOCATION_EVENT_SOURCE))
        if len(returning) == 2:
            trace = returning[1]
            if (
                trace["source"] != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE
                or trace["event_type"] != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                or trace["actor_id"] != fact["actor_id"]
                or any(
                    trace["payload"].get(key) != payload[key]
                    for key in (
                        "caller_plugin_id",
                        "invocation_id",
                        "capability_name",
                        "selected_provider_id",
                        "selected_provider_plugin_id",
                    )
                )
            ):
                raise ResourceAuthorityError(
                    "Model trace does not identify the returning invocation."
                )
            allowed.add(
                (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
            )
    writer = RelationProjectionWriter(session._connection, session.transactions, dialect)
    excluded = fixed_writer_reads_excluded(session)
    domains = preserved_context_domains(session, dialect, _IMPLEMENTATIONS)
    with poison_failed_fragment(phase):
        with repository_write(session.brane_commands, scope, prompt_unchanged=domains):
            result = write_graph(
                writer,
                session.events,
                (*returning, fields, edge[1]),
                allowed=allowed,
                confirm_writer=True,
                nodes=(),
                links=((edge[0], draft, len(returning) + 1),),
                event_id_prefix=(terminal,) if returning else (),
            )
        if result is not NotImplemented and not excluded:
            # The command has its native write locks. Reacquire the exact private
            # operation, generation, publication and unique use after its triggers.
            facts = read_model_settlement_inputs(
                session,
                principal,
                conversation_id,
                use["operation_id"],
                terminal,
                use["invocation_id"],
                generation,
                scope=scope,
                dialect=dialect,
                require_generation=True,
            )
            events = result[0]
            if facts != (
                events[0] if returning else original_terminal,
                (published,),
                (events[len(returning)],),
            ):
                raise ResourceAuthorityError(
                    "Model settlement changed its operation or context use."
                )
        return result


def _settlement_event_part(native, table, bind, operation_id, terminal_id, invocation_id):
    selectors = (
        ("use_terminal", f"e.id={bind('use_terminal_id')}"),
        (
            "use_publication",
            "e.event_type="
            + bind("use_pub_kind")
            + " AND ("
            + native.match("operation_id", value=bind("use_operation"))
            + ")",
        ),
        (
            "use_prior",
            "e.event_type="
            + bind("use_prior_kind")
            + " AND ("
            + native.match("invocation_id", value=bind("use_invocation"))
            + ")",
        ),
    )
    keys = []
    for role, predicate in selectors:
        # A duplicate is sufficient to reject either cardinality. Keep each window bounded separately.
        sql = f"SELECT e.id,e.sequence FROM {table} e WHERE {predicate} ORDER BY e.sequence"
        if native.dialect == "sqlserver":
            sql = sql.replace("SELECT ", "SELECT TOP (2) ", 1)
        else:
            sql += " FETCH FIRST 2 ROWS ONLY" if native.dialect == "oracle" else " LIMIT 2"
        keys.append(
            f"SELECT '{role}' AS record_role,w.id AS record_key,w.sequence AS record_position FROM ({sql}) w"
        )
    return (
        [],
        keys,
        [f"ue.{name} AS use_{name}" for name in operation_link._EVENT],
        [
            f"LEFT JOIN {table} ue ON k.record_role IN ('use_terminal','use_publication','use_prior') "
            "AND ue.id=k.record_key"
        ],
        dict(
            use_terminal_id=terminal_id,
            use_operation=operation_id,
            use_invocation=invocation_id,
            use_pub_kind=CONTEXT_GENERATION_PUBLISHED,
            use_prior_kind=CONTEXT_GENERATION_USED,
        ),
    )


def read_generation_use(session, terminal_id, invocation_id, *, dialect):
    session.require_coherent_read()
    phase = session.transactions._storage_phase
    if (
        type(phase) is not StorageObservationPhase
        or phase.session is not session
        or type(terminal_id) is not str
        or type(invocation_id) is not str
        or _eligible(session, dialect, phase.observation.history, _IMPLEMENTATIONS) is None
    ):
        return NotImplemented
    native = _Native(dialect)
    parts = _parts(native, terminal_id, invocation_id)
    sql, parameters = statement(parts, dialect=dialect, maximum_rows=_BOUND)
    cut = phase.read_checkpoint(phase.scope)
    rows = _read(session._connection, sql, parameters, dialect=dialect, bound=_BOUND + 1)
    phase.require_read_unchanged(phase.scope, cut)
    if len(rows) > _BOUND:
        return NotImplemented
    return decode_generation_use(rows, dialect)


def decode_generation_use(rows, dialect):
    decode = event_decoder(dialect)

    def fields(row, prefix, names):
        return {name: row[prefix + name] for name in names}

    members = sorted(
        (row for row in rows if row["record_role"] == "operation_link"),
        key=lambda row: row["record_position"],
    )
    link = generation = link_source = generation_source = None
    if members:
        # The ordinary decoder diagnoses competing, truncated or dangling edges.
        if (
            len(members) != 2
            or len({r["link_id"] for r in members}) != 1
            or any(r["member_position"] is None for r in members)
        ):
            return NotImplemented
        first = members[0]
        if any(
            first[key] is None
            for key in ("link_id", "generation_id", "link_event_id", "creation_id")
        ):
            return NotImplemented
        link = Relation(
            **fields(first, "link_", operation_link._HEADER),
            participants=tuple(
                RelationParticipant(**fields(row, "member_", operation_link._MEMBER))
                for row in members
            ),
        )
        generation = Brane(**fields(first, "generation_", _BRANE))
        link_source = decode(fields(first, "link_event_", operation_link._EVENT))
        generation_source = decode(fields(first, "creation_", operation_link._EVENT))

    def events(role):
        return tuple(
            decode(fields(row, "fact_", operation_link._EVENT))
            for row in sorted(
                (row for row in rows if row["record_role"] == role),
                key=lambda row: row["record_position"],
            )
        )

    return RecordedGenerationUse(
        link,
        generation,
        link_source,
        generation_source,
        events("generation_use"),
        events("generation_lifecycle"),
        any(row["record_role"] == "generation_legacy" for row in rows),
    )


def _parts(native, terminal_id, invocation_id):
    dialect, bind, table = native.dialect, native.bind, native.table

    def bounded(sql, count):
        if dialect == "sqlserver":
            return sql.replace("SELECT ", f"SELECT TOP ({count}) ", 1)
        return sql + (
            f" FETCH FIRST {count} ROWS ONLY" if dialect == "oracle" else f" LIMIT {count}"
        )

    link = operation_link.query_part(
        terminal_id,
        dialect=dialect,
        table=table,
        bind=bind,
        bounded=bounded,
        target_type=RelationTargetType.EVENT,
        relation_type=GENERATION_MODEL_INPUT,
    )
    link[2].extend(f"g.{name} AS generation_{name}" for name in _BRANE)
    link[2].extend(f"ge.{name} AS creation_{name}" for name in operation_link._EVENT)
    link[3].extend(
        (
            f"LEFT JOIN {table('branes')} g ON om.position=1 AND om.target_type='brane' AND g.id=om.target_id",
            f"LEFT JOIN {table('events')} ge ON ge.id=g.source_event_id",
        )
    )
    events = table("events")
    if invocation_id is None:
        # Answer publication selects the child from the exact durable terminal.
        invocation = (
            f"(SELECT {native.identity('invocation_id')} FROM {events} e "
            f"WHERE e.id={bind('selected_terminal')})"
        )
        selector = {"selected_terminal": terminal_id}
    else:
        invocation, selector = bind("inv"), {"inv": invocation_id}
    use = bounded(
        f"SELECT e.id,e.sequence,{native.identity('operation_id')} AS operation_id FROM {events} e "
        f"WHERE e.event_type={bind('use_kind')} AND ({native.match('invocation_id', value=invocation)}) "
        "ORDER BY e.sequence",
        2,
    )
    correlation = native.match(
        "operation_id", value=("+" if dialect == "sqlite" else "") + "u.operation_id"
    )
    join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
    linked_events = f" FROM generation_uses u {join} {events} e ON ({correlation}) WHERE "
    lifecycle = bounded(
        "SELECT e.id,e.sequence"
        + linked_events
        + f"e.event_type IN ({bind('start_kind')},{bind('publication_kind')}) ORDER BY e.sequence",
        3,
    )
    legacy = bounded(
        "SELECT e.id,e.sequence"
        + linked_events
        + f"e.event_type={bind('unit_kind')} ORDER BY e.sequence",
        1,
    )
    names = (
        ("generation_use", "generation_uses"),
        ("generation_lifecycle", "generation_lifecycles"),
        ("generation_legacy", "generation_legacy_units"),
    )
    return (
        link,
        (
            [
                f"generation_uses AS ({use})",
                f"generation_lifecycles AS ({lifecycle})",
                f"generation_legacy_units AS ({legacy})",
            ],
            [
                f"SELECT '{role}' AS record_role,id AS record_key,sequence AS record_position FROM {source}"
                for role, source in names
            ],
            [f"f.{name} AS fact_{name}" for name in operation_link._EVENT],
            [
                f"LEFT JOIN {events} f ON k.record_role IN ('generation_use','generation_lifecycle') "
                "AND f.id=k.record_key"
            ],
            dict(
                **selector,
                use_kind=CONTEXT_GENERATION_USED,
                start_kind=CONTEXT_OPERATION_STARTED,
                publication_kind=CONTEXT_GENERATION_PUBLISHED,
                unit_kind=CONTEXT_UNIT_RECORDED,
            ),
        ),
    )


_IMPLEMENTATIONS = capture_command_implementations(globals())
