"""Decode all ordinary-command fields and their immutable profile sources in one acquisition."""

from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder, unpack
from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.presets.captured import (
    model_profile_snapshot,
    sequential_profile_snapshot,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

_FLAGS = (
    "model_id_present",
    "attachments_present",
    "attachment_egress_confirmed_present",
    "sequential_preset_id_present",
    "sequential_preset_revision_present",
    "run_defaults_present",
    "surface_present",
    "attachment_egress_confirmed",
)
_FIELDS = (
    "profile_revision",
    "sequential_revision",
    "model_id",
    "authority_scope",
    "shell_origin",
    "presenter_session_id",
    *_FLAGS,
)
_MODEL = (
    "preset_id",
    "revision",
    "source_event_id",
    "display_name",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
)
_AGENT = ("preset_id", "revision", "source_event_id")
_DEFAULTS = ("computer_allowance", "delegation_lifetime_seconds", "response_operators_present")


def command_sources(native):
    table, identity = native.table, native.bind("command_identity")
    ordinary = " AND EXISTS (SELECT 1 FROM command_kind WHERE command_kind IN ('ordinary','ordinary_text'))"
    return (
        (
            "ordinary",
            "SELECT "
            + ",".join(_FIELDS)
            + " FROM "
            + table("personal_ordinary_commands")
            + " WHERE object_id="
            + identity
            + ordinary,
            _FIELDS,
        ),
        (
            "model",
            "SELECT "
            + ",".join(_MODEL)
            + " FROM "
            + table("captured_model_profile_revisions")
            + " WHERE revision IN (SELECT profile_revision FROM command_ordinary)",
            _MODEL,
        ),
        (
            "agent",
            "SELECT "
            + ",".join(_AGENT)
            + " FROM "
            + table("captured_sequential_profile_revisions")
            + " WHERE revision IN (SELECT sequential_revision FROM command_ordinary)",
            _AGENT,
        ),
        (
            "defaults",
            "SELECT "
            + ",".join(_DEFAULTS)
            + " FROM "
            + table("personal_command_run_defaults")
            + " WHERE object_id="
            + identity
            + ordinary,
            _DEFAULTS,
        ),
        (
            "ordinary_operators",
            "SELECT position,provider_id FROM "
            + table("personal_command_response_operators")
            + " WHERE object_id="
            + identity
            + ordinary,
            ("position", "provider_id"),
        ),
    )


def _profile(rows, events, decode, *, document):
    if len(rows) != 1:
        raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
    row = rows[0]
    try:
        event = events[row["source_event_id"]]
        profile = decode(event)
        expected = dict(
            preset_id=profile.preset_id, revision=profile.revision, source_event_id=event.id
        )
        if document:
            expected.update(
                (field, getattr(profile.document, field))
                for field in profile.document.__dataclass_fields__
            )
    except ValueError, KeyError, TypeError:
        raise ObjectStoreIntegrityError("Captured profile fact is invalid.") from None
    if row != expected:
        raise ObjectStoreIntegrityError("Captured profile identity conflicts.")
    return profile


def decode_ordinary(rows, kind, *, dialect):
    headers = unpack(rows["ordinary"])
    if len(headers) != 1:
        raise ObjectStoreIntegrityError("Ordinary command fields are unavailable.")
    fields = dict(headers[0])
    for name in _FLAGS:
        if fields[name] not in (0, 1):
            raise ObjectStoreIntegrityError("Ordinary command flags are invalid.")
        fields[name] = bool(fields[name])
    events = {e.id: e for e in map(event_decoder(dialect), unpack(rows["events"]))}
    model = _profile(unpack(rows["model"]), events, model_profile_snapshot, document=True)
    fields["preset_id"], fields["preset_revision"] = model.preset_id, fields.pop("profile_revision")
    if model.revision != fields["preset_revision"]:
        raise ObjectStoreIntegrityError("Captured profile identity conflicts.")
    revision = fields.pop("sequential_revision")
    fields["sequential_preset_id"], fields["sequential_preset_revision"] = None, revision
    if revision is not None:
        agent = _profile(unpack(rows["agent"]), events, sequential_profile_snapshot, document=False)
        if agent.revision != revision:
            raise ObjectStoreIntegrityError("Captured Agent profile identity conflicts.")
        fields["sequential_preset_id"] = agent.preset_id
    texts, operators, attachments = (
        sorted(unpack(rows[key]), key=lambda row: row["position"])
        for key in ("texts", "ordinary_operators", "attachments")
    )
    for group in (texts, operators):
        if tuple(item["position"] for item in group) != tuple(range(1, len(group) + 1)):
            raise ObjectStoreIntegrityError("Captured command positions are invalid.")
    defaults = unpack(rows["defaults"])
    fields["run_defaults"] = None
    if defaults:
        if len(defaults) != 1:
            raise ObjectStoreIntegrityError("Captured run defaults are ambiguous.")
        limits = dict(defaults[0])
        present = limits.pop("response_operators_present")
        if present not in (0, 1) or not present and operators:
            raise ObjectStoreIntegrityError("Captured response operator order is invalid.")
        fields["run_defaults"] = SequentialConversationRunLimits(
            **limits,
            response_operators=[item["provider_id"] for item in operators] if present else None,
        )
    fields["attachments"] = tuple(AgentSessionTurnAttachment(**item) for item in attachments)
    value = OrdinaryCommand(
        text_blocks=tuple(item["block_text"] for item in texts), **fields
    ).payload()
    if command_kind(value) != kind:
        raise ObjectStoreIntegrityError("Captured command kind differs from its fields.")
    return value


def read_steering_set(store, selectors, *, dialect):
    """Read every checked steering reference, declared length and named field with its selector."""
    from branespace.data_layer.common.agent_custody.currentness.parents import _read
    from branespace.data_layer.common.agent_custody.graph_sets.rowsets import selector_table
    from branespace.data_layer.common.agent_custody.turns.graph import _Native
    from branespace.kernel.domain.agents.sessions.pending_inputs import (
        PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    )
    from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
    from branespace.kernel.domain.substrate.objects import (
        ObjectId,
        ObjectNotFoundError,
        StoredObject,
    )

    native = _Native(dialect)
    cte, params = selector_table(
        "steering",
        tuple((i, brane, obj.value) for i, (brane, obj) in enumerate(selectors)),
        ("selector_index", "brane_id", "object_id"),
        dialect=dialect,
    )
    params["steering_schema"] = PERSONAL_INPUT_CONTENT_SCHEMA_ID
    text = "SUBSTRING" if dialect == "sqlserver" else "SUBSTR"
    query = (
        f"WITH {cte} SELECT q.selector_index,r.object_id,o.size_bytes,s.surface_present,s.authority_scope,"
        f"s.shell_origin,s.presenter_session_id,{text}(s.command_text,1,16385) AS steering_text "
        f"FROM rel_set_steering q LEFT JOIN {native.table('structured_content_references')} r "
        f"ON r.brane_id=q.brane_id AND r.object_id=q.object_id AND r.schema_id={native.bind('steering_schema')} "
        f"LEFT JOIN {native.table('structured_content_objects')} o ON o.object_id=r.object_id "
        f"LEFT JOIN {native.table('personal_steering_commands')} s ON s.object_id=r.object_id "
        "ORDER BY q.selector_index"
    )
    rows = _read(store._connection, query, params, dialect=dialect, bound=len(selectors))
    if tuple(int(row["selector_index"]) for row in rows) != tuple(range(len(selectors))):
        raise ObjectStoreIntegrityError("Captured steering reference is ambiguous.")
    values = []
    for row, (_, obj) in zip(rows, selectors, strict=True):
        if row["object_id"] is None:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        stored = StoredObject(obj, row["size_bytes"])
        if (
            stored.size_bytes > 131_072
            or row["object_id"] != obj.value
            or row["surface_present"] not in (0, 1)
        ):
            raise ObjectStoreIntegrityError("Normalized steering command is unavailable.")
        value = SteeringInputCommand(
            text=row["steering_text"],
            surface_present=bool(row["surface_present"]),
            authority_scope=row["authority_scope"],
            shell_origin=row["shell_origin"],
            presenter_session_id=row["presenter_session_id"],
        ).payload()
        raw = canonical_json_bytes(value)
        if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != obj:
            raise ObjectStoreIntegrityError("Normalized steering differs from captured intent.")
        values.append(value)
    return tuple(values)
