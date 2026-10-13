"""Explicit ordered response construction choices, independent of engine strategy."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray


def is_response_construction_selection_coordinate(
    *, scope_type: str, scope_id: str, key: str
) -> bool:
    return (scope_type, scope_id, key) == ("app", "response_construction", "selection.v1")


class ResponseConstructionSelectionRevisionConflict(ValueError):
    """The canonical selection changed before replacement."""


@dataclass(frozen=True, slots=True)
class ResponseConstructionSelection:
    operator_provider_ids: tuple[str, ...] | None = None

    def __post_init__(self):
        if self.operator_provider_ids is not None:
            if type(self.operator_provider_ids) is not tuple:
                raise ValueError("response_construction_selection_invalid")
            selection = AgentRunSequentialResponseConstructionSelection(
                {
                    "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                    "schema_version": 1,
                    "operator_provider_ids": list(self.operator_provider_ids),
                }
            )
            object.__setattr__(self, "operator_provider_ids", selection.operator_provider_ids)

    def value(self):
        return {
            "operator_provider_ids": None
            if self.operator_provider_ids is None
            else list(self.operator_provider_ids)
        }


@dataclass(frozen=True, slots=True)
class ResponseConstructionSelectionSnapshot:
    revision: int | None
    selection: ResponseConstructionSelection

    def __post_init__(self):
        if self.revision is not None and (
            type(self.revision) is not int or not 1 <= self.revision <= 2**53 - 1
        ):
            raise ValueError("response_construction_selection_revision_invalid")
        if type(self.selection) is not ResponseConstructionSelection:
            raise ValueError("response_construction_selection_invalid")


def response_construction_selection_from_value(value):
    if not isinstance(value, Mapping) or set(value) != {"operator_provider_ids"}:
        raise ValueError("response_construction_selection_invalid")
    operators = value["operator_provider_ids"]
    if operators is not None and not isinstance(operators, list | tuple | FrozenJsonArray):
        raise ValueError("response_construction_selection_invalid")
    return ResponseConstructionSelection(None if operators is None else tuple(operators))
