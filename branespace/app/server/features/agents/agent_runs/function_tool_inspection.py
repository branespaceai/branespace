"""Compose durable tool readers without a mounted provider or execution runtime."""

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)


class AppFunctionToolInspectionEndpoint:
    def __init__(self, *, app_home, storage_provider, expected_history=None):
        if storage_provider is None:
            raise TypeError("function-tool inspection requires selected storage.")
        self._home = app_home
        self._provider, self._history = storage_provider, expected_history

    def inspect_run(self, *, job_id, after_sequence, page_limit):
        return inspect_function_tool_run(
            home=self._home,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
            storage_provider=self._provider,
            expected_history=self._history,
        )

    def turn_receipts(self, *, session_id, turn_id, after_sequence, page_limit):
        return read_function_tool_turn_receipts(
            home=self._home,
            session_id=session_id,
            turn_id=turn_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
            storage_provider=self._provider,
            expected_history=self._history,
        )
