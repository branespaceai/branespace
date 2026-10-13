"""Bind selected turn acceptance to a private, immutable scheduled definition."""

import hashlib
import json

from branespace.app.services.agents.scheduling.storage import PrivateSchedules
from branespace.app.services.agents.sessions.personal.projections import require_session
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId


def selected_schedule(
    context, *, home, session_id, key, route, selection, content_id, family, model_id=None
):
    store = PrivateSchedules(context)
    if route is not None:
        records = (
            store.occurrences(turn_id=route.turn_id, limit=2)
            if route.turn_id is not None
            else store.occurrences(active=True)
        )
        matches = [
            value
            for value in records
            if "sha256:"
            + hashlib.sha256(canonical_json_bytes("scheduled-" + value.occurrence_id)).hexdigest()
            == route.request_key_digest
        ]
        if not matches:
            return None
        if len(matches) != 1:
            raise ScheduleConflict("Scheduled routing custody is ambiguous.")
        (value,) = matches
    elif isinstance(key, str) and key.startswith("scheduled-"):
        value = store.occurrence(key.removeprefix("scheduled-"))
    else:
        return None
    conversation = require_session(context, session_id)
    if (
        value is None
        or value.session_id != session_id
        or (value.state == "claimed" and conversation.archived)
    ):
        raise ScheduleConflict("Scheduled admission changed.")
    metadata = store.definition(value.definition_id)
    raw = LocalObjectStore(root=home / "objects").get_bounded(
        ObjectId(metadata["content_object_id"]), max_bytes=65_536
    )
    if raw is None:
        raise ScheduleConflict("Scheduled instructions are unavailable.")
    definition = json.loads(raw)
    body = definition["submission"]
    expected_content = ObjectId.from_bytes(
        message_content_bytes_from_text_blocks(tuple(block["text"] for block in body["goal"]))
    ).value
    if expected_content != content_id:
        raise ScheduleConflict("Scheduled instructions changed.")
    if route is not None:
        matches = definition["family"] == "routing" and (
            body["router_profile_id"],
            body["expected_revision"],
        ) == (route.router_profile_id, route.router_profile_revision)
    else:
        revision_key = "preset_revision" if family == "ordinary" else "expected_revision"
        matches = definition["family"] == family and (body["preset_id"], body[revision_key]) == (
            selection.preset_id,
            selection.preset_revision,
        )
        if family == "ordinary":
            matches = matches and body.get("model_id") == model_id
    if not matches:
        raise ScheduleConflict("Scheduled execution selection changed.")
    return value


def require_scheduled_replay(occurrence, turn_id):
    if occurrence is not None and (occurrence.state == "claimed" or occurrence.turn_id != turn_id):
        raise ScheduleConflict("Scheduled submission receipt is inconsistent.")


def complete_scheduled_submission(context, occurrence, turn_id):
    if occurrence is not None:
        PrivateSchedules(context).put(
            occurrence.advance(state="running", turn_id=turn_id), previous=occurrence
        )
