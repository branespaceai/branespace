"""Read operations bound to their CLI handlers by startup composition."""

from branespace.app.cli.sequential.function_tool_inspection import (
    run_function_tool_inspect,
    run_tool_receipts,
)
from branespace.app.cli.sequential.sequential_agent_runs import run_agent_runs_inspect
from branespace.app.services.agents.runs.core.profile_inspection import inspect_agent_run_by_profile
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)

COMMANDS = {
    run_agent_runs_inspect: inspect_agent_run_by_profile,
    run_function_tool_inspect: inspect_function_tool_run,
    run_tool_receipts: read_function_tool_turn_receipts,
}
