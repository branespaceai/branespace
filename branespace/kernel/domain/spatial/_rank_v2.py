"""Field checks shared by the message and record spatial rank v2 contracts."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.substrate.json_values import freeze_json_like, require_json_object

_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_BASE = frozenset(("schema_id", "schema_version", "operation", "snapshot_id"))
_PINNED = _BASE | {"provider_snapshot_id", "snapshot_generation"}
_RESPONSE_FIELDS = MappingProxyType(
    {
        "open": _PINNED,
        "append_focus": _PINNED | {"ordinal", "batch_digest", "final"},
        "rank": _PINNED | {"complete", "neighbors"},
        "close": _PINNED | {"closed"},
    }
)


def request_fields(items: str) -> Mapping[str, frozenset[str]]:
    return MappingProxyType(
        {
            "open": _BASE | {"focus_session_id"},
            "append_focus": _PINNED | {"ordinal", "batch_digest", "focus_items", "final"},
            "rank": _PINNED | {"max_results", items},
            "close": _PINNED,
        }
    )


@dataclass(frozen=True)
class RankV2Validation:
    error: type[ValueError]
    schema_version: int
    max_generation: int
    snapshot_id_bytes: int
    result_limit: int

    def request_envelope(
        self, payload: Any, schema_id: str, fields: Mapping[str, frozenset[str]]
    ) -> dict[str, Any]:
        """Check the snapshot coordinates before the contract-specific batch or candidates."""
        value = self._payload(payload, "request payload", schema_id, fields)
        operation = value["operation"]
        if operation == "open":
            self.canonical_uuid(value["focus_session_id"], "focus_session_id")
            return value

        self.provider_snapshot_id(value["provider_snapshot_id"])
        if operation == "rank":
            if self.generation(value["snapshot_generation"]) < 1:
                raise self.error("rank request requires an accumulated focus generation.")
            self.max_results(value["max_results"])
        elif operation == "close":
            self.generation(value["snapshot_generation"])
        return value

    def response(
        self, payload: Any, schema_id: str, validate_neighbors: Callable[[Any], None]
    ) -> Mapping[str, Any]:
        value = self._payload(payload, "response payload", schema_id, _RESPONSE_FIELDS)
        operation = value["operation"]
        self.provider_snapshot_id(value["provider_snapshot_id"])
        generation = self.generation(value["snapshot_generation"])

        if operation == "open":
            if generation != 0:
                raise self.error("open response snapshot_generation must be zero.")
        elif operation == "append_focus":
            ordinal = self.positive_ordinal(value["ordinal"])
            if generation != ordinal:
                raise self.error("append_focus response generation must equal ordinal.")
            self.sha256(value["batch_digest"], "batch_digest")
            self.boolean(value["final"], "final")
        elif operation == "rank":
            if generation < 1:
                raise self.error("rank response requires an accumulated focus generation.")
            if self.boolean(value["complete"], "complete") is not True:
                raise self.error("rank response must declare the bounded result complete.")
            validate_neighbors(value["neighbors"])
        elif self.boolean(value["closed"], "closed") is not True:
            raise self.error("close response must acknowledge closed state.")
        return freeze_json_like(value)

    def _payload(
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
