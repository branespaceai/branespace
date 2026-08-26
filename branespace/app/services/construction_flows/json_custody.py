"""Bounded private JSON snapshots for construction configuration and payloads."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionFlowValidationError,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_MAX_CONSTRUCTION_JSON_NODES = 12_291
_MAX_CONSTRUCTION_JSON_DEPTH = 32
_MAX_CONSTRUCTION_JSON_STRING_BYTES = 1_048_576
_MAX_CONSTRUCTION_JSON_ARRAY_ITEMS = 4_096
_MAX_CONSTRUCTION_JSON_INTEGER_BITS = 4_096


class _ConstructionCustodyUnavailable(RuntimeError):
    """Content-free signal for an unexpected host custody failure."""

    def __init__(self) -> None:
        super().__init__("construction custody is unavailable.")


def _freeze_bounded_json_object(
    value: object,
    *,
    budget: CapabilityContractInstanceValidationBudget,
) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ConstructionFlowValidationError("construction payload must be a JSON object.")
    _require_construction_json_budget(budget)
    state = _JsonSnapshotState()
    failed = False
    frozen: object = None
    try:
        frozen = _freeze_bounded_json_value(
            value,
            budget=budget,
            state=state,
            depth=1,
            active_ids=set(),
        )
    except _ConstructionCustodyUnavailable:
        raise
    except MemoryError:
        raise _ConstructionCustodyUnavailable from None
    except Exception:
        failed = True
    except BaseException:
        raise _ConstructionCustodyUnavailable from None
    if failed:
        raise ConstructionFlowValidationError(
            "construction payload could not be bounded and frozen."
        )
    if not isinstance(frozen, Mapping):
        raise ConstructionFlowValidationError("construction payload must be a JSON object.")
    return frozen


@dataclass(slots=True)
class _JsonSnapshotState:
    nodes: int = 0
    string_bytes: int = 0
    array_items: int = 0


def _freeze_bounded_json_value(
    value: object,
    *,
    budget: CapabilityContractInstanceValidationBudget,
    state: _JsonSnapshotState,
    depth: int,
    active_ids: set[int],
) -> object:
    state.nodes += 1
    if state.nodes > budget.max_nodes or depth > budget.max_depth:
        raise ConstructionFlowValidationError("construction payload exceeds its node budget.")
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str):
        snapshot = value if type(value) is str else str.__str__(value)
        _consume_string(snapshot, state=state, budget=budget)
        return snapshot
    if isinstance(value, int) and not isinstance(value, bool):
        snapshot = value if type(value) is int else int.__int__(value)
        if snapshot.bit_length() > budget.max_integer_bits:
            raise ConstructionFlowValidationError(
                "construction payload exceeds its integer budget."
            )
        return snapshot
    if isinstance(value, float):
        snapshot = value if type(value) is float else float.__float__(value)
        if not math.isfinite(snapshot):
            raise ConstructionFlowValidationError("construction payload numbers must be finite.")
        return snapshot
    if isinstance(value, Mapping):
        _enter_container(value, active_ids=active_ids)
        try:
            frozen: dict[str, object] = {}
            for key, nested in value.items():
                if not isinstance(key, str):
                    raise ConstructionFlowValidationError(
                        "construction payload object keys must be strings."
                    )
                key_snapshot = key if type(key) is str else str.__str__(key)
                _consume_string(key_snapshot, state=state, budget=budget)
                if key_snapshot in frozen:
                    raise ConstructionFlowValidationError(
                        "construction payload object keys must be unique."
                    )
                frozen[key_snapshot] = _freeze_bounded_json_value(
                    nested,
                    budget=budget,
                    state=state,
                    depth=depth + 1,
                    active_ids=active_ids,
                )
            return MappingProxyType(frozen)
        finally:
            active_ids.remove(id(value))
    if isinstance(value, list | FrozenJsonArray):
        _enter_container(value, active_ids=active_ids)
        try:
            frozen_items: list[object] = []
            for item in value:
                state.array_items += 1
                if state.array_items > budget.max_array_items:
                    raise ConstructionFlowValidationError(
                        "construction payload exceeds its array-item budget."
                    )
                frozen_items.append(
                    _freeze_bounded_json_value(
                        item,
                        budget=budget,
                        state=state,
                        depth=depth + 1,
                        active_ids=active_ids,
                    )
                )
            return FrozenJsonArray(iter(frozen_items))
        finally:
            active_ids.remove(id(value))
    raise ConstructionFlowValidationError("construction payload must be JSON-compatible.")


def _consume_string(
    value: str,
    *,
    state: _JsonSnapshotState,
    budget: CapabilityContractInstanceValidationBudget,
) -> None:
    if len(value) > budget.max_string_utf8_bytes:
        raise ConstructionFlowValidationError(
            "construction payload exceeds its string-byte budget."
        )
    invalid_unicode = False
    encoded = b""
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        invalid_unicode = True
    if invalid_unicode:
        raise ConstructionFlowValidationError(
            "construction payload strings must contain Unicode scalar values."
        )
    state.string_bytes += len(encoded)
    if state.string_bytes > budget.max_string_utf8_bytes:
        raise ConstructionFlowValidationError(
            "construction payload exceeds its string-byte budget."
        )


def _enter_container(value: object, *, active_ids: set[int]) -> None:
    container_id = id(value)
    if container_id in active_ids:
        raise ConstructionFlowValidationError("construction payload must not contain cycles.")
    active_ids.add(container_id)


def _require_construction_json_budget(
    budget: CapabilityContractInstanceValidationBudget,
) -> None:
    if (
        type(budget) is not CapabilityContractInstanceValidationBudget
        or budget.max_nodes > _MAX_CONSTRUCTION_JSON_NODES
        or budget.max_depth > _MAX_CONSTRUCTION_JSON_DEPTH
        or budget.max_string_utf8_bytes > _MAX_CONSTRUCTION_JSON_STRING_BYTES
        or budget.max_array_items > _MAX_CONSTRUCTION_JSON_ARRAY_ITEMS
        or budget.max_integer_bits > _MAX_CONSTRUCTION_JSON_INTEGER_BITS
    ):
        raise ConstructionFlowValidationError(
            "construction payload budget exceeds the V1 application limits."
        )
