"""Exact routing profile projections inside the adapter's selected transaction."""

from branespace.kernel.domain.agents.presets.captured import sequential_profile_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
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
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

SCALARS = (
    "profile_id",
    "revision",
    "status",
    "created_at",
    "updated_at",
    "deleted_at",
    "display_name",
    "router_provider_id",
    "router_plugin_id",
    "router_manifest_digest",
    "router_runtime_artifact_revision",
    "router_settings_revision",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
    "context_strategy",
    "recent_context_tokens",
    "preparation_timeout_seconds",
    "source_event_id",
)


def read_candidates(store, rows):
    if not 1 <= len(rows) <= 32 or [v["position"] for v in rows] != list(range(1, len(rows) + 1)):
        raise ObjectStoreIntegrityError("Routing candidate order is invalid.")
    return tuple(
        RoutingProfileCandidate(
            row["alias"],
            *store._destination(
                model_revision=row["model_revision"],
                sequential_revision=row["sequential_revision"],
            ),
            row["description"] or "",
        )
        for row in rows
    )


def witnessed_record(store, root, candidates, fallback):
    document = RoutingProfileDocument(
        **{
            name: root[name]
            for name in RoutingProfileDocument.__dataclass_fields__
            if name not in {"candidates", "fallback_alias"}
        },
        candidates=candidates,
        fallback_alias=None if fallback is None else fallback["alias"],
    )
    record = RoutingProfileRecord(
        **{
            name: root[name]
            for name in RoutingProfileRecord.__dataclass_fields__
            if name != "document"
        },
        document=document,
    )
    event = store._models._events.get_event(root["source_event_id"])
    payload = {} if event is None else to_json_compatible(event.payload)
    if (
        event is None
        or event.source != ROUTING_PROFILE_EVENT_SOURCE
        or event.event_type
        not in {ROUTING_PROFILE_EVENT_PREFIX + kind for kind in ("created", "replaced", "deleted")}
        or set(payload) != {"family", "profile_id", "previous_revision", "command_origin", "record"}
        or payload["family"] != ROUTING_PROFILE_FAMILY
        or payload["profile_id"] != record.profile_id
        or payload["record"] != record.payload
    ):
        raise ObjectStoreIntegrityError("Routing projection differs from its canonical witness.")
    return record


def agent_reference(models, found, sequential_revision, *, capture, candidate):
    """Prove the captured event before the adapter inserts any new reference."""
    if found is None:
        if not capture:
            raise ObjectStoreIntegrityError("Routing Agent revision is unavailable.")
        event = models._profile_event(
            candidate.preset_id,
            sequential_revision,
            source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
        )
    else:
        event = models._events.get_event(found["source_event_id"])
    try:
        family = event.payload["family"]
        profile = sequential_profile_snapshot(
            event, function_tools=family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        )
    except AttributeError, ValueError, KeyError, TypeError:
        raise ObjectStoreIntegrityError("Routing Agent revision is invalid.") from None
    expected = dict(
        revision=profile.revision, preset_id=profile.preset_id, source_event_id=event.id
    )
    if family not in ROUTING_PROFILE_CANDIDATE_FAMILIES or profile.revision != sequential_revision:
        raise ObjectStoreIntegrityError("Routing Agent family or revision is invalid.")
    if found is not None and found != expected:
        raise ObjectStoreIntegrityError("Routing Agent reference conflicts.")
    return family, profile, event


def destination_identity(family, profile, candidate):
    if candidate is not None and (family, profile.preset_id, profile.revision) != (
        candidate.family,
        candidate.preset_id,
        candidate.preset_revision,
    ):
        raise ObjectStoreIntegrityError("Routing destination differs from its captured profile.")
    return family, profile.preset_id, profile.revision


def capture_destinations(store, record):
    references = []
    for candidate in record.document.candidates:
        basic = candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
        pair = (
            candidate.preset_revision if basic else None,
            None if basic else candidate.preset_revision,
        )
        store._destination(
            model_revision=pair[0],
            sequential_revision=pair[1],
            capture=True,
            candidate=candidate,
        )
        references.append(pair)
    return references
