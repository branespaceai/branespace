from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any


class JsonValueValidationError(ValueError):
    """Raised when a value is not shaped like canonical JSON."""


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
    if value is None or isinstance(value, str | bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise JsonValueValidationError("JSON numbers must be finite.")
        return value
    if isinstance(value, Mapping):
        compatible: dict[str, Any] = {}
        for key, nested_value in value.items():
            if not isinstance(key, str):
                raise JsonValueValidationError("JSON object keys must be strings.")
            compatible[key] = to_json_compatible(nested_value)
        return compatible
    if isinstance(value, list | FrozenJsonArray):
        return [to_json_compatible(item) for item in value]
    raise JsonValueValidationError("value must be JSON-compatible.")


def freeze_json_like(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: freeze_json_like(nested_value) for key, nested_value in value.items()}
        )
    if isinstance(value, list | FrozenJsonArray):
        return FrozenJsonArray(freeze_json_like(item) for item in value)
    return value
