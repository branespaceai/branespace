"""Computer-specific coherent-read checks for sequential Run inspection."""

from __future__ import annotations

import sqlite3

from branespace.data_layer.sqlite.computer_executions.evidence import (
    list_shared_quarantining_physical_resource_lock_ids,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)


def sequential_resource_is_quarantined(
    connection: sqlite3.Connection,
    *,
    physical_lock_id: str,
) -> bool:
    """Read exhaustive shared quarantine truth in the caller's snapshot."""

    try:
        quarantining_lock_ids = list_shared_quarantining_physical_resource_lock_ids(connection)
    except (ComputerExecutionPersistenceError, sqlite3.Error) as exc:
        raise ValueError("computer resource quarantine evidence is invalid.") from exc
    return physical_lock_id in quarantining_lock_ids
