"""Prompt-owned canonical ceremony derivations with fresh direct authority rows.

Only inert records are retained. A hit reads the exact current head, consent,
operation and custody rows. Complete dependency proof covers canonical witnesses;
no issued phase, permission decision, native witness or reducer is retained.
"""

from dataclasses import dataclass
from types import MethodType

from branespace.data_layer.common.authorization_journal.ceremony.acquisition import current
from branespace.data_layer.common.authorization_journal.ceremony.projection import codec, schema
from branespace.data_layer.common.authorization_journal.ceremony.projection import (
    graph as graph_module,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
    CurrentCeremonyGraph,
)
from branespace.data_layer.common.authorization_journal.source.inputs import (
    current_input_program as _RESOURCE_PROGRAM,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    eligible_fixed_observation,
    read_phase_authority,
    read_prompt_authorization,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    fixed_writer_reads_excluded,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_TABLES = (
    schema.HEAD,
    schema.OPERATION,
    schema.APPROVAL,
    schema.EFFECT,
    schema.CUSTODY,
    schema.DISCONNECT,
)
# Capture the finite lookup list once. Every visit checks those exact bindings,
# without rebuilding/sorting module and class dictionaries on the hot path.
_READERS = tuple(
    (vars(owner), name, value)
    for owner in (current, codec, graph_module, CurrentCeremonyGraph)
    for name, value in vars(owner).items()
    if callable(value)
)
_MAX_GUARD_ROWS = 256


@dataclass(frozen=True, slots=True)
class DirectGuard:
    statement: str
    parameters: tuple
    fields: tuple
    expected: tuple
    part: tuple


@dataclass(frozen=True, slots=True)
class CeremonyClosure:
    authorization_id: str
    state: object
    rows: dict
    events: dict
    graph: dict
    guard: DirectGuard | None


@dataclass(frozen=True, slots=True)
class _CurrentSeed:
    authorization_id: str
    state: object
    rows: dict


@dataclass(frozen=True, slots=True)
class ResourceGuardKeys:
    """Bound locators only. The native reader supplies all values at the next boundary."""

    keys: tuple
    roots: object
    coordinate: tuple
    plugin_ids: tuple | None


def ordinary_decoders():
    return all(namespace.get(name) is original for namespace, name, original in _READERS)


def _scalars(values):
    if any(type(value) not in (type(None), str, int, float, bool, bytes) for value in values):
        raise AuthorizationCeremonyUnavailable
    return tuple(
        (type(value).__name__, value.hex() if type(value) is float else value) for value in values
    )


def prepare_guard(rows, *, bind, dialect):
    """Compile one bounded key-set statement from already acquired raw scalars.

    A larger valid closure remains on the ordinary fresh path. The limit is a
    retention eligibility bound and never an additional admission decision.
    Canonical events/graphs are covered by the complete dependency proof; their
    decoded payloads are not re-encoded and mistaken for original stored bytes.
    """
    keys = tuple((table, key) for table in _TABLES for key in sorted(rows[table]))
    if not keys or len(keys) > _MAX_GUARD_ROWS:
        return None
    statement, parameters, fields, part = _guard_query(keys, bind, dialect)
    expected = tuple(
        sorted(
            (
                (table, key),
                _scalars(tuple(rows[table][key][field] for field in schema.COLUMNS[table])),
            )
            for table, key in keys
        )
    )
    return DirectGuard(statement, parameters, fields, expected, part)


def _guard_query(keys, bind, dialect):
    parameters, selected, columns, joins, fields = [], [], [], [], []
    suffix = " FROM dual" if dialect == "oracle" else ""
    for index, (table, key) in enumerate(keys):
        name = f"ceremony_guard_{index}"
        parameters.append((name, key))
        selected.append(f"SELECT '{table}' AS record_role,{bind(name)} AS record_key" + suffix)
    for index, table in enumerate(_TABLES):
        alias, names = f"g{index}", schema.COLUMNS[table]
        fields.append((table, tuple(f"{alias}_{name}" for name in names)))
        columns.extend(f"{alias}.{name} AS {alias}_{name}" for name in names)
        joins.append(
            f"LEFT JOIN {table} {alias} ON k.record_role='{table}' "
            f"AND {alias}.{schema.PRIMARY_KEYS[table]}=k.record_key"
        )
    statement = (
        "WITH ceremony_guard_keys AS ("
        + " UNION ALL ".join(selected)
        + ") SELECT k.record_role,k.record_key,"
        + ",".join(columns)
        + " FROM ceremony_guard_keys k "
        + " ".join(joins)
    )
    # The fixed resource owner joins this guard to its fresh authority row set,
    # retaining one statement visibility cut on SQLite/PostgreSQL.
    part = (
        ("ceremony_guard_keys AS (" + " UNION ALL ".join(selected) + ")",),
        (
            "SELECT 'guard_' || record_role AS record_role,record_key,NULL AS record_position "
            "FROM ceremony_guard_keys"
            if dialect not in ("mysql", "sqlserver")
            else "SELECT CONCAT('guard_',record_role) AS record_role,record_key,NULL AS record_position "
            "FROM ceremony_guard_keys",
        ),
        tuple(columns),
        tuple(join.replace("k.record_role='", "k.record_role='guard_") for join in joins),
        dict(parameters),
    )
    return statement, tuple(parameters), tuple(fields), part


def guard_current(guard, *, read):
    """Fresh direct authority; holes, duplicates and scalar-type drift fail equality."""
    records = read(guard.statement, dict(guard.parameters), _MAX_GUARD_ROWS)
    return guard_records(guard, records)


def guard_records(guard, records, *, prefix=""):
    if len(records) != len(guard.expected):
        return False
    fields, seen, values = dict(guard.fields), set(), []
    for row in records:
        role = row["record_role"]
        if prefix and not role.startswith(prefix):
            return False
        key = role.removeprefix(prefix), row["record_key"]
        if key in seen or key[0] not in fields:
            return False
        seen.add(key)
        values.append((key, _scalars(tuple(row[name] for name in fields[key[0]]))))
    return tuple(sorted(values)) == guard.expected


def decode_closure(rows, events, graph, *, bind, dialect):
    if not rows[schema.HEAD]:
        return None
    if len(rows[schema.HEAD]) != 1:
        raise AuthorizationCeremonyUnavailable
    authorization_id = next(iter(rows[schema.HEAD]))
    state = codec.decode_state(rows, events, authorization_id=authorization_id)

    def denied(*_args, **_kwargs):
        raise AuthorizationCeremonyUnavailable

    CurrentCeremonyGraph(None, read=denied, bind=denied, dialect=dialect).validate(
        state, facts=graph
    )
    return CeremonyClosure(
        authorization_id,
        state,
        rows,
        events,
        graph,
        prepare_guard(rows, bind=bind, dialect=dialect),
    )


def _stable_guard_cut(session):
    # Both statements ran through the original registered reader. A fixed
    # snapshot or all-writer exclusion makes the direct guard's visibility cut
    # identical to the one that supplied its canonical provenance.
    transactions = getattr(session, "transactions", None)
    phase = getattr(transactions, "_storage_phase", None)
    if (
        phase is None
        or getattr(phase, "session", None) is not session
        or (
            type(phase) is not StorageObservationPhase
            and eligible_fixed_observation(transactions) is not phase
        )
    ):
        return False
    phase.require_scope(phase.scope)
    return phase.scope is None or fixed_writer_reads_excluded(session)


def invocation_resource_parts(session, *, dialect):
    """Join a known remote recipient's direct rows to the fresh invocation-parent read."""
    from branespace.data_layer.common.authorization_journal.source.inputs import (
        InputRoots,
        current_input_program,
    )

    phase = session.transactions._storage_phase
    if type(phase) is not StorageObservationPhase or not _stable_guard_cut(session):
        return None
    readback = phase.observation.tool_readback
    target = getattr(getattr(readback, "selection", None), "catalog", None)
    owner = getattr(session, "_prompt_observations", None)
    locator = getattr(owner, "_catalog_resource_keys", None)
    if (
        target is None
        or current_input_program is not _RESOURCE_PROGRAM
        or type(locator) is not ResourceGuardKeys
        or type(locator.roots) is not InputRoots
        or target[1] != locator.roots.connection_id
        or locator.roots.source_id not in (None, target[0])
        or type(locator.coordinate) is not tuple
        or len(locator.coordinate) != 2
        or any(type(value) is not str for value in locator.coordinate)
        or type(locator.keys) is not tuple
        or not 0 < len(locator.keys) <= _MAX_GUARD_ROWS
        or any(
            type(pair) is not tuple
            or len(pair) != 2
            or type(pair[0]) is not str
            or pair[0] not in _TABLES
            or type(pair[1]) is not str
            for pair in locator.keys
        )
    ):
        return None
    bind = (
        (lambda key: ":" + key)
        if dialect in ("sqlite", "oracle")
        else (lambda key: "%(" + key + ")s")
    )
    guard = _guard_query(locator.keys, bind, dialect)[3]
    source, _, maximum = current_input_program(
        locator.roots,
        bind=bind,
        dialect=dialect,
        catalog_coordinate=locator.coordinate,
        include_recipient=True,
    )
    parts = (guard, source)
    if locator.plugin_ids is not None:
        from branespace.data_layer.common.authorization_journal.phase import activation

        lifecycle = activation.invocation_query_part(
            session, locator.plugin_ids, bind=bind, dialect=dialect
        )
        if lifecycle is None:
            return None
        parts += (lifecycle,)
        maximum += len(locator.plugin_ids)
    return locator, parts, len(locator.keys) + maximum


def separate_invocation_resource(phase, prepared, rows, cut):
    locator, parts, bound = prepared
    fields = (
        "record_role",
        "record_key",
        "record_position",
        *(field.rsplit(" AS ", 1)[1] for part in parts for field in part[2]),
    )
    graph, resource = [], []
    for row in rows:
        if row["record_role"].startswith(("guard_", "input_", "catalog_", "activation_")):
            resource.append({name: row[name] for name in fields})
        else:
            graph.append(row)
    phase.require_read_unchanged(phase.scope, cut)
    if len(resource) <= bound:
        phase._invocation_resource_rows = locator, cut, tuple(resource)
    return graph


def _guard_with_resource_source(projection, session, closure):
    """Read the direct guard and its approved registration in the same native snapshot."""
    from branespace.data_layer.common.authorization_journal.source.input_query import (
        catalog_source_rows,
    )
    from branespace.data_layer.common.authorization_journal.source.inputs import (
        InputRoots,
        catalog_rows_key,
        current_input_program,
    )
    from branespace.data_layer.common.transactions.admission_rows import phase_record_observations
    from branespace.data_layer.common.transactions.query_parts import statement

    phase = session.transactions._storage_phase
    if (
        not _stable_guard_cut(session)
        or type(phase) is StorageObservationPhase
        and phase_record_observations(phase) is None
    ):
        return NotImplemented
    binding = closure.state.publications[2]
    if binding is None:
        return NotImplemented
    approvals = [
        item
        for item in closure.state.approvals.values()
        if item.digest == binding["ceremony_approval_digest"]
    ]
    if len(approvals) != 1:
        return NotImplemented
    try:
        parents = approvals[0].payload["parents"]
        registration = parents["registration_record"]
        roots = InputRoots(
            parents["connection_id"],
            registration["registration_id"],
            parents["registration_selection_id"],
            registration["origin"].get("remote_source_brane_id"),
        )
        coordinate = parents["authorization_profile_id"], closure.authorization_id
    except AttributeError, KeyError, TypeError, ValueError:
        # Older approvals may require the ordinary source owner's historical lookup.
        return NotImplemented
    dialect = projection._dialect
    source, standalone, maximum = current_input_program(
        roots,
        bind=projection._bind,
        dialect=dialect,
        catalog_coordinate=coordinate,
        include_recipient=True,
    )
    guard = closure.guard
    parts = (guard.part, source)
    bound = len(guard.expected) + maximum
    plugin_ids = getattr(phase, "_catalog_activation_selectors", None)
    if plugin_ids is not None:
        from branespace.data_layer.common.authorization_journal.phase import activation

        if activation.catalog_program_current():
            parts += (activation.query_parts(plugin_ids, bind=projection._bind, dialect=dialect),)
            bound += len(plugin_ids)
        else:
            plugin_ids = None
    keys = ResourceGuardKeys(tuple(key for key, _ in guard.expected), roots, coordinate, plugin_ids)
    owner = getattr(session, "_prompt_observations", None)
    if owner is not None and hasattr(owner, "_catalog_resource_keys"):
        owner._catalog_resource_keys = keys
    cut = phase.read_checkpoint(phase.scope)
    prior = getattr(phase, "_invocation_resource_rows", None)
    if (
        prior is not None
        and prior[:2] == (keys, cut)
        and current_input_program is _RESOURCE_PROGRAM
    ):
        rows = prior[2]
    else:
        query, params = statement(
            parts, dialect=dialect, maximum_rows=bound, independent_owners=True
        )
        rows = projection._read(query, params, bound + 1)
    phase.require_read_unchanged(phase.scope, cut)
    direct = [row for row in rows if row["record_role"].startswith("guard_")]
    if len(rows) > bound or not guard_records(guard, direct, prefix="guard_"):
        # A changed guard must be evaluated by its ordinary owner. An
        # overfull source cannot obscure missing or ambiguous authority rows.
        return NotImplemented
    if plugin_ids is not None:
        activation_names = (
            "record_role",
            "record_key",
            "record_position",
            *(column.rsplit(" AS ", 1)[-1] for column in parts[-1][2]),
        )
        activation_rows = tuple(
            {name: row[name] for name in activation_names}
            for row in rows
            if row["record_role"] == "activation_current"
        )
        # Only the selected lifecycle reader may consume these raw rows at this exact cut.
        phase._catalog_activation_rows = session.lifecycle, plugin_ids, cut, activation_rows
    source_rows = catalog_source_rows(
        row for row in rows if not row["record_role"].startswith(("guard_", "activation_"))
    )
    key = catalog_rows_key(dialect, standalone, source[4], maximum)
    read_phase_authority(session.transactions, session._connection, key, lambda: source_rows)
    guard_fields = dict(guard.fields)
    direct_rows = []
    for row in direct:
        role = row["record_role"].removeprefix("guard_")
        direct_rows.append(
            {
                "record_role": role,
                "record_key": row["record_key"],
                **{name: row[name] for name in guard_fields[role]},
            }
        )
    return tuple(direct_rows)


def read_prompt_current(
    projection,
    session,
    observations,
    authorization_id,
    operation_id,
    selectors,
    *,
    resource_source=False,
):
    """Share provenance below temporary journal instances, never authority decisions."""
    loaded = False

    def acquire():
        nonlocal loaded
        loaded = True
        rows, events, graph = current.load(
            authorization_id,
            operation_id,
            read=projection._read,
            event=projection._event,
            bind=projection._bind,
            dialect=projection._dialect,
            **selectors,
        )
        return decode_closure(
            rows, events, graph, bind=projection._bind, dialect=projection._dialect
        )

    event = projection._event
    decoder = event.__func__ if type(event) is MethodType else event
    key = (
        "oauth_ceremony_closure",
        projection._dialect,
        decoder,
        authorization_id,
        operation_id,
        tuple(sorted(selectors.items())),
    )
    closure = read_prompt_authorization(
        session,
        observations,
        key,
        acquire,
        retain=lambda value: value is not None and value.guard is not None,
    )
    if closure is None:
        return None
    if not loaded:

        def read_guard(statement, parameters, maximum_rows):
            def acquire_guard():
                if resource_source:
                    together = _guard_with_resource_source(projection, session, closure)
                    if together is not NotImplemented:
                        return together
                return projection._read(statement, parameters, maximum_rows)

            return read_phase_authority(
                session.transactions,
                session._connection,
                ("ceremony_guard", projection._dialect, statement, tuple(parameters.items())),
                acquire_guard,
            )

        if not guard_current(closure.guard, read=read_guard):
            observations.discard_prompt_facts()
            closure = acquire()
        elif not _stable_guard_cut(session):
            # READ COMMITTED native writers can observe another commit between
            # the initial clock and the direct guard. Confirm the dependency
            # after that guard; changed/absent proof takes ordinary acquisition.
            closure = read_prompt_authorization(
                session,
                observations,
                key,
                acquire,
                retain=lambda value: value is not None and value.guard is not None,
            )
    if closure is None:
        return None
    # A reducer needs its own mutable state/row containers. Canonical graph,
    # event inventory and compiled guard are private proof backing, not inputs
    # to that reducer, and must not be copied again on every ordinary visit.
    state, rows = detached((closure.state, closure.rows))
    return _CurrentSeed(closure.authorization_id, state, rows)
