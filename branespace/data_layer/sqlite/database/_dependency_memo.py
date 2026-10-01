"""Bounded reuse of pure SQLite reconstruction after every exact SQL read is renewed.

Only explicit historical reconstruction adapters use this private helper.
It does not carry currentness, permission, readiness or callback authority. Each
consumer owns its cache, limits, snapshot envelope and successful-result rule.
"""

from __future__ import annotations

import sqlite3
from collections import OrderedDict
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from itertools import zip_longest
from sys import getsizeof
from threading import Lock
from types import MappingProxyType

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_SCALARS = (str, int, float, bytes, type(None))
_MISSING = object()


class _Uncacheable(Exception):
    """The ordinary replay remains available outside this bounded optimization."""


def _typed(values):
    if any(type(value) not in _SCALARS for value in values):
        raise _Uncacheable
    return tuple((type(value), value) for value in values)


class _Rows:
    def __init__(self, rows):
        self._rows = iter(rows)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._rows)

    def fetchone(self):
        return next(self._rows, None)

    def fetchall(self):
        return list(self._rows)

    def __getattr__(self, name):
        raise _Uncacheable


class _ReplayReader:
    """Closed SELECT-only interface for this replay's storage dependencies."""

    def __init__(self, connection, *, maximum_queries, maximum_entry_bytes):
        self._connection = connection
        self._maximum_queries = maximum_queries
        self._maximum_entry_bytes = maximum_entry_bytes
        self.reads = {}
        self.retained_bytes = 0
        self.cacheable = True

    @property
    def in_transaction(self):
        # Captures are created only inside the consumer's existing snapshot.
        # Nested pure readers can recognize it without issuing transaction SQL.
        return self._connection.in_transaction

    def __getattr__(self, name):
        raise _Uncacheable

    def execute(self, sql, parameters=()):
        if not sql.lstrip().upper().startswith("SELECT "):
            raise _Uncacheable
        key = (sql, _typed(parameters))
        cursor = self._connection.execute(sql, parameters)
        try:
            rows = cursor.fetchall()
            description = cursor.description
        finally:
            cursor.close()
        if self.cacheable:
            observation = (description, tuple(_typed(row) for row in rows))
            self._record(key, observation)
        return _Rows(rows)

    def _record(self, key, observation):
        if not self.cacheable:
            return
        previous = self.reads.get(key)
        if previous is not None:
            if observation != previous:
                raise _Uncacheable
        else:
            self.retained_bytes += _size((key, observation))
            if (
                len(self.reads) >= self._maximum_queries
                or self.retained_bytes > self._maximum_entry_bytes
            ):
                self.reads.clear()
                self.cacheable = False
            else:
                self.reads[key] = observation

    def renew(self, reads, matches):
        """Record original observations only after their consumer renews every row.

        A consumer may batch equivalent SELECTs in this same snapshot. Retaining
        original dependencies keeps later captures independent of batch shape.
        """
        if not matches(self._connection, reads):
            return False
        for key, observation in reads:
            self._record(key, observation)
        return self.cacheable


def _matches(connection, reads):
    for (sql, typed_parameters), (description, rows) in reads:
        cursor = connection.execute(sql, tuple(value for _, value in typed_parameters))
        try:
            if cursor.description != description:
                return False
            for actual, expected in zip_longest(cursor, rows, fillvalue=_MISSING):
                if actual is _MISSING or expected is _MISSING or _typed(actual) != expected:
                    return False
        finally:
            cursor.close()
    return True


def _detached(value, memo=None):
    """Copy only the private, successfully reconstructed DTO graph.

    Constructors have already validated this graph. Re-running them would repeat
    the expensive work. No cached object is handed to a caller: even nominally
    frozen DTOs can contain mutable FrozenJsonArray backing storage.
    """
    if memo is None:
        memo = {}
    if value is None or type(value) in (str, int, bool, float, bytes) or isinstance(value, Enum):
        return value
    if id(value) in memo:
        return memo[id(value)]
    if type(value) in (dict, MappingProxyType):
        contents = {key: _detached(item, memo) for key, item in value.items()}
        result = MappingProxyType(contents) if type(value) is MappingProxyType else contents
    elif type(value) is tuple:
        result = tuple(_detached(item, memo) for item in value)
    elif type(value) is FrozenJsonArray:
        result = FrozenJsonArray(_detached(item, memo) for item in value)
    elif is_dataclass(value) and not isinstance(value, type):
        result = object.__new__(type(value))
        for field in fields(value):
            object.__setattr__(result, field.name, _detached(getattr(value, field.name), memo))
    else:
        raise _Uncacheable
    memo[id(value)] = result
    return result


def _size(value, seen=None):
    """Conservative retained-graph accounting, including mapping proxy backing."""
    if seen is None:
        seen = set()
    if id(value) in seen or isinstance(value, type):
        return 0
    seen.add(id(value))
    size = getsizeof(value)
    if type(value) in (dict, MappingProxyType):
        if type(value) is MappingProxyType:
            size += getsizeof(dict(value))
        children = tuple(value.keys()) + tuple(value.values())
    elif type(value) is FrozenJsonArray:
        size += getsizeof(value.__dict__) + getsizeof(value._values)
        children = tuple(value)
    elif type(value) in (tuple, list):
        children = value
    elif is_dataclass(value) and not isinstance(value, type):
        size += getsizeof(value.__dict__) if hasattr(value, "__dict__") else 0
        children = tuple(getattr(value, field.name) for field in fields(value))
    else:
        children = ()
    return size + sum(_size(item, seen) for item in children)


@dataclass(frozen=True, slots=True)
class _Entry:
    reads: tuple
    result: object
    size: int


class _DependencyMemo:
    def __init__(
        self, *, maximum_queries, maximum_entry_bytes, maximum_total_bytes, maximum_entries
    ):
        if any(
            type(value) is not int or value <= 0
            for value in (
                maximum_queries,
                maximum_entry_bytes,
                maximum_total_bytes,
                maximum_entries,
            )
        ):
            raise ValueError("dependency memo limits must be positive integers")
        self._maximum_queries = maximum_queries
        self._maximum_entry_bytes = maximum_entry_bytes
        self._maximum_total_bytes = maximum_total_bytes
        self._maximum_entries = maximum_entries
        self._entries = OrderedDict()
        self._bytes = 0
        self._lock = Lock()

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._bytes = 0

    def get(self, key):
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
            return entry

    def put(self, key, entry):
        if entry.size > self._maximum_entry_bytes:
            return
        with self._lock:
            previous = self._entries.pop(key, None)
            self._bytes -= 0 if previous is None else previous.size
            self._entries[key] = entry
            self._bytes += entry.size
            while (
                len(self._entries) > self._maximum_entries
                or self._bytes > self._maximum_total_bytes
            ):
                self._bytes -= self._entries.popitem(last=False)[1].size

    def _read_observed_batch(self, *, key, observations, reconstruct, retain):
        """Reuse each pure reconstruction after the adapter renews its complete rows.

        One entry retains a bounded group of siblings; replacing or appending one
        item does not re-parse unchanged siblings. Every row column participates
        in a type-sensitive comparison, including ordered empty dependency groups.
        The adapter owns the snapshot, complete row selection and group boundaries.
        """
        key = ("observed_batch", key)
        observations = tuple(observations)
        entry = self.get(key)
        previous = (
            {}
            if entry is None
            else {
                identity: (witness, result)
                for (identity, witness), result in zip(entry.reads, entry.result, strict=True)
            }
        )
        # Existing private members already satisfy the capture limit. Only new
        # witnesses and graphs need accounting; unchanged reads do no size walk.
        retained_bytes = 0 if entry is None else entry.size
        reads, results, returned = [], [], []
        try:
            for identity, groups in observations:
                if len(reads) >= self._maximum_queries:
                    raise _Uncacheable
                witness = tuple(
                    (description, tuple(_typed(row) for row in rows))
                    for description, rows in groups
                )
                old = previous.get(identity)
                if old is not None and old[0] == witness:
                    witness, result = old
                else:
                    retained_bytes += _size((identity, witness))
                    if retained_bytes > self._maximum_entry_bytes:
                        raise _Uncacheable
                    result = reconstruct(identity)
                    if retain(result):
                        result = _detached(result)
                        retained_bytes += _size(result)
                        if retained_bytes > self._maximum_entry_bytes:
                            raise _Uncacheable
                returned.append(_detached(result))
                if retain(result):
                    reads.append((identity, witness))
                    results.append(result)
        except _Uncacheable:
            return tuple(reconstruct(identity) for identity, _ in observations)
        reads, private = tuple(reads), tuple(results)
        if entry is None or entry.reads != reads:
            self.put(key, _Entry(reads, private, _size((key, reads, private))))
        return tuple(returned)

    def read(self, connection, *, key, reconstruct, retain, matches=None, result_index=None):
        """Reconstruct in the caller's snapshot or renew every prior SQL dependency."""
        if result_index is not None and (type(result_index) is not int or result_index < 0):
            raise ValueError("memo_result_index_invalid")

        def selected(value):
            return value if result_index is None else value[result_index]

        if (
            type(connection) is not sqlite3.Connection
            or connection.row_factory is not sqlite3.Row
            or connection.text_factory is not str
            or not connection.in_transaction
        ):
            return selected(reconstruct(connection))
        entry = self.get(key)
        if entry is not None:
            try:
                if (matches or _matches)(connection, entry.reads):
                    return _detached(selected(entry.result))
            except _Uncacheable:
                return selected(reconstruct(connection))
        reader = _ReplayReader(
            connection,
            maximum_queries=self._maximum_queries,
            maximum_entry_bytes=self._maximum_entry_bytes,
        )
        try:
            result = reconstruct(reader)
        except _Uncacheable:
            return selected(reconstruct(connection))
        if reader.cacheable and retain(result):
            try:
                private = _detached(result)
                reads = tuple(reader.reads.items())
                self.put(key, _Entry(reads, private, _size((reads, private))))
            except _Uncacheable:
                pass
        return selected(result)
