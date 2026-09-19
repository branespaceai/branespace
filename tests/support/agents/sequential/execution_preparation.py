"""Repository-test-only access to the pre-consent sequential fixture seam."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _prepare_preconsent_sequential_agent_run_execution_for_repository_test,
)

if TYPE_CHECKING:
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )


def prepare_preconsent_sequential_agent_run_execution_fixture(
    **values: Any,
) -> _SequentialAgentRunExecutionCustody:
    """Build one explicitly pre-consent repository fixture execution."""

    return _prepare_preconsent_sequential_agent_run_execution_for_repository_test(**values)


__all__ = ["prepare_preconsent_sequential_agent_run_execution_fixture"]
