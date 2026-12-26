"""Pending input provenance in native backup object rosters."""

from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    input_relation_id,
    require_input_change,
    require_managed_input_record,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_BRANE,
    INPUT_EVENT,
    INPUT_SOURCE,
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInput,
    PendingInputConflict,
    require_personal_input_change,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_INPUT_CONTENT = "core.conversation.pending_input.content"


def _participant(role, target, kind, position):
    return RelationParticipant(role, kind, target, position)


def _require_input_relation(
    relation, record, identity_role, target_role, target_type, target, event
):
    relation_type = (
        _INPUT_CONTENT
        if target_type is RelationTargetType.OBJECT
        else "core.conversation.pending_input." + identity_role
    )
    if (
        relation is None
        or relation.id != input_relation_id(record.input_id, identity_role)
        or relation.source_event_id != event.id
        or relation.relation_type != relation_type
        or relation.schema_version != 1
        or relation.weight != 1.0
        or relation.participants
        != (
            _participant("input", record.input_id, RelationTargetType.BRANE, 1),
            _participant(target_role, target, target_type, 2),
        )
    ):
        raise CoreStorageUnavailable("Backup input relation contradicts its canonical facts.")


def _require_input_provenance(record, parent, object_id, input_brane, first, event):
    if (
        record.input_id != parent.target_id
        or record.command_object_id != object_id
        or input_brane is None
        or input_brane.brane_type != INPUT_BRANE
        or first is None
        or first.source != INPUT_SOURCE
        or first.event_type != INPUT_EVENT
        or first.payload.get("input_id") != record.input_id
        or first.payload.get("session_id") != record.session_id
        or first.payload.get("revision") != 1
        or first.sequence > event.sequence
        or first.actor_id != event.actor_id
    ):
        raise CoreStorageUnavailable("Backup input content provenance is invalid.")
    initial = PendingInput(**dict(first.payload))
    if (
        initial.revision != 1
        or initial.state != "pending"
        or initial.turn_id is not None
        or any(
            getattr(initial, field) != getattr(record, field)
            for field in (
                "input_id",
                "session_id",
                "mode",
                "request_digest",
                "target_turn_id",
            )
        )
    ):
        raise CoreStorageUnavailable("Backup input immutable provenance differs.")


def _checked_input_revision(event, previous, owners, schemas):
    record = PendingInput(**dict(event.payload))
    owner = owners.get(record.session_id)
    if (
        event.source != INPUT_SOURCE
        or owner is None
        or event.actor_id
        != (
            "local.node.operator"
            if schemas.get(record.input_id) == PERSONAL_INPUT_CONTENT_SCHEMA_ID
            else owner.principal_id
        )
    ):
        raise CoreStorageUnavailable("Backup input revision has inconsistent authority.")
    prior = previous.get(record.input_id)
    try:
        if schemas.get(record.input_id) == PERSONAL_INPUT_CONTENT_SCHEMA_ID:
            require_personal_input_change(record, prior)
        elif prior is None:
            require_managed_input_record(record)
            if record.revision != 1 or record.state != "pending":
                raise PendingInputConflict("Invalid initial managed input.")
        else:
            require_input_change(record, prior)
    except PendingInputConflict:
        raise CoreStorageUnavailable("Backup input revision history is invalid.") from None
    return record, prior
