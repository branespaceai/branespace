"""Managed profile and normalized input fields under the selected native session."""

from branespace.kernel.domain.agents.presets.captured import model_profile_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    require_current_preset,
)
from branespace.kernel.domain.agents.sessions.managed_input_content import ManagedInputCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import MANAGED_INPUT_CONTENT_SCHEMA_ID
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.ports.agents.agent_run_composition_presets import read_preset_with_event


def profile_reference(store, sql, preset_id, revision):
    existing = store._row(
        sql("SELECT * FROM captured_model_profile_revisions WHERE revision={}"),
        (revision,),
    )
    if existing is None:
        return None
    event = store._events.get_event(existing["source_event_id"])
    try:
        record = model_profile_snapshot(event)
    except ValueError, KeyError, TypeError:
        raise ObjectStoreIntegrityError("Captured profile fact is invalid.") from None
    expected = dict(
        revision=record.revision,
        preset_id=record.preset_id,
        source_event_id=event.id,
        **{name: getattr(record.document, name) for name in record.document.__dataclass_fields__},
    )
    if existing != expected or record.preset_id != preset_id or record.revision != revision:
        raise ObjectStoreIntegrityError("Captured profile identity conflicts.")
    return record


def capture_profile(store, sql, preset_id, revision, *, historical=False):
    if store.profile_reference(preset_id, revision) is not None:
        return
    if historical:
        event = store._profile_event(preset_id, revision)
        record = model_profile_snapshot(event)
    else:
        projected, event = read_preset_with_event(store._presets, preset_id)
        record = require_current_preset(projected, event)
    if (
        record.status is not AgentRunCompositionPresetStatus.ACTIVE
        or record.preset_id != preset_id
        or record.revision != revision
    ):
        raise ObjectStoreIntegrityError("Exact profile revision is unavailable.")
    store._execute(
        sql(
            "INSERT INTO captured_model_profile_revisions "
            "(revision,preset_id,source_event_id,display_name,agent_provider_id,"
            "agent_provider_plugin_id,model_provider_id,model_provider_plugin_id,model_i"
            "d,compaction_provider_id,compaction_provider_plugin_id) "
            "VALUES ({},{},{},{},{},{},{},{},{},{},{})"
        ),
        (
            record.revision,
            record.preset_id,
            event.id,
            record.document.display_name,
            record.document.agent_provider_id,
            record.document.agent_provider_plugin_id,
            record.document.model_provider_id,
            record.document.model_provider_plugin_id,
            record.document.model_id,
            record.document.compaction_provider_id,
            record.document.compaction_provider_plugin_id,
        ),
    )


def capture_attachment(store, sql, item):
    existing = store._row(
        sql("SELECT size_bytes FROM captured_file_objects WHERE object_id={}"),
        (item.content_object_id,),
    )
    if existing is None:
        store._execute(
            sql("INSERT INTO captured_file_objects(object_id,size_bytes) VALUES ({},{})"),
            (item.content_object_id, item.size_bytes),
        )
    elif existing["size_bytes"] != item.size_bytes:
        raise ObjectStoreIntegrityError("Captured file identity conflicts.")
    existing = store._row(
        sql(
            "SELECT artifact_id,content_object_id FROM captured_artifact_versions WHERE artifact_version_id={}"
        ),
        (item.artifact_version_id,),
    )
    if existing is None:
        store._execute(
            sql(
                "INSERT INTO captured_artifact_versions(artifact_version_id,artifact_id,content_object_id) "
                "VALUES ({},{},{})"
            ),
            (item.artifact_version_id, item.artifact_id, item.content_object_id),
        )
    elif existing != {
        "artifact_id": item.artifact_id,
        "content_object_id": item.content_object_id,
    }:
        raise ObjectStoreIntegrityError("Captured artifact version conflicts.")


def publish_managed(store, sql, *, brane_id, command, scope):
    store._transactions.require_active_for_connection(scope, connection=store._connection)
    if type(command) is not ManagedInputCommand:
        raise ValueError("A validated managed command is required.")
    raw = canonical_json_bytes(command.payload())
    if len(raw) > 131_072:
        raise ValueError("Managed command exceeds the capture bound.")
    store.capture_profile(command.preset_id, command.preset_revision)
    for item in command.attachments:
        store._attachment(item)
    stored = store._content.publish(
        brane_id=brane_id,
        schema_id=MANAGED_INPUT_CONTENT_SCHEMA_ID,
        content=raw,
        scope=scope,
    )
    identity = stored.object_id.value
    existing = store._row(
        sql("SELECT object_id FROM managed_input_commands WHERE object_id={}"), (identity,)
    )
    if existing is not None:
        if store.read(brane_id=brane_id, object_id=stored.object_id) != command:
            raise ObjectStoreIntegrityError("Captured command identity conflicts.")
        return stored
    store._execute(
        sql(
            "INSERT INTO managed_input_commands(object_id,profile_revision,recipient_digest) "
            "VALUES ({},{},{})"
        ),
        (identity, command.preset_revision, command.attachment_recipient_digest),
    )
    for position, text in enumerate(command.text_blocks, 1):
        store._insert_text(identity, position, text)
    for item in command.attachments:
        store._execute(
            sql(
                "INSERT INTO managed_input_attachments(object_id,position,artifact_version_id,display_name,media_type) "
                "VALUES ({},{},{},{},{})"
            ),
            (
                identity,
                item.position,
                item.artifact_version_id,
                item.display_name,
                item.media_type,
            ),
        )
    return stored


def read_managed(store, sql, *, brane_id, object_id):
    store._require_readable()
    stored = store._content.inspect_reference(
        brane_id=brane_id,
        schema_id=MANAGED_INPUT_CONTENT_SCHEMA_ID,
        object_id=object_id,
    )
    if stored.size_bytes > 131_072:
        raise ObjectStoreIntegrityError("Captured command exceeds the read bound.")
    header = store._row(
        sql(
            "SELECT p.preset_id,c.profile_revision,c.recipient_digest FROM managed_input_commands c "
            "JOIN captured_model_profile_revisions p ON p.revision=c.profile_revision WHERE c.object_id={}"
        ),
        (object_id.value,),
    )
    if header is None:
        raise ObjectStoreIntegrityError("Normalized command is unavailable.")
    if store.profile_reference(header["preset_id"], header["profile_revision"]) is None:
        raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
    texts = store._texts(object_id.value)
    if tuple(item["position"] for item in texts) != tuple(range(1, len(texts) + 1)):
        raise ObjectStoreIntegrityError("Captured text ordering is invalid.")
    attachments = store._rows(
        sql(
            "SELECT a.position,v.artifact_id,a.artifact_version_id,v.content_object_id,"
            "a.display_name,a.media_type,o.size_bytes FROM managed_input_attachments a "
            "JOIN captured_artifact_versions v ON v.artifact_version_id=a.artifact_version_id "
            "JOIN captured_file_objects o ON o.object_id=v.content_object_id "
            "WHERE a.object_id={} ORDER BY a.position"
        ),
        (object_id.value,),
    )
    command = ManagedInputCommand(
        header["preset_id"],
        header["profile_revision"],
        tuple(item["block_text"] for item in texts),
        tuple(AgentSessionTurnAttachment(**item) for item in attachments),
        bool(attachments),
        header["recipient_digest"],
    )
    raw = canonical_json_bytes(command.payload())
    if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != object_id:
        raise ObjectStoreIntegrityError("Normalized command differs from its captured identity.")
    return command
