"""Read one immutable Run budget from its canonical Job creation metadata."""

from contextlib import nullcontext

from branespace.data_layer.common.agent_custody.graph_sets.run_policy import read_captured_policy
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.ports.governance.agent_run_policy import (
    AgentRunPolicyCaptureError as AgentRunPolicyCaptureError,
)


def read_captured_agent_run_policy(connection, *, run_id, require_capture=False, transactions=None):
    """Read canonical roots together without consulting the current policy."""
    with nullcontext() if connection.in_transaction else sqlite_read_snapshot(connection):
        return read_captured_policy(
            connection,
            run_id=run_id,
            require_capture=require_capture,
            dialect="sqlite",
        )
