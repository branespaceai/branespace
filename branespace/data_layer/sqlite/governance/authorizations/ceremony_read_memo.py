"""Bounded pure OAuth reconstruction; current permissions and graph repairs stay fresh."""

import sqlite3
from bisect import bisect_left
from collections import defaultdict
from copy import copy
from json import dumps

from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ordinary_projection,
)
from branespace.data_layer.sqlite.database._dependency_memo import (
    _DependencyMemo,
    _detached,
    _Entry,
    _matches,
    _ReplayReader,
    _size,
    _typed,
    _Uncacheable,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

from .ceremony_graph import AuthorizationCeremonyGraph

_memo = _DependencyMemo(
    maximum_queries=4096,
    maximum_entry_bytes=16 * 1024 * 1024,
    maximum_total_bytes=64 * 1024 * 1024,
    # Lookup, whole snapshot and fold checkpoint share the same 64 MiB budget.
    # Keep the former capacity of eight authorization histories.
    maximum_entries=24,
)

# These exact SELECTs belong to refresh and metadata_effects. A changed query
# falls back to ordinary renewal; batching never interprets arbitrary SQL.
_GRANT_READ = (
    "SELECT sequence, event_type, source, payload_json FROM events WHERE sequence < ? "
    "AND event_type IN (?, ?) AND json_extract(payload_json, '$.caller_plugin_id') = ? "
    "AND json_extract(payload_json, '$.capability_name') = ? "
    "AND json_extract(payload_json, '$.risk_class') = ? "
    "AND json_extract(payload_json, '$.authority_scope_schema_id') = ? "
    "AND json_extract(payload_json, '$.authority_scope_digest') = ? "
    "ORDER BY sequence DESC LIMIT 1"
)
_GRANT_BATCH = _GRANT_READ.replace("ORDER BY sequence DESC LIMIT 1", "ORDER BY sequence LIMIT ?")
_EFFECT_READ = (
    "SELECT id FROM events WHERE event_type = ? "
    "AND json_extract(payload_json, '$.effect_id') = ? LIMIT 2"
)
_EFFECT_BATCH = (
    "SELECT id, json_extract(payload_json, '$.effect_id') AS effect_id FROM events "
    "WHERE event_type = ? AND json_extract(payload_json, '$.effect_id') "
    "IN (SELECT value FROM json_each(?)) ORDER BY sequence LIMIT ?"
)
_MAX_BATCH_ROWS = 8192
_MAX_BATCH_PARAMETER_BYTES = 1024 * 1024
_MAX_BATCH_BYTES = 16 * 1024 * 1024
_FACTS_READ = (
    "SELECT * FROM events WHERE json_extract(payload_json, '$.authorization_id') = ? "
    "OR json_extract(payload_json, '$.operation_record.authorization_id') = ? ORDER BY sequence"
)


def replayed_fact_prefix(journal, authorization_id):
    """Reuse parsed Events after renewing their complete typed SQL prefix.

    The ordinary whole-result entry already retains these private Events and
    their witness. This adds no cache and carries no authority verdict forward.
    The caller still validates its full graph and all external dependencies.
    """
    from .ceremonies import SQLiteAuthorizationCeremonyStore, replay_ceremony

    reader = journal._db
    if (
        type(journal) is not SQLiteAuthorizationCeremonyStore
        or type(reader) is not _ReplayReader
        or not reader.cacheable
    ):
        return None
    key = (_FACTS_READ, _typed((authorization_id, authorization_id)))
    current = reader.reads.get(key)
    saved = _memo.get((authorization_id, replay_ceremony))
    if current is None or saved is None:
        return None
    previous = next((value for query, value in saved.reads if query == key), None)
    facts = saved.result[1]
    if (
        previous is None
        or current[0] != previous[0]
        or len(facts) != len(previous[1])
        or current[1][: len(facts)] != previous[1]
    ):
        return None
    return _detached(facts)


def _grant_matches(connection, group):
    parameters = group[0][0][1][1:]
    cutoff = max(item[0][1][0][1] for item in group)
    cursor = connection.execute(
        _GRANT_BATCH, (cutoff, *(value for _, value in parameters), _MAX_BATCH_ROWS + 1)
    )
    try:
        columns = cursor.description
        rows, size = [], 0
        for row in cursor:
            observed = _typed(row)
            size += _size(observed)
            if size > _MAX_BATCH_BYTES:
                raise _Uncacheable
            rows.append(observed)
    finally:
        cursor.close()
    if len(rows) > _MAX_BATCH_ROWS or any(row[0][0] is not int for row in rows):
        raise _Uncacheable
    sequences = [row[0][1] for row in rows]
    for (_, parameters), (expected_columns, expected_rows) in group:
        position = bisect_left(sequences, parameters[0][1]) - 1
        actual = () if position < 0 else (rows[position],)
        if columns != expected_columns or actual != expected_rows:
            return False
    return True


def _effect_matches(connection, group):
    wanted = {item[0][1][1][1] for item in group}
    # Bound the JSON parameter before serialization, including control escapes
    # and surrogate pairs. Oversize selectors retain ordinary individual reads.
    if 2 + sum(3 + len(value) * (6 if value.isascii() else 12) for value in wanted) > (
        _MAX_BATCH_PARAMETER_BYTES
    ):
        raise _Uncacheable
    cursor = connection.execute(
        _EFFECT_BATCH,
        (group[0][0][1][0][1], dumps(sorted(wanted)), _MAX_BATCH_ROWS + 1),
    )
    try:
        columns = cursor.description[:1]
        found, size = defaultdict(list), 0
        for count, row in enumerate(cursor, start=1):
            observed = _typed(row)
            size += _size(observed)
            if count > _MAX_BATCH_ROWS or size > _MAX_BATCH_BYTES or observed[1][0] is not str:
                raise _Uncacheable
            found[observed[1][1]].append(observed[:1])
    finally:
        cursor.close()
    return all(
        columns == expected_columns and tuple(found[parameters[1][1]]) == expected_rows
        for (_, parameters), (expected_columns, expected_rows) in group
    )


def _renew_history(connection, reads):
    """Renew equivalent historical rows, including every original cutoff.

    Grant and revocation history is read once per exact selector. Effect identity
    reads include foreign histories, so newly duplicated IDs still invalidate a
    result. No live grant/currentness decision is retained here.
    """
    grants, effects, ordinary = defaultdict(list), defaultdict(list), []
    for item in reads:
        (sql, parameters), (_, rows) = item
        if (
            sql == _GRANT_READ
            and len(parameters) == 8
            and parameters[0][0] is int
            and all(kind is str for kind, _ in parameters[1:])
        ):
            grants[parameters[1:]].append(item)
        elif (
            sql == _EFFECT_READ
            and len(parameters) == 2
            and all(kind is str for kind, _ in parameters)
            and len(rows) == 1
        ):
            effects[parameters[0]].append(item)
        else:
            ordinary.append(item)
    try:
        if not _matches(connection, ordinary):
            return False
        return all(_grant_matches(connection, group) for group in grants.values()) and all(
            _effect_matches(connection, group) for group in effects.values()
        )
    except sqlite3.Error, _Uncacheable:
        # A broader read can encounter malformed older rows a LIMIT 1 query
        # would never visit. Keep the original queries' exact failure behavior.
        return _matches(connection, reads)


def _ordinary_journal(journal, *, _history=False):
    # Custom readers and instance adapters retain their ordinary call semantics.
    from .ceremonies import SQLiteAuthorizationCeremonyStore

    return (
        type(journal) is SQLiteAuthorizationCeremonyStore
        and set(vars(journal))
        == {
            "_db",
            "_transactions",
            "_read_scope",
            "_parents",
            "_decision",
            "_start",
            "_events",
            "_graph",
            "_projection",
        }
        and type(native_sqlite_connection(journal._db)) is sqlite3.Connection
        and type(journal._events) is SQLiteEventStore
        and vars(journal._events) == {"_connection": journal._db, "_transactions": None}
        and type(journal._graph) is AuthorizationCeremonyGraph
        and journal._graph._db is journal._db
        and journal._graph.for_replay() is not journal._graph
        and ordinary_projection(journal, dialect="sqlite", event=event_from_row, _history=_history)
    )


def _recorded(journal, connection, *, repair=False):
    recorded = copy(journal)
    recorded._db = connection
    # Repair must use its original write connection after the pure fold completes.
    recorded._graph = journal._graph if repair else AuthorizationCeremonyGraph(connection)
    recorded._events = SQLiteEventStore(connection)
    return recorded


def history_dependencies(journal, facts):
    """Use the original exact owner even when its existing memo records reads."""
    original = journal
    if type(journal._db) is _ReplayReader:
        original = journal._projection._journal
        if (
            type(journal) is not type(original)
            or set(vars(journal)) != set(vars(original))
            or journal._db._connection is not original._db
            or any(
                getattr(journal, name) is not getattr(original, name)
                for name in vars(original)
                if name not in {"_db", "_events", "_graph"}
            )
            or type(journal._events) is not SQLiteEventStore
            or vars(journal._events) != {"_connection": journal._db, "_transactions": None}
            or (
                journal._graph is not original._graph
                and (
                    type(journal._graph) is not AuthorizationCeremonyGraph
                    or journal._graph._db is not journal._db
                    or journal._graph.for_replay() is journal._graph
                )
            )
        ):
            return journal
    if not _ordinary_journal(original, _history=True):
        return journal
    from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
        HistoryDependencies,
    )
    from branespace.data_layer.sqlite.serialization.json_codec import decode_json

    from .ceremony_graph import _read_graph_rows

    return HistoryDependencies(
        journal,
        facts,
        read=lambda sql, parameters, maximum: _read_graph_rows(journal._db, sql, parameters, None),
        event=event_from_row,
        bind=lambda name: ":" + name,
        dialect="sqlite",
        decode=decode_json,
    )


def replay_unchanged(journal, authorization_id, replay, *, snapshot_only=False):
    from .ceremonies import SQLiteAuthorizationCeremonyStore

    if isinstance(journal, SQLiteAuthorizationCeremonyStore) and not _ordinary_journal(journal):
        result = replay(journal, authorization_id)
        return result[0] if snapshot_only else result

    def reconstruct(connection):
        if connection is journal._db:
            return replay(journal, authorization_id)
        return replay(_recorded(journal, connection), authorization_id)

    return _memo.read(
        journal._db,
        key=(authorization_id, replay),
        reconstruct=reconstruct,
        retain=lambda result: result[0] is not None,
        matches=_renew_history,
        result_index=0 if snapshot_only else None,
    )


def lookup_unchanged(journal, connection_id, profile_id):
    """Reuse only canonical identity discovery, never authorization readiness."""
    if (
        type(connection_id) is not str
        or type(profile_id) is not str
        or not _ordinary_journal(journal)
    ):
        return journal._lookup_authorization_id(connection_id, profile_id)
    lookup = type(journal)._lookup_authorization_id

    def reconstruct(connection):
        current = journal if connection is journal._db else _recorded(journal, connection)
        return lookup(current, connection_id, profile_id)

    return _memo.read(
        journal._db,
        key=(lookup, connection_id, profile_id),
        reconstruct=reconstruct,
        retain=lambda result: True,
    )


def replay_for_repair(journal, authorization_id, replay):
    if not _ordinary_journal(journal):
        return replay(journal, authorization_id, repair=True)
    reader = _ReplayReader(
        journal._db,
        maximum_queries=_memo._maximum_queries,
        maximum_entry_bytes=_memo._maximum_entry_bytes,
    )
    try:
        return replay(_recorded(journal, reader, repair=True), authorization_id, repair=True)
    except _Uncacheable:
        # SELECT-only recording ends before graph repair; no write has been retried.
        return replay(journal, authorization_id, repair=True)


class ReplayFold:
    """Reuse a validated event prefix after renewing all of its SQL dependencies.

    The witness compares every typed event column, not a revision or event head.
    Only a strict extension or an identical prefix can reuse constructor work.
    Global reservation uniqueness and historical grants remain dependencies.
    Connection-wide identity queries may grow; their original validator runs again.
    Final graph/lifecycle validation always runs outside this pure checkpoint.
    """

    def __init__(self, journal, authorization_id):
        self.reader = journal._db if type(journal._db) is _ReplayReader else None
        self.key = (ReplayFold, authorization_id)
        self.facts_read = None
        self.identity_reads = set()
        if self.reader is not None and self.reader.cacheable and len(self.reader.reads) == 1:
            self.facts_read = next(iter(self.reader.reads.items()))

    def identity(self, journal, operation):
        before = set(self.reader.reads) if self.reader is not None else set()
        journal._require_single_identity(operation)
        if self.reader is not None:
            self.identity_reads.update(set(self.reader.reads) - before)

    def dependencies_for(self, reader):
        from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
            HistoryDependencies,
        )

        if type(reader) is HistoryDependencies:
            # The complete current batch supersedes the narrower SQL sets in an
            # old prefix checkpoint. Fold the canonical facts already acquired;
            # the enclosing whole-result memo still retains its exact new reads.
            # Renewing old subsets here would duplicate work and grow per history.
            self.facts_read = None
        return reader

    def restore(self, journal, facts):
        if self.facts_read is None:
            return None
        saved = _memo.get(self.key)
        if saved is None:
            return None
        (old_key, (old_columns, old_rows)), count, state = saved.result
        key, (columns, rows) = self.facts_read
        if (
            key != old_key
            or columns != old_columns
            or count > len(facts)
            or len(old_rows) != count
            or rows[:count] != old_rows
        ):
            return None
        if not self.reader.renew(saved.reads, _renew_history):
            return None
        # This check includes new foreign reservations absent from this history.
        self.identity(journal, next(iter(state.operations.values())).record)
        return count, _detached(state)

    def capture(self, state, count):
        if self.facts_read is None or not self.reader.cacheable:
            return None
        try:
            reads = tuple(
                (key, value)
                for key, value in self.reader.reads.items()
                if key != self.facts_read[0] and key not in self.identity_reads
            )
            # Both the published snapshot and the next working fold remain detached.
            private = (self.facts_read, count, _detached(state))
            size = _size((self.key, reads, private))
            if size > _memo._maximum_entry_bytes:
                return None
            return _Entry(reads, private, size)
        except _Uncacheable:
            return None

    def publish(self, checkpoint):
        # Called only after the entire replay, including final graph checks, succeeds.
        if checkpoint is not None:
            _memo.put(self.key, checkpoint)
