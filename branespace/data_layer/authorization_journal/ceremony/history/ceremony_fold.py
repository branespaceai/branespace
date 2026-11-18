"""Bounded pure history checkpoints for native authorization adapters.

Every event column, reservation identity and historical grant is read again.
Only deterministic folding is reused; graph checks and live authority are not.
"""

from collections import OrderedDict
from dataclasses import fields, is_dataclass
from enum import Enum
from sys import getsizeof
from threading import Lock
from types import MappingProxyType

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_DEPENDENCIES = (
    "_reservation",
    "_require_single_identity",
    "_effect_reservation_ids",
    "_require_refresh_grant",
)
_PURE = (
    "_reserve_lease",
    "_require_callback",
    "_join",
    "_absence_digest",
    "_require_published",
    "_replay_lifecycle",
)
_MAX_ENTRY_BYTES = 16 * 1024 * 1024
_MAX_TOTAL_BYTES = 64 * 1024 * 1024
_MAX_ENTRIES = 8
_entries = OrderedDict()
_lock = Lock()


class _Uncacheable(Exception):
    pass


def _copy(value, *, budget, memo=None):
    """Detach validated records, including mutable descendants of frozen DTOs."""
    memo = {} if memo is None else memo
    if id(value) in memo:
        return memo[id(value)]
    budget[0] -= getsizeof(value)
    if budget[0] < 0:
        raise _Uncacheable
    kind = type(value)
    if value is None or kind in (str, int, bool, float, bytes) or isinstance(value, Enum):
        return value
    if kind in (dict, MappingProxyType):
        budget[0] -= getsizeof(dict(value)) if kind is MappingProxyType else 0
        contents = {
            _copy(key, budget=budget, memo=memo): _copy(item, budget=budget, memo=memo)
            for key, item in value.items()
        }
        result = MappingProxyType(contents) if kind is MappingProxyType else contents
    elif kind is tuple:
        result = tuple(_copy(item, budget=budget, memo=memo) for item in value)
    elif kind is FrozenJsonArray:
        budget[0] -= getsizeof(value.__dict__)
        if type(value._values) is tuple:
            result = FrozenJsonArray(_copy(value._values, budget=budget, memo=memo))
        else:
            budget[0] -= getsizeof(value._values)
            result = FrozenJsonArray(_copy(item, budget=budget, memo=memo) for item in value)
    elif (
        is_dataclass(value)
        and not isinstance(value, type)
        and kind.__module__.startswith("branespace.")
    ):
        budget[0] -= getsizeof(value.__dict__) if hasattr(value, "__dict__") else 0
        result = object.__new__(kind)
        for field in fields(value):
            object.__setattr__(
                result, field.name, _copy(getattr(value, field.name), budget=budget, memo=memo)
            )
    else:
        raise _Uncacheable
    if budget[0] < 0:
        raise _Uncacheable
    memo[id(value)] = result
    return result


def _fact_witness(facts):
    result, remaining = [], _MAX_ENTRY_BYTES
    for fact in facts:
        row = tuple(
            (field.name, type(value), canonical_json_bytes(value))
            for field in fields(fact)
            for value in (getattr(fact, field.name),)
        )
        remaining -= getsizeof(row) + sum(getsizeof(item) + getsizeof(item[2]) for item in row)
        if remaining < 0:
            raise _Uncacheable
        result.append(row)
    result = tuple(result)
    if remaining < getsizeof(result):
        raise _Uncacheable
    return result


class _Journal:
    def __init__(self, fold, journal):
        self.fold, self.journal = fold, journal
        self.dependency_reader = journal

    def __getattr__(self, name):
        original = getattr(
            self.dependency_reader if name in _DEPENDENCIES else self.journal, name
        )
        if name not in _DEPENDENCIES:
            if name not in _PURE:
                self.fold.enabled = False
            return original

        def read(*args, **kwargs):
            result = original(*args, **kwargs)
            if self.fold.enabled:
                try:
                    captured = _copy(
                        (name, args, kwargs, result), budget=self.fold.dependency_budget
                    )
                    self.fold.dependencies.append(captured)
                except _Uncacheable:
                    self.fold.enabled = False
            return result

        return read


class NativeReplayFold:
    def __init__(self, journal, authorization_id):
        self.enabled = journal._ordinary_reader()
        self.journal = _Journal(self, journal)
        self.key = (type(journal), authorization_id)
        self.implementations = tuple(
            getattr(type(journal), name) for name in (*_DEPENDENCIES, *_PURE, "_facts")
        )
        self.dependencies = []
        self.dependency_budget = [_MAX_ENTRY_BYTES]
        self.witness = None

    def identity(self, journal, operation):
        journal._require_single_identity(operation)

    def dependencies_for(self, reader):
        self.journal.dependency_reader = reader
        return self.journal

    def restore(self, journal, facts):
        if not self.enabled:
            return None
        # Computing this complete witness happens inside the caller's snapshot.
        # It catches changed/deleted historical facts and rollback to savepoint.
        try:
            self.witness = _fact_witness(facts)
        except _Uncacheable:
            self.enabled = False
            return None
        with _lock:
            saved = _entries.get(self.key)
        if saved is None:
            return None
        implementations, witness, state, dependencies, _ = saved
        if (
            implementations != self.implementations
            or len(witness) > len(facts)
            or self.witness[: len(witness)] != witness
        ):
            return None
        # No current grant, clock, registry or provider verdict is retained.
        # Historical grant cutoffs and cross-history uniqueness remain live SQL.
        for name, args, kwargs, previous in dependencies:
            if getattr(self.journal, name)(*args, **kwargs) != previous:
                self.dependencies.clear()
                self.dependency_budget = [_MAX_ENTRY_BYTES]
                return None
        try:
            return len(witness), _copy(state, budget=[_MAX_ENTRY_BYTES])
        except _Uncacheable:
            self.enabled = False
            return None

    def capture(self, state, count):
        if not self.enabled or self.witness is None or count != len(self.witness):
            return None
        try:
            budget = [_MAX_ENTRY_BYTES]
            # Witness types are validated Event field types, not caller objects.
            witness_size = getsizeof(self.witness) + sum(
                getsizeof(row) + sum(getsizeof(item) + getsizeof(item[2]) for item in row)
                for row in self.witness
            )
            budget[0] -= witness_size
            private = _copy((state, tuple(self.dependencies)), budget=budget)
            return (
                self.implementations,
                self.witness,
                *private,
                _MAX_ENTRY_BYTES - budget[0],
            )
        except _Uncacheable:
            return None

    def publish(self, checkpoint):
        # Final graph/lifecycle validation has succeeded before this is called.
        if checkpoint is not None:
            with _lock:
                _entries[self.key] = checkpoint
                _entries.move_to_end(self.key)
                while (
                    len(_entries) > _MAX_ENTRIES
                    or sum(entry[-1] for entry in _entries.values()) > _MAX_TOTAL_BYTES
                ):
                    _entries.popitem(last=False)
