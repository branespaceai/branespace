"""Prompt-owned canonical ceremony derivations with fresh direct authority rows.

Only inert records are retained. A hit reads the exact current head, consent,
operation and custody rows. Complete dependency proof covers canonical witnesses;
no issued phase, permission decision, native witness or reducer is retained.
"""

from dataclasses import dataclass
from types import MethodType

from branespace.data_layer.authorization_journal.ceremony.acquisition import current
from branespace.data_layer.authorization_journal.ceremony.projection import codec, schema
from branespace.data_layer.authorization_journal.ceremony.projection import graph as graph_module
from branespace.data_layer.authorization_journal.ceremony.projection.graph import (
    CurrentCeremonyGraph,
)
from branespace.data_layer.transactions.canonical_commands import (
    read_phase_authority,
    read_prompt_authorization,
)
from branespace.data_layer.transactions.observations import detached, fixed_writer_reads_excluded
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)

_TABLES = (schema.HEAD, schema.OPERATION, schema.APPROVAL, schema.EFFECT,
           schema.CUSTODY, schema.DISCONNECT)
# Capture the finite lookup list once. Every visit checks those exact bindings,
# without rebuilding/sorting module and class dictionaries on the hot path.
_READERS = tuple((vars(owner), name, value)
    for owner in (current, codec, graph_module, CurrentCeremonyGraph)
    for name, value in vars(owner).items() if callable(value))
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


def ordinary_decoders():
    return all(namespace.get(name) is original for namespace, name, original in _READERS)


def _scalars(values):
    if any(type(value) not in (type(None), str, int, float, bool, bytes) for value in values):
        raise AuthorizationCeremonyUnavailable
    return tuple((type(value).__name__, value.hex() if type(value) is float else value)
                 for value in values)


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
    parameters, selected, columns, joins, fields, expected = [], [], [], [], [], []
    suffix = " FROM dual" if dialect == "oracle" else ""
    for index, (table, key) in enumerate(keys):
        name = f"ceremony_guard_{index}"
        parameters.append((name, key))
        selected.append(f"SELECT '{table}' AS record_role,{bind(name)} AS record_key" + suffix)
        expected.append(((table, key), _scalars(tuple(rows[table][key][field]
                                                     for field in schema.COLUMNS[table]))))
    for index, table in enumerate(_TABLES):
        alias, names = f"g{index}", schema.COLUMNS[table]
        fields.append((table, tuple(f"{alias}_{name}" for name in names)))
        columns.extend(f"{alias}.{name} AS {alias}_{name}" for name in names)
        joins.append(f"LEFT JOIN {table} {alias} ON k.record_role='{table}' "
                     f"AND {alias}.{schema.PRIMARY_KEYS[table]}=k.record_key")
    statement = ("WITH ceremony_guard_keys AS (" + " UNION ALL ".join(selected)
                 + ") SELECT k.record_role,k.record_key," + ",".join(columns)
                 + " FROM ceremony_guard_keys k " + " ".join(joins))
    # The fixed resource owner joins this guard to its fresh authority row set,
    # retaining one statement visibility cut on SQLite/PostgreSQL.
    part = (("ceremony_guard_keys AS (" + " UNION ALL ".join(selected) + ")",),
            ("SELECT 'guard_' || record_role AS record_role,record_key,NULL AS record_position "
             "FROM ceremony_guard_keys" if dialect not in ("mysql", "sqlserver") else
             "SELECT CONCAT('guard_',record_role) AS record_role,record_key,NULL AS record_position "
             "FROM ceremony_guard_keys",),
            tuple(columns), tuple(join.replace("k.record_role='", "k.record_role='guard_")
                                  for join in joins), dict(parameters))
    return DirectGuard(statement, tuple(parameters), tuple(fields), tuple(sorted(expected)), part)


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

    CurrentCeremonyGraph(None, read=denied, bind=denied, dialect=dialect).validate(state, facts=graph)
    return CeremonyClosure(authorization_id, state, rows, events, graph,
                           prepare_guard(rows, bind=bind, dialect=dialect))


def _stable_guard_cut(session):
    # Both statements ran through the original registered reader. A fixed
    # snapshot or all-writer exclusion makes the direct guard's visibility cut
    # identical to the one that supplied its canonical provenance.
    phase = getattr(session.transactions, "_storage_phase", None)
    if type(phase) is not StorageObservationPhase or phase.session is not session:
        return False
    phase.require_scope(phase.scope)
    return phase.scope is None or fixed_writer_reads_excluded(session)


def read_prompt_current(projection, session, observations, authorization_id, operation_id, selectors):
    """Share provenance below temporary journal instances, never authority decisions."""
    loaded = False

    def acquire():
        nonlocal loaded
        loaded = True
        rows, events, graph = current.load(authorization_id, operation_id,
            read=projection._read, event=projection._event, bind=projection._bind,
            dialect=projection._dialect, **selectors)
        return decode_closure(rows, events, graph, bind=projection._bind, dialect=projection._dialect)

    event = projection._event
    decoder = event.__func__ if type(event) is MethodType else event
    key = ("oauth_ceremony_closure", projection._dialect, decoder,
           authorization_id, operation_id, tuple(sorted(selectors.items())))
    closure = read_prompt_authorization(session, observations, key, acquire,
        retain=lambda value: value is not None and value.guard is not None)
    if closure is None:
        return None
    if not loaded:
        def read_guard(statement, parameters, maximum_rows):
            return read_phase_authority(session.transactions, session._connection,
                ("ceremony_guard", projection._dialect, statement, tuple(parameters.items())),
                lambda: projection._read(statement, parameters, maximum_rows))

        if not guard_current(closure.guard, read=read_guard):
            observations.discard_prompt_facts()
            closure = acquire()
        elif not _stable_guard_cut(session):
            # READ COMMITTED native writers can observe another commit between
            # the initial clock and the direct guard. Confirm the dependency
            # after that guard; changed/absent proof takes ordinary acquisition.
            closure = read_prompt_authorization(session, observations, key, acquire,
                retain=lambda value: value is not None and value.guard is not None)
    if closure is None:
        return None
    # A reducer needs its own mutable state/row containers. Canonical graph,
    # event inventory and compiled guard are private proof backing, not inputs
    # to that reducer, and must not be copied again on every ordinary visit.
    state, rows = detached((closure.state, closure.rows))
    return _CurrentSeed(closure.authorization_id, state, rows)
