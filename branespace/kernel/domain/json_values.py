from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any


class JsonValueValidationError(ValueError):
    """Raised when a value is not shaped like canonical JSON."""


MAX_JSON_NESTING_DEPTH = 128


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
    if value is None or isinstance(value, str | bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise JsonValueValidationError("JSON numbers must be finite.")
        return value
    if isinstance(value, Mapping):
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
                    for item in value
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
    if isinstance(value, Mapping):
        validate_json_container(value, depth=depth, active_container_ids=active_container_ids)
        try:
            return MappingProxyType(
                {
                    key: _freeze_json_like(
                        nested_value,
                        depth=depth + 1,
                        active_container_ids=active_container_ids,
                    )
                    for key, nested_value in value.items()
                }
            )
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
                for item in value
            )
        finally:
            active_container_ids.remove(id(value))
    return value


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
