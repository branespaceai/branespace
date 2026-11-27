"""Bounded reuse of pure entity decoding from complete, freshly supplied facts.

Every row and every canonical event field participates in equality. No database
read, graph proof, live deadline, grant or admission result is retained here.
The caller still acquires and admits its own snapshot on every invocation.
"""

from collections import OrderedDict
from dataclasses import fields
from threading import Lock
from types import MappingProxyType

from branespace.data_layer.common.authorization_journal.ceremony.projection import decode
from branespace.data_layer.common.transactions.observations import retained_size
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    ValueDetachmentError,
    detached_value,
)

_MAX_ENTRY_BYTES = 4 * 1024 * 1024
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_MAX_ENTRIES = 8
_entries = OrderedDict()
_lock = Lock()
_EVENT_FIELDS = tuple(field.name for field in fields(Event))
_DECODERS = tuple((name, value) for name, value in vars(decode).items() if callable(value))


class _Unretained(Exception):
    pass


def _inert(value, budget, depth=0):
    """Exclude supplied mappings/conversions before computing an equality key."""
    budget[0] -= 1
    if budget[0] < 0 or depth > 32:
        raise _Unretained
    kind = type(value)
    if value is None or kind in (str, int, bool):
        return
    if kind in (dict, MappingProxyType):
        for key, item in value.items():
            if type(key) is not str:
                raise _Unretained
            _inert(item, budget, depth + 1)
    elif kind in (tuple, list, FrozenJsonArray):
        for item in value:
            _inert(item, budget, depth + 1)
    else:
        raise _Unretained


def _key(rows, events, authorization_id):
    if (
        type(rows) is not dict
        or type(events) is not dict
        or type(authorization_id) is not str
        or len(events) > 512
        or any(vars(decode).get(name) is not value for name, value in _DECODERS)
    ):
        return None
    try:
        budget = [65536]
        _inert(rows, budget)
        result = [authorization_id, canonical_json_bytes(rows)]
        size = len(result[1])
        for key, event in events.items():
            if type(key) is not str or type(event) is not Event:
                return None
            values = tuple(getattr(event, name) for name in _EVENT_FIELDS)
            _inert(values, budget)
            # Include the lookup key, complete envelope and exact scalar types.
            # JSON encoding distinguishes nested booleans from integers;
            # noncanonical numeric values retain ordinary validation.
            encoded = canonical_json_bytes(list(values))
            result.append((key, tuple(type(value) for value in values), encoded))
            size += len(encoded) + len(key.encode())
            if size > _MAX_ENTRY_BYTES:
                return None
        return tuple(result)
    except _Unretained, ValueError, TypeError, AttributeError, RecursionError:
        return None


def decode_entities(rows, events, authorization_id):
    """Reuse parsed records only when the entire newly acquired input is equal."""
    key = _key(rows, events, authorization_id)
    if key is not None:
        with _lock:
            saved = _entries.get(key)
            if saved is not None:
                _entries.move_to_end(key)
        if saved is not None:
            return detached_value(saved[0])
    value = decode.decode_entities(rows, events, authorization_id)
    if key is not None:
        try:
            size = retained_size((key, value))
            if size <= _MAX_ENTRY_BYTES:
                private = detached_value(value)
                with _lock:
                    _entries[key] = private, size
                    _entries.move_to_end(key)
                    while (
                        len(_entries) > _MAX_ENTRIES
                        or sum(item[1] for item in _entries.values()) > _MAX_TOTAL_BYTES
                    ):
                        _entries.popitem(last=False)
        except ValueDetachmentError, RecursionError:
            pass
    return value
