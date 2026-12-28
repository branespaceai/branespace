"""Field checks shared by the message and record spatial rank v2 contracts."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import require_json_object

_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


@dataclass(frozen=True)
class RankV2Validation:
    error: type[ValueError]
    schema_version: int
    max_generation: int
    snapshot_id_bytes: int
    result_limit: int

    def payload(
        self,
        payload: Any,
        field_name: str,
        schema_id: str,
        fields: Mapping[str, frozenset[str]],
    ) -> dict[str, Any]:
        value = require_json_object(payload, field_name, self.error, expected="an object")
        if value.get("schema_id") != schema_id:
            raise self.error(f"{field_name} schema_id is unsupported.")
        if value.get("schema_version") != self.schema_version:
            raise self.error(f"{field_name} schema_version is unsupported.")
        operation = value.get("operation")
        if type(operation) is not str or operation not in fields:
            raise self.error("operation is invalid.")
        self.exact_fields(value, fields[operation], field_name)
        self.canonical_uuid(value["snapshot_id"], "snapshot_id")
        return value

    def exact_fields(
        self, value: Mapping[str, Any], expected: frozenset[str] | set[str], field: str
    ) -> None:
        if set(value) != set(expected):
            raise self.error(f"{field} fields are invalid.")

    def sequence(self, value: Any, field_name: str, maximum: int) -> Sequence[Any]:
        if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
            raise self.error(f"{field_name} must be an array.")
        if len(value) > maximum:
            raise self.error(f"{field_name} exceeds its item bound.")
        return value

    def canonical_uuid(self, value: Any, field_name: str) -> str:
        if type(value) is not str or value != value.strip():
            raise self.error(f"{field_name} is invalid.")
        try:
            parsed = uuid.UUID(value)
        except (AttributeError, ValueError) as exc:
            raise self.error(f"{field_name} is invalid.") from exc
        if str(parsed) != value:
            raise self.error(f"{field_name} is invalid.")
        return value

    def provider_snapshot_id(self, value: Any) -> str:
        if type(value) is not str or not value or value != value.strip():
            raise self.error("provider_snapshot_id is invalid.")
        return self.bounded_text(value, "provider_snapshot_id", self.snapshot_id_bytes)

    def generation(self, value: Any) -> int:
        if type(value) is not int or not 0 <= value <= self.max_generation:
            raise self.error("snapshot_generation is invalid.")
        return value

    def positive_ordinal(self, value: Any) -> int:
        if type(value) is not int or not 1 <= value <= self.max_generation:
            raise self.error("ordinal is invalid.")
        return value

    def max_results(self, value: Any) -> int:
        if type(value) is not int or not 1 <= value <= self.result_limit:
            raise self.error("max_results is outside the closed bound.")
        return value

    def boolean(self, value: Any, field_name: str) -> bool:
        if type(value) is not bool:
            raise self.error(f"{field_name} is invalid.")
        return value

    def sha256(self, value: Any, field_name: str) -> str:
        if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
            raise self.error(f"{field_name} is invalid.")
        return value

    def score(self, value: Any) -> int:
        if type(value) is not int or not 0 <= value <= 1_000_000:
            raise self.error("score_micros is outside [0, 1000000].")
        return value

    def bounded_text(self, value: Any, field_name: str, maximum_bytes: int) -> str:
        if type(value) is not str or not value:
            raise self.error(f"{field_name} is invalid.")
        try:
            encoded = value.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise self.error(f"{field_name} is invalid.") from exc
        if b"\x00" in encoded or len(encoded) > maximum_bytes:
            raise self.error(f"{field_name} is invalid.")
        return value
