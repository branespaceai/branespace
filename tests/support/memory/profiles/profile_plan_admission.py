from __future__ import annotations

from dataclasses import replace

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


def _profile_recall_selections(
    fixture: profile_fixtures._Fixture,
    *,
    count: int = 2,
) -> tuple[_MemoryRecallPrebindingSelection, ...]:
    return tuple(
        replace(
            selection,
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        )
        for selection in fixture.recall_prebinding[:count]
    )
