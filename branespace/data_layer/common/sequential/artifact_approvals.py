"""Canonical computer artifact approval facts shared by native stores."""

from branespace.kernel.domain.computer.resources.artifact_approvals import (
    ARTIFACT_APPROVAL_BRANE_TYPE,
    ARTIFACT_APPROVAL_EVENT_SOURCE,
    replay_artifact_approval,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json


def replay_approval_rows(store, approval_id, rows):
    if len(rows) > 3:
        store._invalid()
    current = None
    for row in rows:
        if row["source"] != ARTIFACT_APPROVAL_EVENT_SOURCE:
            store._invalid()
        current = replay_artifact_approval(
            current, parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
        )
        if current.payload["approval_id"] != approval_id:
            store._invalid()
    brane = store._branes.get_brane(approval_id)
    if current is None:
        if brane is not None:
            store._invalid()
    elif (
        brane is None
        or brane.brane_type != ARTIFACT_APPROVAL_BRANE_TYPE
        or brane.source_event_id != rows[0]["id"]
    ):
        store._invalid()
    return current
