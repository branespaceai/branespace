"""Canonical configuration lookup, not destination runtime or effect authority."""

from dataclasses import dataclass, replace

from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    sequential_preset_execution_profile,
    sequential_preset_family,
)

from .errors import RoutingProfileConflict


@dataclass(frozen=True, slots=True)
class CanonicalRoutingCandidate:
    alias: str
    family: str
    record: object
    execution_profile: str
    conversation_companion: object | None = None


@dataclass(frozen=True, slots=True)
class RoutingDestinationReview:
    candidate: RoutingProfileCandidate
    resolved: CanonicalRoutingCandidate | None
    display_name: str | None
    reason: str | None
    repair_plugin_id: str | None = None


def resolve_routing_candidates(candidates, *, session):
    session.require_coherent_read()
    return tuple(
        _resolve_candidate(candidate, _candidate_record(candidate, session), session)
        for candidate in candidates
    )


def memory_candidate_aliases(candidates, *, session):
    """Read configured Memory only from exact, active destinations on this router."""
    aliases = []
    records = {}
    for candidate in candidates:
        if candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY:
            continue
        if candidate.preset_id not in records:
            records[candidate.preset_id] = session.agent_profile_presets.get(candidate.preset_id)
        record = records[candidate.preset_id]
        if (
            record is not None
            and record.status.value == "active"
            and record.revision == candidate.preset_revision
            and sequential_preset_family(record.document) == candidate.family
            and record.document.memory_mode.value == "bound"
        ):
            aliases.append(candidate.alias)
    return tuple(aliases)


def current_candidate_versions(candidates, *, session):
    """Preview only the current versions of the same ordered, saved destinations."""
    session.require_coherent_read()
    current = []
    for candidate in candidates:
        record = _candidate_record(candidate, session)
        if record is None or record.status.value != "active":
            raise RoutingProfileConflict("routing_destination_unavailable")
        current.append(replace(candidate, preset_revision=record.revision))
    return tuple(current)


def review_routing_candidate(candidate, *, session) -> RoutingDestinationReview:
    session.require_coherent_read()
    record = _candidate_record(candidate, session)
    name = record.document.display_name if record is not None else None
    if record is None or record.status.value != "active":
        return RoutingDestinationReview(candidate, None, name, "routing_destination_unavailable")
    try:
        resolved = _resolve_candidate(candidate, record, session)
    except RoutingProfileConflict:
        reason = (
            "routing_destination_revision_changed"
            if record.revision != candidate.preset_revision
            else "routing_destination_companion_unavailable"
        )
        return RoutingDestinationReview(candidate, None, name, reason)
    return RoutingDestinationReview(candidate, resolved, name, None)


def _candidate_record(candidate, session):
    if type(candidate) is not RoutingProfileCandidate:
        raise ValueError("Routing candidate must be exact saved configuration.")
    if candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY:
        return session.presets.get(candidate.preset_id)
    record = session.agent_profile_presets.get(candidate.preset_id)
    if record is not None and sequential_preset_family(record.document) != candidate.family:
        return None
    return record


def _resolve_candidate(candidate, record, session):
    if (
        record is None
        or record.status.value != "active"
        or record.revision != candidate.preset_revision
    ):
        raise RoutingProfileConflict("routing_destination_changed")
    return CanonicalRoutingCandidate(
        candidate.alias,
        candidate.family,
        record,
        AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE
        if candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
        else sequential_preset_execution_profile(record.document),
        resolve_conversation_companion(record, session.presets)
        if candidate.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5
        else None,
    )


def resolve_conversation_companion(agent, store):
    """Match the ordinary Shell's conversation-authority companion selection.

    This does not select an inference destination: the Agent's saved model and
    tools remain exact. Ordinary admission rechecks this captured record and
    independently requires its conversation authority.
    """
    candidates, after = [], None
    while True:
        page = store.list_records(limit=100, after_preset_id=after, include_deleted=False)
        candidates.extend(
            item
            for item in page
            if item.document.agent_provider_plugin_id == agent.document.agent_provider_plugin_id
        )
        if len(page) < 100:
            break
        after = page[-1].preset_id
    default = store.get_default()
    exact = [
        item
        for item in candidates
        if all(
            getattr(item.document, name) == getattr(agent.document, name)
            for name in ("model_provider_id", "model_provider_plugin_id", "model_id")
        )
    ]
    for group in (exact, candidates):
        preferred = next(
            (item for item in group if default is not None and item.preset_id == default.preset_id),
            None,
        )
        if preferred is not None:
            return preferred
        if group and len({item.document.agent_provider_id for item in group}) == 1:
            return min(group, key=lambda item: item.preset_id)
    raise RoutingProfileConflict("routing_destination_companion_unavailable")
