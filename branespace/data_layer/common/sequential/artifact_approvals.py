"""Canonical computer artifact approval facts shared by native stores."""

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    ARTIFACT_APPROVAL_BRANE_TYPE,
    ARTIFACT_APPROVAL_EVENT_SOURCE,
    ARTIFACT_APPROVAL_EVENT_TYPE,
    ComputerArtifactApproval,
    artifact_approval_fact,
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


def append_prepared_approval(store, *, scope, approval, actor_id):
    if type(approval) is not ComputerArtifactApproval or approval.payload["state"] != "prepared":
        store._invalid()
    if store.get_by_id(approval.payload["approval_id"]) is not None:
        store._invalid()
    store._require_live_parents(approval)
    payload = artifact_approval_fact(None, approval, now=approval.payload["issued_at"])
    with repository_write(store, scope):
        event = store._events.append(
            event_type=ARTIFACT_APPROVAL_EVENT_TYPE,
            source=ARTIFACT_APPROVAL_EVENT_SOURCE,
            actor_id=actor_id,
            payload=payload,
        )
        store._branes.create_brane(
            brane_id=approval.payload["approval_id"],
            brane_type=ARTIFACT_APPROVAL_BRANE_TYPE,
            source_event_id=event.id,
        )
    return store._readback(approval)


def append_approval_transition(store, *, scope, expected, replacement, now, actor_id):
    expected.require_successor(replacement, now=now)
    current = store.get_by_id(expected.payload["approval_id"])
    if current is None or current.payload != expected.payload:
        store._invalid()
    if replacement.payload["state"] in {"approved", "consumed"}:
        store._require_live_parents(replacement)
    payload = artifact_approval_fact(expected, replacement, now=now)
    with repository_write(store, scope):
        store._events.append(
            event_type=ARTIFACT_APPROVAL_EVENT_TYPE,
            source=ARTIFACT_APPROVAL_EVENT_SOURCE,
            actor_id=actor_id,
            payload=payload,
        )
    return store._readback(replacement)
