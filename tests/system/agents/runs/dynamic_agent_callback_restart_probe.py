from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from tests.system.agents.runs.dynamic_agent_callback_restart_inspection import (
    inspect_database,
)
from tests.system.agents.runs.dynamic_agent_callback_restart_rows import (
    READ_FAILED_REASON,
    DynamicAgentCallbackInspectionError,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect a test-only dynamic callback proof.")
    parser.add_argument("--database", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--run-id", required=True)
    arguments = parser.parse_args(argv)
    try:
        result = inspect_database(
            arguments.database,
            job_id=arguments.job_id,
            run_id=arguments.run_id,
        )
    except DynamicAgentCallbackInspectionError:
        print(json.dumps({"reason": READ_FAILED_REASON, "status": "invalid"}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
