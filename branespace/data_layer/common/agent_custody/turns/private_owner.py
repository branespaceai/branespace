"""The native personal-turn ownership predicate, independent of SQL acquisition."""

from importlib import import_module
from sys import modules
from types import FunctionType

from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.observations import (
    fixed_writer_reads_excluded,
    graph_reader_implementations,
    native_readers_match,
)
from branespace.data_layer.common.transactions.query_parts import owned_resource_queries
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def require_turn_ownership(record, owner, ownership):
    if (
        type(ownership) is not ResourceOwnership
        or ownership.resource_id != record.conversation_id
        or (ownership.principal_id, ownership.private_space_id)
        != (owner.principal_id, owner.private_space_id)
    ):
        raise AgentSessionTurnValidationError("Personal turn has no canonical private owner.")


def private_session_reader_implementations(metadata_type, ownership_type, identity_type):
    """Capture native read/validation programs once, never walk them on a hit."""
    from branespace.data_layer.common.transactions.query_parts import ownership as ownership_facts
    from branespace.kernel.domain.agents.sessions import session_turns
    from branespace.kernel.domain.governance import identity
    from branespace.kernel.services.branes import identity_facts

    implementations = graph_reader_implementations(metadata_type, ownership_type, identity_type)
    bindings, seen = [], set()

    def capture(namespace, name, value):
        key = id(namespace), name
        if key not in seen:
            seen.add(key)
            bindings.append((namespace, name, value))

    dialect = metadata_type.__module__.split(".")[2]
    reader_packages = ("branespace.", __name__.rsplit(".common.", 1)[0] + ".")
    statements = (
        ()
        if dialect in ("sqlite", "postgresql")
        else (import_module(f"branespace.data_layer.{dialect}.database.statements"),)
    )
    for module in (
        modules[__name__],
        modules[metadata_type.__module__],
        modules[ownership_type.__module__],
        ownership_facts,
        modules[identity_type.__module__],
        import_module(f"branespace.data_layer.{dialect}.runtime.exclusions"),
        *statements,
        session_turns,
        identity,
        identity_facts,
    ):
        namespace = vars(module)
        for name, value in tuple(namespace.items()):
            if callable(value) or name in (
                "_PRIVATE_SESSION_SELECT",
                "_PRIVATE_SELECT",
                "_OWNERSHIP_PREDICATE",
                "SELECT_PRIVATE_SESSION",
                "OWNERSHIP",
                "_FACT_QUERY",
                "_FACT_COLUMNS",
            ):
                capture(namespace, name, value)
            if isinstance(value, type) and value.__module__.startswith(reader_packages):
                members = vars(value)
                for name, member in members.items():
                    if type(member) in (FunctionType, staticmethod, classmethod):
                        capture(members, name, member)
    return implementations, ImplementationBindings(bindings)


def private_session_readers_current(store, configuration):
    """Customized metadata or authority readers retain ordinary dispatch."""
    implementations, bindings = configuration
    ownership = store._ownership
    local_identity = ownership._local_identity
    owners = (store, ownership) if local_identity is None else (store, ownership, local_identity)
    return not (
        any(cls.__getattribute__ is not object.__getattribute__ for cls, _ in implementations)
        or not native_readers_match(owners, implementations[: len(owners)], store._connection)
        or ownership._transactions is not store._transactions
        or local_identity is not None
        and local_identity._transactions is not store._transactions
        or not bindings.current()
    )


def private_metadata_namespace(store):
    # An admitted package's defining modules leave sys.modules after import.
    # Only the concrete reader's own namespace can supply its implementation pins.
    cls = type(store)
    reader = vars(cls).get("get_private_session")
    if type(reader) is FunctionType:
        namespace = reader.__globals__
        if namespace.get("__name__") == cls.__module__ and namespace.get(cls.__name__) is cls:
            return namespace
    return {}


def ownership_fact_columns(owner):
    """Use the query fields of the exact native ownership reader admitted by the caller."""
    return type(owner)._get_owned.__globals__["_FACT_COLUMNS"]


def private_session_with_turn(store, conversation_id, principal, turn_id):
    """Lend the next personal-turn getter its exact row in this operation."""
    configuration = private_metadata_namespace(store).get("_PRIVATE_SESSION_READERS")
    if configuration is None or not private_session_readers_current(store, configuration):
        return store.get_private_session(conversation_id, principal)
    return store.get_private_session(conversation_id, principal, _turn_id=turn_id)


def private_terminal_notice(store, conversation_id, principal, turn_id, *, turns, events):
    """Acquire the private owner, current turn and its actual terminal event for one notice."""
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    configuration = private_metadata_namespace(store).get("_PRIVATE_SESSION_READERS")
    phase = getattr(store._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.scope is None
        or configuration is None
        or phase.session.conversations is not store
        or phase.session.turns is not turns
        or phase.session.events is not events
        or phase.session.personal_turns._turns is not turns
        or not private_session_readers_current(store, configuration)
    ):
        return NotImplemented
    adapter = getattr(modules.get(type(phase.session).__module__), "_CONTEXT_GRAPH", None)
    if (
        adapter is None
        or not native_readers_match((events,), (adapter.readers[6],), store._connection)
        or not phase.session.personal_turns._read_adapter._inventory_program(
            phase.session.personal_turns, phase.observation.history
        )
    ):
        return NotImplemented
    receipt = []
    private = store.get_private_session(
        conversation_id, principal, _turn_id=turn_id, _notice=receipt
    )
    if private is None:
        return None, None
    return receipt[0] if receipt else NotImplemented


def _private_query(store, conversation_id, principal, dialect, selector, queue_heads, turn_id):
    from branespace.data_layer.common.agent_custody.turns.graph import _Native

    native = _Native(dialect)
    bind, table = native.bind, native.table
    owner_columns = ownership_fact_columns(store._ownership)
    candidates, graph = owned_resource_queries(
        dialect=dialect,
        ownership_fields=tuple(ResourceOwnership.__dataclass_fields__),
        fact_columns=owner_columns,
    )
    # An exclusion row or event without a history transition is corruption,
    # even when this session does not exist or belongs to another principal.
    sentinel = (
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM "
        + table("events")
        + " WHERE event_type="
        + bind("transition_kind")
        + ") THEN 1 ELSE 0 END AS has_transition, "
        + "CASE WHEN EXISTS (SELECT 1 FROM "
        + table("core_history_deletion_exclusions")
        + ") OR EXISTS (SELECT 1 FROM "
        + table("events")
        + " WHERE event_type="
        + bind("exclusion_kind")
        + ") THEN 1 ELSE 0 END AS orphan_exclusion"
        + (" FROM dual" if dialect == "oracle" else "")
    )
    parameters = {
        "resource_id": validate_uuid("conversation_id", conversation_id),
        "principal_id": principal.principal_id,
        "private_space_id": principal.private_space_id,
        "kind": RESOURCE_OWNERSHIP_RELATION_TYPE,
        "exclusion_kind": RESTORED_DELETION_EVENT,
        "transition_kind": CORE_HISTORY_TRANSITION_EVENT,
    }
    head_fields = ()
    columns, extra, order, bound = "", "", "g.p_position", 4
    latest_ctes = []
    if queue_heads is not None:
        from branespace.data_layer.common.agent_custody.context_currentness.parts import (
            EVENT_FIELDS,
        )
        from branespace.data_layer.common.agent_custody.inputs.snapshot import (
            QueueSessionHeads,
            queue_heads_query,
        )

        if type(queue_heads) is not QueueSessionHeads:
            raise TransactionScopeError("Queue metadata requires its native read owner.")
        heads, selectors = queue_heads_query(
            native,
            conversation_id,
            principal,
            queue_heads.inventory,
            "(SELECT source_event_id FROM private_metadata)",
            include_route=queue_heads.include_route,
        )
        head_fields = (*EVENT_FIELDS, "wf_sequence", "wf_id", "wf_revision", "wf_active")
        if queue_heads.inventory:
            head_fields += ("has_control", "has_route", "has_deletion")
        elif queue_heads.include_route:
            head_fields += ("has_route",)
        columns = "".join(f",q.{field} AS q_{field}" for field in head_fields)
        extra = f" LEFT JOIN ({heads}) q ON 1=1"
        order, bound = "g.p_position,q.sequence", 16
        parameters.update(selectors)
        if queue_heads.requested_input_id is not None:
            from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
                CAPTURE_EVENT,
            )
            from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_EVENT

            identity = bind("queue_input")
            parameters.update(
                queue_input=queue_heads.requested_input_id,
                queue_input_event=INPUT_EVENT,
                queue_capture_event=CAPTURE_EVENT,
            )
            columns += (
                f",CASE WHEN EXISTS (SELECT 1 FROM {table('conversation_pending_inputs')} WHERE input_id={identity})"
                f" OR EXISTS (SELECT 1 FROM {table('branes')} WHERE id={identity})"
                f" OR EXISTS (SELECT 1 FROM {table('managed_pending_input_origins')} WHERE input_id={identity})"
                f" OR EXISTS (SELECT 1 FROM {table('events')} e WHERE e.event_type IN "
                f"({bind('queue_input_event')},{bind('queue_capture_event')}) AND ("
                + native.match("input_id", value=identity)
                + ")) THEN 1 ELSE 0 END AS queue_input_present"
            )
        if queue_heads.include_latest:
            from branespace.data_layer.common.agent_custody.turns.personal_reads import (
                inventory_query,
            )

            requested = [
                "requested AS (SELECT latest_turn_id AS turn_id FROM private_metadata "
                "WHERE latest_turn_id IS NOT NULL)"
            ]
            latest_ctes, turn_sql = inventory_query(native, requested, parameters)
            latest_ctes.append("queue_latest AS (" + turn_sql + ")")
            # The ownership graph and queue heads may contain many rows. Return
            # the latest turn's lifecycle and attachments on its creation row once.
            extra += (
                " LEFT JOIN queue_latest lt ON q.id=m.source_event_id AND "
                "g.p_position=(SELECT MIN(p_position) FROM owned_graph)"
            )
            columns += ",lt.*"
    elif turn_id is not None:
        from branespace.data_layer.common.agent_custody.turns.personal_reads import inventory_query

        # An unrelated turn must still go to its own principal-aware getter.
        # Only acquire a turn selected by this authenticated conversation.
        requested = [
            f"requested AS (SELECT t.turn_id FROM {table('conversation_agent_turns')} t "
            f"JOIN private_metadata m ON m.conversation_id=t.conversation_id "
            f"WHERE t.turn_id={bind('private_turn_id')})"
        ]
        parameters["private_turn_id"] = validate_uuid("turn_id", turn_id)
        latest_ctes, turn_sql = inventory_query(native, requested, parameters)
        latest_ctes.append("private_turn AS (" + turn_sql + ")")
        extra = (
            " LEFT JOIN private_turn pt ON g.p_position=(SELECT MIN(p_position) FROM owned_graph)"
        )
        columns = ",pt.*"
    ctes = (
        f"ownership_candidates AS ({candidates})",
        f"owned_graph AS ({graph})",
        f"private_metadata AS ({selector} AND b.id={bind('resource_id')} "
        f"AND own.principal_id={bind('principal_id')} AND own.private_space_id={bind('private_space_id')})",
        *latest_ctes,
    )
    selection = f"x.has_transition,x.orphan_exclusion,m.*,g.*{columns}"
    source = (
        f"FROM ({sentinel}) x LEFT JOIN private_metadata m ON 1=1 "
        f"LEFT JOIN owned_graph g ON g.owned_resource_id=m.conversation_id{extra}"
    )
    return ctes, selection, source, order, parameters, bound, head_fields


def read_private_session(
    store,
    conversation_id,
    principal,
    *,
    dialect,
    selector,
    queue_heads=None,
    turn_id=None,
    notice=None,
):
    """Read the private metadata, canonical ownership graph and exclusion witness together."""
    from branespace.data_layer.common.agent_custody.currentness.parents import _read
    from branespace.data_layer.common.transactions.phase import (
        StorageObservationPhase,
        read_observed_record,
    )

    transactions = store._transactions
    phase = getattr(transactions, "_storage_phase", None)
    session = (
        getattr(transactions, "_prompt_session", None)
        if phase is None
        else getattr(phase, "session", None)
    )
    scope = transactions._scope
    if (
        session is None
        or session.conversations is not store
        or session.transactions is not transactions
        or session._connection is not store._connection
        or transactions._connection is not store._connection
        or (phase is None and scope is None)
        or (
            phase is not None
            and (
                type(phase) is not StorageObservationPhase
                or phase.scope is not scope
                or phase.observation.history.transition_event_id is not None
            )
        )
        or type(conversation_id) is not str
        or type(principal) is not PrincipalScope
    ):
        return store._get_private_session(conversation_id, principal)
    if scope is not None:
        transactions.require_active(scope)
    # The SELECT below takes one new native observation even on READ COMMITTED.
    # Only a snapshot or an all-writer exclusion may lend its rows to a later getter.
    share = phase is not None and (scope is None or fixed_writer_reads_excluded(session))
    checkpoint = phase.read_checkpoint(scope) if share else None
    store._ownership.require_private_scope(principal)
    rows = None
    if share:
        from .private_visit import admitted_private_rows

        prefetched = admitted_private_rows(phase, conversation_id, principal, queue_heads, turn_id)
        if prefetched is not None:
            rows, head_fields = prefetched
    if rows is None:
        ctes, selection, source, order, parameters, bound, head_fields = _private_query(
            store,
            conversation_id,
            principal,
            dialect,
            selector,
            queue_heads if share else None,
            turn_id if share else None,
        )
        query = (
            "WITH " + ",".join(ctes) + " SELECT " + selection + " " + source + " ORDER BY " + order
        )
        rows = _read(store._connection, query, parameters, dialect=dialect, bound=bound)
    if rows and rows[0]["has_transition"] != 0:
        # A writer may have published a restore transition since admission.
        # The restored-history owner authenticates its receipts and exclusions.
        return store._get_private_session(conversation_id, principal)
    if not rows or rows[0]["orphan_exclusion"] != 0:
        raise CoreStorageUnavailable("Permanent exclusion has no admitted history transition.")
    first = rows[0]
    result = None
    if first["conversation_id"] is not None:
        if head_fields and queue_heads is not None:
            if queue_heads.requested_input_id is not None:
                present = first["queue_input_present"]
                if type(present) is not int or present not in (0, 1):
                    raise TransactionScopeError(
                        "Queue input lookup returned an invalid presence flag."
                    )
                queue_heads.input_absent = present == 0
            if queue_heads.include_latest:
                selected = [row for row in rows if row["inventory_turn_id"] is not None]
                if len(selected) > 1:
                    raise TransactionScopeError("Queue metadata returned competing latest turns.")
                queue_heads.latest = selected[0] if selected else None
            # Each metadata event joins every ownership participant. Keep the
            # original multiplicity in each proof, including contradictory rows.
            queue_heads.rows = tuple(
                {field: row["q_" + field] for field in head_fields}
                for row in rows
                if row["p_position"] == first["p_position"] and row["q_id"] is not None
            )
            rows = tuple(row for row in rows if row["q_id"] == first["q_id"])
        ownership = store._ownership_record(first, principal)
        owner = store._ownership
        resource = owner._require_ownership_records(
            ownership, rows if first["n_id"] is not None else ()
        )
        result = store._session_record(
            {name: first[name] for name in AgentSessionRecord.__dataclass_fields__}
        )
        if share and owner is session.ownership:
            phase.require_read_unchanged(scope, checkpoint)
            from branespace.data_layer.common.agent_custody.graph_sets.read import (
                remember_target_types,
            )

            remember_target_types(session, ((resource.id, resource.brane_type),))
            key = owned_resource_key(owner, conversation_id, principal)
            read_observed_record(
                owner, participant="ownership", key=key, read=lambda: (ownership, resource)
            )
            if turn_id is not None and queue_heads is None:
                from branespace.data_layer.common.agent_custody.turns.personal_reads import (
                    observe_private_turn,
                )

                selected = tuple(row for row in rows if row["inventory_turn_id"] is not None)
                if len(selected) > 1:
                    raise TransactionScopeError("Private metadata returned competing turn records.")
                if selected:
                    observe_private_turn(
                        session.personal_turns,
                        principal,
                        phase.observation.history,
                        ownership,
                        turn_id,
                        selected[0],
                        notice=notice,
                    )
    if share:
        phase.require_read_unchanged(scope, checkpoint)
        read_observed_record(
            session.history, participant="history", key="permanent_exclusions", read=tuple
        )
    else:
        transactions.require_active(scope)
    return result


def owned_resource_key(owner, resource_id, principal):
    key = (
        "owned_resource_with_brane",
        resource_id,
        principal,
        owner._get_owned,
        owner._require_ownership_records,
    )
    return (*key, owner.restored_exclusions) if hasattr(owner, "restored_exclusions") else key


def input_owner_columns(store, native, current, input_id):
    """Return private ownership evidence beside the exact input, including restoration exclusions."""
    from branespace.data_layer.common.agent_custody.graph_sets.rowsets import packed_rows

    conversation, owner = store._conversations, store._ownership
    configuration = private_metadata_namespace(conversation).get("_PRIVATE_SESSION_READERS")
    if (
        current.transition_event_id is not None
        or configuration is None
        or conversation._ownership is not owner
        or not private_session_readers_current(conversation, configuration)
    ):
        return None
    ownership_fields = tuple(ResourceOwnership.__dataclass_fields__)
    fact_columns = ownership_fact_columns(owner)
    candidates, graph = owned_resource_queries(
        dialect=native.dialect,
        ownership_fields=ownership_fields,
        fact_columns=fact_columns,
    )
    table, bind = native.table, native.bind
    resource = (
        f"(SELECT session_id FROM {table('conversation_pending_inputs')} "
        f"WHERE input_id={bind('owner_input_id')})"
    )
    definitions = (
        ",ownership_candidates AS ("
        + candidates.replace(bind("resource_id"), resource)
        + "),input_owner_graph AS ("
        + graph.replace(bind("resource_id"), resource)
        + ")"
    )
    fields = [
        *("owned_" + name for name in ownership_fields),
        "candidate_count",
        "candidate_id",
        *(alias + "_" + name for alias, names in fact_columns.items() for name in names),
    ]
    packed = packed_rows(
        tuple((key, "g." + key) for key in fields),
        "input_owner_graph g",
        "1=1",
        dialect=native.dialect,
    )
    # The history owner handles real restorations and classifies orphaned exclusions.
    absent = (
        f"NOT EXISTS (SELECT 1 FROM {table('events')} WHERE event_type IN "
        f"({bind('input_restore_kind')},{bind('input_exclusion_kind')})) AND "
        f"NOT EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')})"
    )
    columns = (
        "CASE WHEN "
        + absent
        + " AND e.id=b.source_event_id THEN "
        + packed
        + " END AS input_owner_graph"
    )
    principal = store._principal_scope
    arguments = dict(
        owner_input_id=input_id,
        kind=RESOURCE_OWNERSHIP_RELATION_TYPE,
        principal_id=principal.principal_id,
        private_space_id=principal.private_space_id,
        input_restore_kind=CORE_HISTORY_TRANSITION_EVENT,
        input_exclusion_kind=RESTORED_DELETION_EVENT,
    )
    return definitions, columns, arguments


def decode_input_owner(store, session_id, packed):
    from branespace.data_layer.common.agent_custody.graph_sets.rowsets import unpack

    graph = unpack(packed)
    if not graph:
        return None
    graph.sort(key=lambda row: -1 if row["p_position"] is None else row["p_position"])
    first = graph[0]
    ownership = ResourceOwnership(
        **{name: first["owned_" + name] for name in ResourceOwnership.__dataclass_fields__}
    )
    principal = store._principal_scope
    if (ownership.resource_id, ownership.principal_id, ownership.private_space_id) != (
        session_id,
        principal.principal_id,
        principal.private_space_id,
    ):
        raise AgentSessionTurnValidationError(
            "Input custody differs from its private conversation."
        )
    resource = store._ownership._require_ownership_records(
        ownership, graph if first["n_id"] is not None else ()
    )
    return ownership, resource


def read_owned_records(store, resource_ids, principal, *, dialect, resources=False):
    """Exact ownership set in its original caller-owned native observation."""
    from branespace.data_layer.common.transactions.phase import (
        StorageObservationPhase,
        _ClosedCommandPhase,
    )
    from branespace.kernel.domain.governance.identity import (
        PrincipalScope,
        ResourceAuthorityError,
        ResourceOwnership,
    )

    if (
        type(resource_ids) is not tuple
        or len(resource_ids) > 100
        or any(type(value) is not str or not value for value in resource_ids)
        or len(set(resource_ids)) != len(resource_ids)
        or type(principal) is not PrincipalScope
    ):
        raise ResourceAuthorityError("Private ownership set selectors are invalid.")
    principal.__post_init__()
    if not resource_ids:
        return ()
    connection, transactions = store._connection, store._transactions
    if transactions._connection is not connection:
        raise TransactionScopeError("Private ownership set belongs to another native connection.")
    scope = transactions._scope
    phase = getattr(transactions, "_storage_phase", None)
    if (
        resources
        and type(phase) is _ClosedCommandPhase
        and scope is not None
        and phase.session.ownership is store
        and phase.session.transactions is transactions
    ):
        phase.require_scope(scope)
        return tuple(
            None if (pair := store._get_owned(identity, principal)) is None else pair[1]
            for identity in resource_ids
        )
    if phase is not None and type(phase) is not StorageObservationPhase:
        raise TransactionScopeError("Private ownership set has a foreign observation owner.")
    if phase is not None:
        registered = phase.session.ownership
        if (
            phase.session.transactions is not transactions
            or phase.session._connection is not connection
            or type(registered) is not type(store)
            or registered._transactions is not transactions
            or registered._connection is not connection
        ):
            raise TransactionScopeError("Private ownership set belongs to another participant.")
    if (
        phase is None
        and scope is None
        and dialect == "sqlite"
        and transactions._phase_guard is None
    ):
        if transactions._read_token is None or not connection.in_transaction:
            raise TransactionScopeError("Private ownership set requires an active read owner.")
        # Generic SQLite reads deliberately have no native transaction identity.
        # Preserve the original fresh scalar path; never retain or invent a proof.
        if resources:
            return tuple(
                None if (pair := store._get_owned(identity, principal)) is None else pair[1]
                for identity in resource_ids
            )
        return tuple(store.get_owned(identity, principal) for identity in resource_ids)
    metadata = None if phase is None else getattr(phase.session, "conversations", None)
    configuration = (
        None
        if metadata is None
        else private_metadata_namespace(metadata).get("_PRIVATE_SESSION_READERS")
    )
    fixed = (
        phase is not None
        and scope is None
        and configuration is not None
        and getattr(metadata, "_ownership", None) is store
        and all(globals().get(name) is value for name, value in _OWNERSHIP_READ_PROGRAM)
        and private_session_readers_current(metadata, configuration)
    )
    witness = (
        (phase.read_checkpoint(scope) if fixed else phase.checkpoint(scope))
        if phase is not None
        else transactions._observation_witness()
        if scope is None
        else transactions.phase_checkpoint(scope)
    )
    if witness is None:
        raise TransactionScopeError("Private ownership set requires its original native owner.")
    coordinates = principal.principal_id, principal.private_space_id
    exclusions = import_module(f"branespace.data_layer.{dialect}.runtime.exclusions")
    excluded = set(exclusions.excluded_conversation_ids(connection, transactions))
    selected = tuple(value for value in resource_ids if value not in excluded)
    found = {}
    if selected:
        bind = (
            (lambda name: ":" + name)
            if dialect in ("sqlite", "oracle")
            else (lambda name: "%(" + name + ")s")
        )
        values = {"owned_" + str(index): value for index, value in enumerate(selected)}
        wanted = ",".join(bind(name) for name in values)
        values.update(principal=coordinates[0], space=coordinates[1])
        table = (
            "[__core__].resource_ownerships" if dialect == "sqlserver" else "resource_ownerships"
        )
        sql = (
            f"SELECT * FROM {table} WHERE resource_id IN ({wanted}) "
            f"AND principal_id={bind('principal')} AND private_space_id={bind('space')}"
        )
        if dialect in ("sqlite", "postgresql"):
            cursor = connection.execute(sql, values)
            try:
                records = tuple(dict(row) for row in cursor)
            finally:
                cursor.close()
        else:
            records = import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
                connection, sql, values
            )
        for row in records:
            fact = ResourceOwnership(**row)
            if (
                fact.resource_id not in selected
                or fact.resource_id in found
                or (fact.principal_id, fact.private_space_id) != coordinates
            ):
                raise ResourceAuthorityError("Private ownership set is contradictory.")
            found[fact.resource_id] = fact
        if found:
            branes = store._require_ownership_facts(tuple(found.values()))
            if resources:
                found = dict(zip(found, branes, strict=True))
    if (
        store._connection is not connection
        or store._transactions is not transactions
        or transactions._connection is not connection
        or (principal.principal_id, principal.private_space_id) != coordinates
        or getattr(transactions, "_storage_phase", None) is not phase
    ):
        raise TransactionScopeError("Private ownership set replaced its original owner.")
    if phase is not None:
        if (
            fixed
            and all(globals().get(name) is value for name, value in _OWNERSHIP_READ_PROGRAM)
            and private_session_readers_current(metadata, configuration)
        ):
            phase.require_read_unchanged(scope, witness)
        else:
            phase.require_unchanged(scope, witness)
    elif scope is None:
        if transactions._observation_witness() != witness:
            raise TransactionScopeError("Private ownership set changed its original observation.")
    else:
        transactions.require_phase_unchanged(scope, witness)
    return tuple(found.get(identity) for identity in resource_ids)


_OWNERSHIP_READ_PROGRAM = tuple(
    (name, value) for name, value in tuple(globals().items()) if callable(value)
)
