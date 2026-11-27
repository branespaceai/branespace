"""Pure proof of exact current routing fields and captured destinations."""

from branespace.kernel.domain.agents.presets.captured import (
    model_profile_snapshot,
    sequential_profile_snapshot,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    AgentRunCompositionPresetStatus,
    validate_command_origin,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_CANDIDATE_FAMILIES,
    ROUTING_PROFILE_EVENT_PREFIX,
    ROUTING_PROFILE_EVENT_SOURCE,
    ROUTING_PROFILE_FAMILY,
    RoutingProfileCandidate,
    RoutingProfileDocument,
    RoutingProfileRecord,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.composition_presets.routing import (
    validate_routing_profile_transition,
)

from .queries import AGENT, HEAD, MODEL, ROOT


def fields(row, alias, names):
    return {name: row[alias + "_" + name] for name in names}


def canonical_record(event):
    if event is None or event.source != ROUTING_PROFILE_EVENT_SOURCE:
        raise ValueError("Routing canonical witness is unavailable.")
    payload = to_json_compatible(event.payload)
    if (
        set(payload) != {"family", "profile_id", "previous_revision", "command_origin", "record"}
        or payload["family"] != ROUTING_PROFILE_FAMILY
    ):
        raise ValueError("Routing canonical witness fields are invalid.")
    validate_command_origin(payload["command_origin"])
    record = RoutingProfileRecord.from_payload(payload["record"])
    if record.profile_id != payload["profile_id"]:
        raise ValueError("Routing canonical identity differs.")
    kind = event.event_type
    if kind == ROUTING_PROFILE_EVENT_PREFIX + "created":
        return validate_routing_profile_transition(
            record.profile_id, None, event_type=kind, payload=payload
        )
    if kind not in {
        ROUTING_PROFILE_EVENT_PREFIX + "replaced",
        ROUTING_PROFILE_EVENT_PREFIX + "deleted",
    }:
        raise ValueError("Routing canonical event kind is invalid.")
    if validate_preset_revision(payload["previous_revision"]) == record.revision or kind.endswith(
        "deleted"
    ) != (record.status is AgentRunCompositionPresetStatus.DELETED):
        raise ValueError("Routing canonical transition is invalid.")
    return record


def control(bundle, *, pending=False):
    if set(bundle["control"]) != {"1"}:
        raise ValueError("Routing current projection readiness is missing.")
    row = bundle["control"]["1"]
    if type(row["complete"]) is not int or row["complete"] != 1 or row["format_version"] != 1:
        raise ValueError("Routing current projection requires maintenance.")
    canonical_sequence = row["canonical_global_sequence"]
    projected_sequence = row["global_sequence"]
    if type(projected_sequence) is not int or projected_sequence < 0:
        raise ValueError("Routing current projection frontier is missing.")
    by_sequence = {item.sequence: item for item in bundle["event"].values()}
    if canonical_sequence is not None:
        canonical_record(by_sequence.get(canonical_sequence))
    expected_sequence = row["canonical_global_previous_sequence"] if pending else canonical_sequence
    if projected_sequence != (expected_sequence or 0):
        raise ValueError("Routing current projection frontier differs from canonical history.")
    expected_event = by_sequence.get(expected_sequence)
    if row["global_event_id"] != (None if expected_event is None else expected_event.id):
        raise ValueError("Routing current projection event differs from canonical history.")
    return row, by_sequence


def destinations(bundle):
    found = {}
    for role, alias, names in (("model", "m", MODEL), ("agent", "a", AGENT)):
        for revision, row in bundle[role].items():
            value = fields(row, alias, names)
            event = bundle["event"].get(value["source_event_id"])
            if role == "model":
                profile = model_profile_snapshot(event)
                family = AGENT_RUN_COMPOSITION_PRESET_FAMILY
                expected = dict(
                    revision=profile.revision,
                    preset_id=profile.preset_id,
                    source_event_id=event.id,
                    **{
                        name: getattr(profile.document, name)
                        for name in profile.document.__dataclass_fields__
                    },
                )
            else:
                if event is None:
                    raise ValueError("Routing Agent reference is unavailable.")
                family = event.payload["family"]
                profile = sequential_profile_snapshot(
                    event, function_tools=family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
                )
                expected = dict(
                    revision=profile.revision, preset_id=profile.preset_id, source_event_id=event.id
                )
            if (
                value != expected
                or revision != profile.revision
                or family not in ROUTING_PROFILE_CANDIDATE_FAMILIES
            ):
                raise ValueError("Routing captured destination differs from its witness.")
            found[(role, revision)] = family, profile.preset_id, profile.revision
    return found


def normalized(bundle, profile_id, captured):
    row = bundle["root"][profile_id]
    value = fields(row, "r", ROOT)
    if value["profile_id"] is None:
        return None
    if value["profile_id"] != profile_id:
        raise ValueError("Routing normalized root identity differs.")
    rows = sorted(
        (v for (key, _), v in bundle["candidate"].items() if key == profile_id),
        key=lambda item: item["record_position"],
    )
    if not 1 <= len(rows) <= 32 or [v["c_position"] for v in rows] != list(range(1, len(rows) + 1)):
        raise ValueError("Routing candidate order is invalid.")
    candidates = []
    for item in rows:
        model, agent = item["c_model_revision"], item["c_sequential_revision"]
        if (model is None) == (agent is None) or item["c_profile_id"] != profile_id:
            raise ValueError("Routing destination reference is invalid.")
        target = captured.get(("model", model) if model is not None else ("agent", agent))
        if target is None:
            raise ValueError("Routing captured destination is missing.")
        candidates.append(
            RoutingProfileCandidate(item["c_alias"], *target, item["c_description"] or "")
        )
    document = RoutingProfileDocument(
        **{
            name: value[name]
            for name in RoutingProfileDocument.__dataclass_fields__
            if name not in {"candidates", "fallback_alias"}
        },
        candidates=tuple(candidates),
        fallback_alias=row["fallback_alias"],
    )
    return RoutingProfileRecord(
        **{
            name: value[name]
            for name in RoutingProfileRecord.__dataclass_fields__
            if name != "document"
        },
        document=document,
    )


def records(bundle, *, pending=False):
    front, by_sequence = control(bundle, pending=pending)
    captured = destinations(bundle)
    result = {}
    for profile_id, row in bundle["root"].items():
        validate_preset_id(profile_id)
        head = fields(row, "h", HEAD)
        projected = normalized(bundle, profile_id, captured)
        latest = by_sequence.get(row["target_last_sequence"])
        previous = by_sequence.get(row["target_previous_sequence"])
        if latest is None:
            if projected is not None or head["profile_id"] is not None or pending:
                raise ValueError("Routing canonical root is missing.")
            result[profile_id] = None
            continue
        latest_record = canonical_record(latest)
        prior_record = None if previous is None else canonical_record(previous)
        if latest_record.profile_id != profile_id or (
            prior_record is not None and prior_record.profile_id != profile_id
        ):
            raise ValueError("Routing canonical tail identity differs.")
        validated = validate_routing_profile_transition(
            profile_id,
            prior_record,
            event_type=latest.event_type,
            payload=to_json_compatible(latest.payload),
        )
        expected = prior_record if pending else validated
        expected_event = previous if pending else latest
        if projected != expected:
            raise ValueError("Routing current fields differ from their canonical witness.")
        if expected is None:
            if head["profile_id"] is not None:
                raise ValueError("Routing creation already has a head.")
        else:
            if (
                head["profile_id"] != profile_id
                or head["status"] != expected.status.value
                or head["current_event_id"] != expected_event.id
                or row["r_source_event_id"] != expected_event.id
            ):
                raise ValueError("Routing current head differs from its exact root.")
            creation = bundle["event"].get(head["creation_event_id"])
            initial = canonical_record(creation)
            if (
                creation.event_type != ROUTING_PROFILE_EVENT_PREFIX + "created"
                or initial.profile_id != profile_id
                or initial.created_at != expected.created_at
                or creation.sequence > expected_event.sequence
            ):
                raise ValueError("Routing creation coordinate is invalid.")
        result[profile_id] = expected
    return result, front, by_sequence
