"""Personal command fields under the selected native writer and reader."""

import json

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.presets.captured import sequential_profile_snapshot
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError

_FLAGS = (
    "model_id_present",
    "attachments_present",
    "attachment_egress_confirmed_present",
    "sequential_preset_id_present",
    "sequential_preset_revision_present",
    "run_defaults_present",
    "surface_present",
)


def publish_personal(store, *, brane_id, raw, scope):
    store._transactions.require_active_for_connection(scope, connection=store._connection)
    stored = store._content.publish(
        brane_id=brane_id,
        schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
        content=raw,
        scope=scope,
    )
    store.capture_published(brane_id=brane_id, stored=stored, raw=raw, scope=scope)
    return stored


def capture_personal_fields(store, identity, raw, *, scope, known_new):
    """Project the command inside its owning immutable content envelope."""
    store._transactions.require_active_for_connection(scope, connection=store._connection)
    identity = str.__str__(ObjectId(identity).value)
    value = json.loads(raw)
    kind = command_kind(value)
    command = OrdinaryCommand.from_bytes(raw) if kind in {"ordinary_text", "ordinary"} else None
    controlled = (
        FunctionToolCommand.from_bytes(raw)
        if kind == "function_tools"
        else RoutingCommand.from_bytes(raw)
        if kind == "routing"
        else None
    )
    if canonical_json_bytes(value) != raw:
        raise PendingInputConflict("Captured execution command is not canonical.")
    with repository_write(store, scope):
        if command is not None:
            store._models.capture_profile(
                command.preset_id, command.preset_revision, historical=True
            )
        if command is not None:
            store._capture_context(command)
        choices = None if controlled is None else store._execution.capture(kind, controlled)
        if not known_new and store._kind(identity) is not None:
            if store.read_fields(identity) != value:
                raise ObjectStoreIntegrityError("Captured command identity conflicts.")
            return
        store._insert_kind(identity, kind)
        if controlled is not None:
            store._execution.insert(identity, kind, controlled, choices)
        if command is not None:
            store._insert_fields(
                (
                    identity,
                    command.preset_revision,
                    command.model_id,
                    *(int(getattr(command, name)) for name in _FLAGS),
                    command.authority_scope,
                    command.shell_origin,
                    command.presenter_session_id,
                    command.sequential_preset_revision,
                    int(command.attachment_egress_confirmed),
                )
            )
            store._insert_context(identity, command)
            for position, text in enumerate(command.text_blocks, 1):
                store._insert_text(identity, position, text)


def read_personal(store, *, brane_id, object_id):
    store._require_readable()
    selected = store._read_command_batch(((brane_id, object_id),))
    if selected is not NotImplemented:
        return selected[0]
    stored = store._content.inspect_reference(
        brane_id=brane_id,
        schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
        object_id=object_id,
    )
    bound = 131_072 if store._kind(object_id.value) in {"ordinary", "ordinary_text"} else 2_000_000
    if stored.size_bytes > bound:
        raise ObjectStoreIntegrityError("Captured command exceeds its read bound.")
    value = store.read_fields(object_id.value)
    raw = canonical_json_bytes(value)
    if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != object_id:
        raise ObjectStoreIntegrityError("Execution fields differ from captured intent.")
    return value


def read_personal_fields(store, identity):
    """Reconstruct native fields; the owner verifies its complete envelope."""
    store._require_readable()
    ObjectId(identity)
    kind = store._kind(identity)
    if kind is None:
        raise ObjectStoreIntegrityError("Captured command kind is unavailable.")
    if kind in {"function_tools", "routing"}:
        return store._execution.read(identity, kind).payload()
    if kind not in {"ordinary", "ordinary_text"}:
        raise ObjectStoreIntegrityError("Captured command kind is invalid.")
    fields = store._fields(identity)
    if fields is None or any(fields[name] not in (0, 1) for name in _FLAGS):
        raise ObjectStoreIntegrityError("Ordinary command fields are unavailable.")
    for name in _FLAGS:
        fields[name] = bool(fields[name])
    fields["preset_revision"] = fields.pop("profile_revision")
    if store._models.profile_reference(fields["preset_id"], fields["preset_revision"]) is None:
        raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
    texts = store._texts(identity)
    if tuple(item["position"] for item in texts) != tuple(range(1, len(texts) + 1)):
        raise ObjectStoreIntegrityError("Captured text order is invalid.")
    store._read_context(identity, fields)
    command = OrdinaryCommand(text_blocks=tuple(item["block_text"] for item in texts), **fields)
    value = command.payload()
    if command_kind(value) != kind:
        raise ObjectStoreIntegrityError("Captured command kind differs from its fields.")
    return value


def discard_personal_fields(store, sql, identity, *, scope):
    """Remove a projection only inside its owner's explicit rebuild writer."""
    store._transactions.require_active_for_connection(scope, connection=store._connection)
    ObjectId(identity)
    store._execute(sql("DELETE FROM personal_command_kinds WHERE object_id={}"), (identity,))


def personal_kind(store, sql, identity):
    found = store._row(
        sql("SELECT command_kind FROM personal_command_kinds WHERE object_id={}"), (identity,)
    )
    return None if found is None else found["command_kind"]


def insert_personal_kind(store, sql, identity, kind):
    store._execute(
        sql("INSERT INTO personal_command_kinds(object_id,command_kind) VALUES ({},{})"),
        (identity, kind),
    )


def ordinary_fields(store, sql, identity):
    return store._row(
        sql(
            "SELECT p.preset_id,c.profile_revision,c.model_id,c.model_id_present,"
            "c.attachments_present,c.attachment_egress_confirmed_present,"
            "c.sequential_preset_id_present,c.sequential_preset_revision_present,"
            "c.run_defaults_present,c.surface_present,c.authority_scope,c.shell_origin,"
            "c.presenter_session_id,c.sequential_revision,c.attachment_egress_confirmed,"
            "a.preset_id AS sequential_preset_id FROM personal_ordinary_commands c JOIN "
            "captured_model_profile_revisions p ON p.revision=c.profile_revision LEFT JOIN "
            "captured_sequential_profile_revisions a ON a.revision=c.sequential_revision WHERE "
            "c.object_id={}"
        ),
        (identity,),
    )


def insert_ordinary_fields(store, sql, values):
    store._execute(
        sql(
            "INSERT INTO personal_ordinary_commands(object_id,profile_revision,model_id,"
            "model_id_present,attachments_present,attachment_egress_confirmed_present,"
            "sequential_preset_id_present,sequential_preset_revision_present,"
            "run_defaults_present,surface_present,authority_scope,shell_origin,"
            "presenter_session_id,sequential_revision,attachment_egress_confirmed) VALUES ({},{},"
            "{},{},{},{},{},{},{},{},{},{},{},{},{})"
        ),
        values,
    )


def agent_reference(store, sql, preset_id, revision):
    found = store._row(
        sql("SELECT * FROM captured_sequential_profile_revisions WHERE revision={}"), (revision,)
    )
    if found is None:
        return None
    event = store._models._events.get_event(found["source_event_id"])
    try:
        profile = sequential_profile_snapshot(event)
    except ValueError, KeyError, TypeError:
        raise ObjectStoreIntegrityError("Captured Agent profile fact is invalid.") from None
    expected = dict(
        preset_id=profile.preset_id, revision=profile.revision, source_event_id=event.id
    )
    if found != expected or profile.preset_id != preset_id or profile.revision != revision:
        raise ObjectStoreIntegrityError("Captured Agent profile identity conflicts.")
    return profile


def capture_context(store, sql, command):
    if command.sequential_preset_id is not None:
        preset_id, revision = command.sequential_preset_id, command.sequential_preset_revision
        if store._agent_reference(preset_id, revision) is None:
            event = store._models._profile_event(
                preset_id, revision, source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
            )
            profile = sequential_profile_snapshot(event)
            if profile.preset_id != preset_id or profile.revision != revision:
                raise ObjectStoreIntegrityError("Exact Agent profile is unavailable.")
            store._execute(
                sql(
                    "INSERT INTO captured_sequential_profile_revisions(revision,preset_id,"
                    "source_event_id) VALUES "
                    "({},{},{})"
                ),
                (revision, preset_id, event.id),
            )
    for item in command.attachments:
        store._models._attachment(item)


def insert_context(store, sql, identity, command):
    for item in command.attachments:
        store._execute(
            sql(
                "INSERT INTO personal_command_attachments(object_id,position,artifact_version_id,"
                "display_name,"
                "media_type) VALUES ({},{},{},{},{})"
            ),
            (
                identity,
                item.position,
                item.artifact_version_id,
                item.display_name,
                item.media_type,
            ),
        )
    limits = command.run_defaults
    if limits is not None:
        store._execute(
            sql(
                "INSERT INTO personal_command_run_defaults(object_id,computer_allowance,"
                "delegation_lifetime_seconds,response_operators_present) VALUES ({},{},{},{})"
            ),
            (
                identity,
                limits.computer_allowance,
                limits.delegation_lifetime_seconds,
                int(limits.response_operators is not None),
            ),
        )
        for position, provider in enumerate(limits.response_operators or (), 1):
            store._execute(
                sql(
                    "INSERT INTO personal_command_response_operators(object_id,position,provider_id) VALUES "
                    "({},{},{})"
                ),
                (identity, position, provider),
            )


def read_context(store, sql, identity, fields):
    revision = fields.pop("sequential_revision")
    fields["sequential_preset_revision"] = revision
    if (
        revision is not None
        and store._agent_reference(fields["sequential_preset_id"], revision) is None
    ):
        raise ObjectStoreIntegrityError("Captured Agent reference is unavailable.")
    if fields["attachment_egress_confirmed"] not in (0, 1):
        raise ObjectStoreIntegrityError("Captured attachment intent is invalid.")
    fields["attachment_egress_confirmed"] = bool(fields["attachment_egress_confirmed"])
    attachments = store._rows(
        sql(
            "SELECT a.position,v.artifact_id,a.artifact_version_id,v.content_object_id,a.display_name,"
            "a.media_type,o.size_bytes FROM personal_command_attachments a JOIN "
            "captured_artifact_versions v ON v.artifact_version_id=a.artifact_version_id JOIN "
            "captured_file_objects o ON o.object_id=v.content_object_id WHERE a.object_id={} ORDER BY "
            "a.position"
        ),
        (identity,),
    )
    fields["attachments"] = tuple(AgentSessionTurnAttachment(**item) for item in attachments)
    limits = store._row(
        sql(
            "SELECT computer_allowance,delegation_lifetime_seconds,response_operators_present FROM "
            "personal_command_run_defaults WHERE object_id={}"
        ),
        (identity,),
    )
    fields["run_defaults"] = None
    if limits is not None:
        present = limits.pop("response_operators_present")
        operators = store._rows(
            sql(
                "SELECT position,provider_id FROM personal_command_response_operators WHERE object_id={} "
                "ORDER BY position"
            ),
            (identity,),
        )
        if (
            present not in (0, 1)
            or (not present and operators)
            or tuple(item["position"] for item in operators) != tuple(range(1, len(operators) + 1))
        ):
            raise ObjectStoreIntegrityError("Captured response operator order is invalid.")
        fields["run_defaults"] = SequentialConversationRunLimits(
            **limits,
            response_operators=[item["provider_id"] for item in operators] if present else None,
        )
