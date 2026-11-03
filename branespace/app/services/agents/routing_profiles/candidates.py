"""Canonical configuration lookup, not destination runtime or effect authority."""

from dataclasses import dataclass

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


def resolve_routing_candidates(candidates, *, session):
    session.require_coherent_read()
    result = []
    for candidate in candidates:
        if type(candidate) is not RoutingProfileCandidate:
            raise ValueError("Routing candidate must be exact saved configuration.")
        basic = candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
        store = session.presets if basic else session.agent_profile_presets
        record = store.get(candidate.preset_id)
        if (
            record is None
            or record.status.value != "active"
            or record.revision != candidate.preset_revision
            or not basic
            and sequential_preset_family(record.document) != candidate.family
        ):
            raise RoutingProfileConflict("routing_destination_changed")
        result.append(
            CanonicalRoutingCandidate(
                candidate.alias,
                candidate.family,
                record,
                AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE
                if basic
                else sequential_preset_execution_profile(record.document),
                resolve_conversation_companion(record, session.presets)
                if candidate.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5
                else None,
            )
        )
    return tuple(result)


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
