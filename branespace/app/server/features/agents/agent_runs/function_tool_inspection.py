"""Compose durable tool readers without a mounted provider or execution runtime."""

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)


class AppFunctionToolInspectionEndpoint:
    def __init__(self, *, app_home):
        self._home = app_home

    def inspect_run(self, *, job_id, after_sequence, page_limit):
        return inspect_function_tool_run(
            home=self._home,
            job_id=job_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )

    def turn_receipts(self, *, session_id, turn_id, after_sequence, page_limit):
        return read_function_tool_turn_receipts(
            home=self._home,
            session_id=session_id,
            turn_id=turn_id,
            after_sequence=after_sequence,
            page_limit=page_limit,
        )
