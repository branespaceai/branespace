"""Fresh custom-source heads beside prompt-retained canonical provenance."""

from functools import lru_cache

from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.observations import (
    detached,
    fixed_writer_reads_excluded,
    native_readers_match,
    read_graph_observation,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    read_observed_record,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.remote_sources import RemoteSourcePersistenceError

from .input_query import _bounded, _constant
from .provenance import provenance_dependencies, provenance_readers_match
from .remote_graph import SOURCE_GRAPH_PROGRAM, SourceGraphFacts
from .selection_history import _bind, _rows

_FIELDS = (
    "source_brane_id",
    "revision",
    "state",
    "content_json",
    "content_digest",
    "connection_id",
    "connection_created_event_id",
    "source_binding_digest",
    "source_event_id",
    "relation_event_id",
)
_EVENT = ("id", "sequence", "event_type", "actor_id", "source", "payload_json", "created_at")


def source_dependencies(implementations):
    return ImplementationBindings(
        (*provenance_dependencies(implementations, read_prompt_source), *SOURCE_GRAPH_PROGRAM)
    )


@lru_cache(maxsize=5)
def _query(dialect):
    identity = _bind(dialect, "source_identity")
    heads = _bounded(
        "SELECT id FROM events WHERE remote_source_id=" + identity + " ORDER BY sequence DESC",
        4,
        dialect,
    )
    return (
        "WITH source_key AS ("
        + _constant("SELECT " + identity + " AS source_identity", dialect)
        + "),source_heads AS ("
        + heads
        + ") SELECT "
        + ",".join("p." + name + " AS source_" + name for name in _FIELDS)
        + ","
        + ",".join("e." + name + " AS event_" + name for name in _EVENT)
        + " FROM source_key k LEFT JOIN agent_tool_remote_sources p ON p.source_brane_id=k.source_identity "
        "LEFT JOIN source_heads h ON 1=1 LEFT JOIN events e ON e.id=h.id ORDER BY e.sequence DESC"
    )


def _fresh_head(store, identity, dialect):
    rows = read_observed_record(
        store,
        participant="remote_sources",
        key=("current_head", identity),
        read=lambda: _read_head(store, identity, dialect),
    )
    return tuple(tuple((type(value), value) for value in row) for row in rows)


def _acquired_head(store, identity, rows):
    observed = read_observed_record(
        store, participant="remote_sources", key=("current_head", identity), read=lambda: rows
    )
    # The complete cold graph already acquired the head in this exact cut.
    # Make that witness available to later validators of the same native phase.
    if tuple(tuple((type(value), value) for value in row) for row in observed) != tuple(
        tuple((type(value), value) for value in row) for row in rows
    ):
        raise RemoteSourcePersistenceError("remote_source_current_evidence_changed")


def _read_head(store, identity, dialect):
    rows = tuple(_rows(store._connection, _query(dialect), {"source_identity": identity}, dialect))
    if not rows or len(rows) > 4:
        raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")
    fields = tuple("source_" + name for name in _FIELDS) + tuple("event_" + name for name in _EVENT)
    result = tuple(tuple(row[name] for name in fields) for row in rows)
    if any(type(value) not in (type(None), str, int, bytes) for row in result for value in row):
        raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")
    return result


def read_prompt_source(store, identity, read, *, implementations, dependencies, dialect):
    """Reuse canonical graphs and this unchanged native phase's current rows."""
    transactions = store._transactions
    phase = transactions._storage_phase
    registered = (
        phase.graph_participant("remote_sources")
        if type(phase) is StorageObservationPhase
        else None
    )
    if not provenance_readers_match(dependencies):
        return read()

    def acquire():
        return read_graph_observation(
            store,
            ("source", identity),
            read,
            participant="remote_sources",
            implementations=implementations,
        )

    if type(phase) is not StorageObservationPhase:
        return acquire()
    owners = (store, store._events, store._branes, store._relations)
    if not native_readers_match(owners, implementations, store._connection):
        return read()
    session = phase.session
    if (
        session.transactions is not transactions
        or session._connection is not store._connection
        or any(
            getattr(reader, "_transactions", None) is not None
            and reader._transactions is not transactions
            for reader in owners
        )
    ):
        raise TransactionScopeError("Remote source provenance belongs to another native owner.")
    phase.require_scope(phase.scope)
    if registered is not store:
        from branespace.data_layer.common.transactions.observations import same_graph_participants

        if (
            phase.scope is None or fixed_writer_reads_excluded(session)
        ) and same_graph_participants(store, registered, implementations):
            return registered.get(identity)
        return acquire()
    # Ordinary READ COMMITTED writers have only a local mutation witness.
    # Neither a phase graph hit nor its head may stand in for a new statement
    # after another writer commits. Protected SQLite/Oracle owners prove the
    # stronger exclusion explicitly; every other writer takes a fresh rowset.
    if phase.scope is not None and not fixed_writer_reads_excluded(session):
        return read()
    observed = getattr(session, "_prompt_observations", None)
    if observed is None:
        return acquire()
    acquired = False

    def fresh_graph():
        nonlocal acquired
        facts = store._read_current(identity, _with_head=True)
        if type(facts) is SourceGraphFacts:
            acquired = True
        return facts

    def complete():
        facts = read_graph_observation(
            store,
            ("source_facts", identity),
            fresh_graph,
            participant="remote_sources",
            implementations=implementations,
        )
        if acquired and type(facts) is SourceGraphFacts:
            # Graph acquisition temporarily owns its own read records. Publish
            # the exact acquired head only after that nested owner has exited.
            _acquired_head(store, identity, facts.head_rows)
        return facts

    facts = observed.read_in_session(
        session,
        ("catalog.source", type(store), identity),
        complete,
        dependency="catalog",
        retain=lambda value: type(value) is SourceGraphFacts and value.source is not None,
        allow_snapshot_result=True,
    )
    if facts is NotImplemented:
        return acquire()
    if type(facts) is not SourceGraphFacts:
        raise RemoteSourcePersistenceError("remote_source_current_evidence_invalid")
    if not acquired:
        expected = tuple(tuple((type(value), value) for value in row) for row in facts.head_rows)
        if _fresh_head(store, identity, dialect) != expected:
            # A current witness never adopts an older retained source. The
            # ordinary complete validator decides the newly observed state.
            return read()
    # Detach only the small source DTO, never its canonical graph closure.
    return detached(facts.source)
