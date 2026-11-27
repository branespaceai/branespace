"""Conservative scheduler availability expressions for a fresh native observation.

These expressions only allow declining an empty scan. They prove neither task
ownership nor readiness and never replace the ordinary selected-work checks.
The selected provider must separately admit its protected canonical heads.
"""

from branespace.data_layer.common.agent_custody.availability.read import (
    AvailabilityNative,
    _acquire,
)
from branespace.kernel.domain.agents.scheduling.collections import ScheduleWorkAvailability
from branespace.kernel.domain.agents.scheduling.contract import utc_time


def read_work(provider, *, dialect, due_at):
    utc_time(due_at)
    values = _acquire(
        provider,
        dialect=dialect,
        expressions=availability_expressions(AvailabilityNative(dialect)),
        parameters={"due_at": due_at},
    )
    return ScheduleWorkAvailability(*values)


def availability_expressions(native):
    """Fixed owner query fragments, reusable in selected admission's one read."""
    heads = native.table("scheduled_current_events")
    schedules = native.table("scheduled_tasks")
    occurrences = native.table("scheduled_occurrences")
    due = native.bind("due_at")
    # A malformed head is conservatively positive even where the ordinary
    # inventory would not select it. No corrupt identity can certify no work.
    return (
        f"CASE WHEN EXISTS (SELECT 1 FROM {heads} WHERE kind='schedule' "
        f"AND ((state='active' AND ordering<={due}) OR record_id IS NULL)) "
        f"OR EXISTS (SELECT 1 FROM {schedules} WHERE state='active' AND next_at<={due}) "
        "THEN 1 ELSE 0 END AS scheduler_due_available",
        f"CASE WHEN EXISTS (SELECT 1 FROM {heads} WHERE kind='occurrence' "
        "AND (state IN ('claimed','running') OR record_id IS NULL)) "
        f"OR EXISTS (SELECT 1 FROM {occurrences} WHERE state IN ('claimed','running')) "
        "THEN 1 ELSE 0 END AS scheduler_active_available",
    )
