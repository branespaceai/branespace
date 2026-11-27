"""One native acquisition of a queued command's complete relational content.

The captured profile events establish immutable references, never permission to
execute them. Ordinary commands keep their existing decoder. Substituted stores
keep the scalar path, including their original callback and validation behavior.
"""

from types import FunctionType, MethodType

from branespace.data_layer.common.agent_custody.graph_sets.rowsets import event_decoder, unpack
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import CapturedReadRequest, FunctionToolCommand
from branespace.kernel.domain.agents.presets.captured import (
    routing_profile_snapshot,
    sequential_profile_snapshot,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PERSONAL_INPUT_CONTENT_SCHEMA_ID
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
    require_structured_content_reference,
)

from . import command_rowsets
from .ordinary_command import decode_ordinary

_FLAGS = (
    "attachments_present",
    "attachment_egress_confirmed_present",
    "read_requests_present",
    "response_construction_present",
    "surface_present",
    "attachment_egress_confirmed",
    "response_selection_present",
)


def _same_callback(first, second):
    return (
        type(first) is FunctionType
        and first is second
        or type(first) is MethodType
        and type(second) is MethodType
        and first.__self__ is second.__self__
        and first.__func__ is second.__func__
    )


def read_command_set(
    owner,
    *,
    selectors,
    dialect,
    classes,
    implementations,
    content_program,
    event_program,
    allow_uncaptured=False,
    intake_command=None,
):
    """Read only the exact native decoder and the caller's existing connection."""
    participants = (owner, owner._execution, owner._content, owner._models, owner._models._events)
    if (
        tuple(type(value) for value in participants) != classes
        or any(type(brane) is not str or type(obj) is not ObjectId for brane, obj in selectors)
        or owner._execution._owner is not owner
        or not _same_callback(owner._require_readable, owner._content._require_readable)
        or any(value._connection is not owner._connection for value in participants[2:])
        or any(value._transactions is not owner._transactions for value in participants[2:4])
        or not command_implementations_current(implementations, participants=participants)
        or not command_implementations_current(content_program, participants=(owner._content,))
        or not command_implementations_current(event_program, participants=(owner._models._events,))
        or not command_implementations_current(_READ_PROGRAM)
        or not command_implementations_current(command_rowsets.COMMAND_ROW_PROGRAM)
    ):
        return NotImplemented
    if type(selectors) is not tuple or len(selectors) > 16:
        raise ObjectStoreIntegrityError("Captured command selectors exceed their bound.")
    for brane_id, _ in selectors:
        require_structured_content_reference(brane_id, PERSONAL_INPUT_CONTENT_SCHEMA_ID)
    if intake_command is None:
        data = command_rowsets.observed_command_rows(
            owner,
            dialect,
            selectors,
            lambda missing: command_rowsets.acquire_command_batch(
                owner._connection, missing, dialect=dialect
            ),
        )
    else:
        from .intake_candidates import IntakeCommand

        if (
            type(intake_command) is not IntakeCommand
            or intake_command.rows is None
            or selectors != ((intake_command.brane_id, ObjectId(intake_command.object_id)),)
        ):
            raise ObjectStoreIntegrityError("Captured command belongs to another intake.")
        data = (intake_command.rows,)
    return tuple(
        _decode_command(
            owner, brane_id, object_id, rows, dialect=dialect, allow_uncaptured=allow_uncaptured
        )
        for (brane_id, object_id), rows in zip(selectors, data, strict=True)
    )


def _decode_command(owner, brane_id, object_id, rows, *, dialect, allow_uncaptured=False):
    references = unpack(rows["reference_rows"])
    if not references:
        raise ObjectNotFoundError("Referenced structured content is unavailable.")
    reference = _one(references, "Captured content reference is ambiguous.")
    if (reference["brane_id"], reference["schema_id"], reference["object_id"]) != (
        brane_id,
        PERSONAL_INPUT_CONTENT_SCHEMA_ID,
        object_id.value,
    ):
        raise ObjectStoreIntegrityError("Captured content reference differs.")
    stored = StoredObject(object_id, reference["size_bytes"])
    kinds = unpack(rows["kind_rows"])
    if allow_uncaptured and not kinds:
        return None
    kind = _one(kinds, "Captured command kind is unavailable.")["command_kind"]
    bound = 131_072 if kind in {"ordinary", "ordinary_text"} else 2_000_000
    if stored.size_bytes > bound:
        raise ObjectStoreIntegrityError("Captured command exceeds its read bound.")
    value = (
        _controlled(owner._execution, rows, kind, dialect=dialect).payload()
        if kind in {"routing", "function_tools"}
        else decode_ordinary(rows, kind, dialect=dialect)
    )
    raw = canonical_json_bytes(value)
    if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != object_id:
        raise ObjectStoreIntegrityError("Execution fields differ from captured intent.")
    return value


def capture_published_command(
    owner, brane_id, stored, raw, scope, implementations, *, capture=None
):
    """Validate an existing immutable envelope in one read, or write its missing fields once."""
    if command_implementations_current(implementations, participants=(owner,)):
        try:
            selectors = ((brane_id, stored.object_id),)
            captured = owner._read_command_batch(
                selectors, allow_uncaptured=True, intake_command=capture
            )
        except ObjectNotFoundError, ObjectStoreIntegrityError:
            # The original capture can reconstruct a missing profile reference.
            # It still requires complete agreement with the immutable command.
            captured = NotImplemented
        if captured is not NotImplemented:
            if captured[0] is None:
                owner._capture_fields(stored.object_id.value, raw, scope=scope, known_new=True)
            elif canonical_json_bytes(captured[0]) != raw:
                raise ObjectStoreIntegrityError("Captured command identity conflicts.")
            return
    owner.capture_fields(stored.object_id.value, raw, scope=scope)


def _one(values, message):
    if len(values) != 1:
        raise ObjectStoreIntegrityError(message)
    return dict(values[0])


def _profile(found, events, *, kind, preset_id, revision):
    if found is None:
        raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
    event = events.get(found["source_event_id"])
    try:
        profile = (
            routing_profile_snapshot(event)
            if kind == "routing"
            else sequential_profile_snapshot(event, function_tools=True)
        )
    except ValueError, TypeError, KeyError:
        raise ObjectStoreIntegrityError("Captured profile snapshot is invalid.") from None
    name = "profile_id" if kind == "routing" else "preset_id"
    expected = {
        name: getattr(profile, name),
        "revision": profile.revision,
        "source_event_id": event.id,
    }
    if found != expected or expected[name] != preset_id or profile.revision != revision:
        raise ObjectStoreIntegrityError("Captured profile identity conflicts.")
    return profile, event.id


def _choices(rows, events, *, kind, profile, event_id, binding_ids):
    if not binding_ids:
        return {}, {}
    profiles = [(profile, event_id)] if kind == "function_tools" else []
    references = {}
    for reference in unpack(rows["profile_references"]):
        key = reference["preset_id"], reference["revision"]
        if key in references and references[key] != reference:
            raise ObjectStoreIntegrityError("Captured destination reference is ambiguous.")
        references[key] = reference
    if kind == "routing":
        seen = set()
        for candidate in profile.document.candidates:
            key = candidate.preset_id, candidate.preset_revision
            if candidate.family != SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY or key in seen:
                continue
            seen.add(key)
            profiles.append(
                _profile(
                    references.get(key),
                    events,
                    kind="function_tools",
                    preset_id=key[0],
                    revision=key[1],
                )
            )
    witnesses = {source: record for record, source in profiles}
    choices = {binding_id: {} for binding_id in binding_ids}
    for record, _source in profiles:
        for binding in record.document.function_tool_bindings.bindings:
            identity = binding.payload["binding_id"]
            if identity in choices:
                choices[identity].setdefault(binding.digest, binding)
    if any(not values for values in choices.values()):
        raise ObjectStoreIntegrityError(
            "Read request has no binding in the captured destination set."
        )
    return choices, witnesses


def _controlled(execution, rows, kind, *, dialect):
    fields = _one(unpack(rows["controls"]), "Captured execution fields are unavailable.")
    if any(fields[name] not in (0, 1) for name in _FLAGS):
        raise ObjectStoreIntegrityError("Captured execution fields are unavailable.")
    for name in _FLAGS:
        fields[name] = bool(fields[name])
    selection = _one(
        unpack(rows["router_selections" if kind == "routing" else "tool_selections"]),
        "Captured execution selection is unavailable.",
    )
    name = "profile_id" if kind == "routing" else "preset_id"
    fields.update(preset_id=selection[name], expected_revision=selection["profile_revision"])
    selected = {
        name: selection[name],
        "revision": selection["profile_revision"],
        "source_event_id": selection["source_event_id"],
    }
    events = {}
    for row in unpack(rows["events"]):
        event = event_decoder(dialect)(row)
        if event.id in events:
            raise ObjectStoreIntegrityError("Captured profile witness is ambiguous.")
        events[event.id] = event
    profile, event_id = _profile(
        selected,
        events,
        kind=kind,
        preset_id=fields["preset_id"],
        revision=fields["expected_revision"],
    )
    texts = sorted(unpack(rows["texts"]), key=lambda value: value["position"])
    execution._ordered(texts)
    fields["text_blocks"] = tuple(value["block_text"] for value in texts)
    fields["attachments"] = tuple(
        AgentSessionTurnAttachment(**value)
        for value in sorted(unpack(rows["attachments"]), key=lambda value: value["position"])
    )
    requests = sorted(unpack(rows["requests"]), key=lambda value: value["position"])
    execution._ordered(requests)
    arguments = sorted(
        unpack(rows["arguments"]), key=lambda value: (value["request_position"], value["position"])
    )
    if len(arguments) > 32:
        raise ObjectStoreIntegrityError("Captured arguments exceed their aggregate row bound.")
    arguments_by_request = execution._group(requests, arguments)
    links = unpack(rows["binding_links"])
    if len(links) > 1024:
        raise ObjectStoreIntegrityError("Captured binding alternatives exceed their bound.")
    if any(value.pop("requested_binding_digest") != value["binding_digest"] for value in links):
        raise ObjectStoreIntegrityError("Captured read binding is unavailable.")
    linked = execution._group(requests, links)
    ids = {}
    for row in requests:
        bindings = {value["binding_id"] for value in linked[row["position"]]}
        if len(bindings) != 1:
            raise ObjectStoreIntegrityError(
                "Captured read request binding is ambiguous or missing."
            )
        ids[row["position"]] = next(iter(bindings))
    choices, witnesses = _choices(
        rows, events, kind=kind, profile=profile, event_id=event_id, binding_ids=set(ids.values())
    )
    values = []
    for row in requests:
        position, binding_id = row["position"], ids[row["position"]]
        expected = choices[binding_id]
        if {value["binding_digest"] for value in linked[position]} != set(expected):
            raise ObjectStoreIntegrityError(
                "Captured binding alternatives differ from the saved destinations."
            )
        for link in linked[position]:
            source = link["source_event_id"]
            if source not in witnesses:
                try:
                    witnesses[source] = sequential_profile_snapshot(
                        events.get(source), function_tools=True
                    )
                except ValueError, TypeError, KeyError:
                    raise ObjectStoreIntegrityError(
                        "Captured binding witness is invalid."
                    ) from None
            execution._verify_binding(link, expected[link["binding_digest"]], witnesses)
        args = arguments_by_request[position]
        execution._ordered(args)
        values.append(
            CapturedReadRequest(
                binding_id,
                row["maximum_call_count"],
                tuple(value["arguments_json"].encode() for value in args),
            )
        )
    fields["read_requests"] = tuple(values)
    selected = fields.pop("response_selection_present")
    operators = sorted(unpack(rows["operators"]), key=lambda value: value["position"])
    execution._ordered(operators)
    if operators and not selected:
        raise ObjectStoreIntegrityError("Captured response selection is absent.")
    fields["response_construction"] = (
        None
        if not selected
        else AgentRunSequentialResponseConstructionSelection(
            dict(
                schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                schema_version=1,
                operator_provider_ids=[value["provider_id"] for value in operators],
            )
        )
    )
    return (FunctionToolCommand if kind == "function_tools" else RoutingCommand)(**fields)


_READ_PROGRAM = capture_command_implementations(globals())
