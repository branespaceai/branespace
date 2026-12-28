from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from copy import copy
from dataclasses import fields, is_dataclass
from enum import Enum
from inspect import get_annotations
from types import MappingProxyType
from typing import Any


class JsonValueValidationError(ValueError):
    """Raised when a value is not shaped like canonical JSON."""


MAX_JSON_NESTING_DEPTH = 128


# Consume escaped backslash pairs so a literal backslash+n stays distinct from a newline.
_JSON_SHORT_ESCAPE = re.compile(r"\\(?:\\|[bfnrt])")
_JSON_SHORT_ESCAPE_REPLACEMENTS = {
    "\\b": "\\u0008",
    "\\f": "\\u000c",
    "\\n": "\\u000a",
    "\\r": "\\u000d",
    "\\t": "\\u0009",
}


def encode_sorted_json_bytes(value: Any) -> bytes:
    """Encode an owned JSON tree with stable key order and six-byte control escapes."""
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
        check_circular=False,
    )
    return _JSON_SHORT_ESCAPE.sub(
        lambda match: _JSON_SHORT_ESCAPE_REPLACEMENTS.get(match[0], match[0]), encoded
    ).encode("utf-8")


def json_object_without_duplicate_keys(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise JsonValueValidationError("JSON object keys must be unique.")
        result[key] = value
    return result


class FrozenJsonArray(Sequence[Any]):
    def __init__(self, values: Iterator[Any]) -> None:
        self._values = tuple(values)

    def __getitem__(self, index: int | slice) -> Any:
        return self._values[index]

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Sequence) and not isinstance(other, str | bytes | bytearray):
            return tuple(self) == tuple(other)
        return NotImplemented

    def __repr__(self) -> str:
        return repr(list(self._values))


# Python creates class metadata on first annotation lookup and first copy.
# Populate both before pinning the namespace so ordinary reads preserve witnesses.
get_annotations(FrozenJsonArray)
copy(FrozenJsonArray(iter(())))
_FROZEN_JSON_PROTOCOL = tuple(vars(FrozenJsonArray).items())


def _original_array_protocol():
    namespace = vars(FrozenJsonArray)
    return len(namespace) == len(_FROZEN_JSON_PROTOCOL) and all(
        name in namespace and namespace[name] is member for name, member in _FROZEN_JSON_PROTOCOL
    )


class ValueDetachmentError(Exception):
    """A value is outside the inert, already-validated record graph."""


def owned_json_witness(value):
    """Observe a newly frozen, privately owned JSON graph, never arbitrary input.

    Scalar leaves cannot change. Array backing and mapping bindings are guarded
    by identity: even a mapping proxy can expose its dictionary through a
    reflected comparison/operator callback. This never validates caller input.
    """
    if not _original_array_protocol():
        return None
    arrays, mappings, pending = [], [], [value]
    while pending:
        item = pending.pop()
        kind = type(item)
        if kind is MappingProxyType:
            mappings.append((item, tuple(item.items())))
            pending.extend(item.values())
        elif kind is FrozenJsonArray:
            backing = object.__getattribute__(item, "_values")
            if type(backing) is not tuple:
                return None
            arrays.append((item, backing))
            pending.extend(backing)
        elif item is not None and kind not in (str, int, bool, float):
            return None
    return value, tuple(arrays), tuple(mappings)


def owned_json_unchanged(witness, value):
    """Check mutable bindings of a graph captured directly after freeze."""
    if witness is None or value is not witness[0]:
        return False
    if not _original_array_protocol():
        return False
    try:
        return all(
            type(array) is FrozenJsonArray and object.__getattribute__(array, "_values") is backing
            for array, backing in witness[1]
        ) and owned_mapping_bindings_unchanged(witness[2])
    except AttributeError:
        return False


def owned_mapping_bindings_unchanged(mappings):
    """Exact binding identities in captured private mapping proxies; never equality."""
    try:
        return all(
            type(mapping) is MappingProxyType
            and len(mapping) == len(bindings)
            and all(
                name is original_name and item is original
                for (name, item), (original_name, original) in zip(
                    mapping.items(), bindings, strict=True
                )
            )
            for mapping, bindings in mappings
        )
    except RuntimeError, ValueError:
        # A reflected callback may have lent the dictionary to another thread.
        # A changed iteration is not an unchanged proof; use the ordinary reader.
        return False


def detached_value(value, memo=None):
    """Copy validated records and frozen JSON backing without repeating validation.

    Storage observations and their host consumers share this pure value operation.
    It neither validates untrusted data nor copies live resources or callbacks.
    """
    if memo is None:
        memo = {}
    if value is None or type(value) in (str, int, bool, float, bytes) or isinstance(value, Enum):
        return value
    if id(value) in memo:
        return memo[id(value)]
    if type(value) in (dict, MappingProxyType):
        contents = {key: detached_value(item, memo) for key, item in value.items()}
        result = MappingProxyType(contents) if type(value) is MappingProxyType else contents
    elif type(value) in (tuple, frozenset):
        result = type(value)(detached_value(item, memo) for item in value)
    elif type(value) is FrozenJsonArray:
        # Preserve aliases to owned backing tuples, including a DTO's captured
        # freeze witness; the tuple and every mutable descendant are still new.
        result = (
            FrozenJsonArray(detached_value(value._values, memo))
            if type(value._values) is tuple
            else (FrozenJsonArray(detached_value(item, memo) for item in value))
        )
    elif is_dataclass(value) and not isinstance(value, type):
        result = object.__new__(type(value))
        for field in fields(value):
            object.__setattr__(result, field.name, detached_value(getattr(value, field.name), memo))
    else:
        raise ValueDetachmentError
    memo[id(value)] = result
    return result


def require_json_object(
    value: Any,
    field_name: str,
    error_type: type[ValueError],
    *,
    expected: str = "a JSON object",
) -> dict[str, Any]:
    """Take a JSON snapshot of a mapping using the contract's validation error."""
    if not isinstance(value, Mapping):
        raise error_type(f"{field_name} must be {expected}.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise error_type(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise error_type(f"{field_name} must be {expected}.")
    return compatible


def validate_json_object(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise JsonValueValidationError("value must be a JSON object.")
    validate_json_value(value)


def validate_json_value(value: Any) -> None:
    to_json_compatible(value)


def to_json_compatible(value: Any) -> Any:
    return _to_json_compatible(value, depth=0, active_container_ids=set())


def _to_json_compatible(
    value: Any,
    *,
    depth: int,
    active_container_ids: set[int],
) -> Any:
    value_type = type(value)
    if value is None or value_type is str or value_type is int or value_type is bool:
        return value
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value if type(value) is str else str.__str__(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value if type(value) is int else int.__int__(value)
    if isinstance(value, float):
        snapshot = value if type(value) is float else float.__float__(value)
        if not math.isfinite(snapshot):
            raise JsonValueValidationError("JSON numbers must be finite.")
        return snapshot
    if value_type is dict or value_type is MappingProxyType or isinstance(value, Mapping):
        validate_json_container(value, depth=depth, active_container_ids=active_container_ids)
        compatible: dict[str, Any] = {}
        try:
            try:
                items = value.items()
            except Exception as exc:
                raise JsonValueValidationError("JSON object could not be read.") from exc
            try:
                for key, nested_value in items:
                    if not isinstance(key, str):
                        raise JsonValueValidationError("JSON object keys must be strings.")
                    key = key if type(key) is str else str.__str__(key)
                    if key in compatible:
                        raise JsonValueValidationError("JSON object keys must be unique.")
                    compatible[key] = _to_json_compatible(
                        nested_value,
                        depth=depth + 1,
                        active_container_ids=active_container_ids,
                    )
            except JsonValueValidationError:
                raise
            except Exception as exc:
                raise JsonValueValidationError("JSON object could not be read.") from exc
            return compatible
        finally:
            active_container_ids.remove(id(value))
    if isinstance(value, list | FrozenJsonArray):
        validate_json_container(value, depth=depth, active_container_ids=active_container_ids)
        try:
            try:
                return [
                    _to_json_compatible(
                        item,
                        depth=depth + 1,
                        active_container_ids=active_container_ids,
                    )
                    for item in _iter_json_array(value)
                ]
            except JsonValueValidationError:
                raise
            except Exception as exc:
                raise JsonValueValidationError("JSON array could not be read.") from exc
        finally:
            active_container_ids.remove(id(value))
    raise JsonValueValidationError("value must be JSON-compatible.")


def freeze_json_like(value: Any) -> Any:
    return _freeze_json_like(value, depth=0, active_container_ids=set())


def _freeze_json_like(
    value: Any,
    *,
    depth: int,
    active_container_ids: set[int],
) -> Any:
    if isinstance(value, str):
        return value if type(value) is str else str.__str__(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return value if type(value) is int else int.__int__(value)
    if isinstance(value, float):
        return value if type(value) is float else float.__float__(value)
    if isinstance(value, Mapping):
        validate_json_container(value, depth=depth, active_container_ids=active_container_ids)
        try:
            frozen: dict[str, Any] = {}
            for key, nested_value in value.items():
                if not isinstance(key, str):
                    raise JsonValueValidationError("JSON object keys must be strings.")
                key = key if type(key) is str else str.__str__(key)
                if key in frozen:
                    raise JsonValueValidationError("JSON object keys must be unique.")
                frozen[key] = _freeze_json_like(
                    nested_value,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                )
            return MappingProxyType(frozen)
        finally:
            active_container_ids.remove(id(value))
    if isinstance(value, list | FrozenJsonArray):
        validate_json_container(value, depth=depth, active_container_ids=active_container_ids)
        try:
            return FrozenJsonArray(
                _freeze_json_like(
                    item,
                    depth=depth + 1,
                    active_container_ids=active_container_ids,
                )
                for item in _iter_json_array(value)
            )
        finally:
            active_container_ids.remove(id(value))
    return value


def _iter_json_array(value: list[Any] | FrozenJsonArray) -> Iterator[Any]:
    if isinstance(value, list):
        return list.__iter__(value)
    return FrozenJsonArray.__iter__(value)


def validate_json_container(
    value: Any,
    *,
    depth: int,
    active_container_ids: set[int],
) -> None:
    if depth >= MAX_JSON_NESTING_DEPTH:
        raise JsonValueValidationError(
            f"JSON nesting must not exceed {MAX_JSON_NESTING_DEPTH} levels."
        )
    container_id = id(value)
    if container_id in active_container_ids:
        raise JsonValueValidationError("JSON values must not contain cyclic references.")
    active_container_ids.add(container_id)
