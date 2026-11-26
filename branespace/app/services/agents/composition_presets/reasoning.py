"""A profile's optional operator preference in the ordinary event-backed settings store."""

from branespace.app.services.agents.composition_presets.commands import (
    SET_PROFILE_REASONING_COMMAND,
    _require_command,
)
from branespace.app.services.agents.composition_presets.storage import preset_storage_scope
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.models.reasoning import (
    PROFILE_REASONING_KEY,
    PROFILE_REASONING_SCOPE,
    validate_reasoning_effort,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE


class ReasoningProfileMissing(ValueError):
    pass


class ReasoningPreferenceConflict(ValueError):
    pass


def _coordinate(family, profile_id):
    return {
        "scope_type": PROFILE_REASONING_SCOPE,
        "scope_id": f"{family}/{validate_preset_id(profile_id)}",
        "key": PROFILE_REASONING_KEY,
    }


def profile_effort(settings, family, profile_id):
    row = settings.get(**_coordinate(family, profile_id))
    return validate_reasoning_effort(row.value) if row is not None else None


def _require_profile(session, family, profile_id, revision):
    if family == "model-only":
        store = session.presets
    elif family == "routing":
        store = session.routing_profiles
    elif family in {"sequential", "function-tools"}:
        store = session.agent_profile_presets
    else:
        raise ReasoningProfileMissing("Profile unavailable.")
    record = store.get(validate_preset_id(profile_id))
    if record is None or record.status.value != "active":
        raise ReasoningProfileMissing("Profile unavailable.")
    if family in {"sequential", "function-tools"} and (
        isinstance(record.document, SequentialAgentRunFunctionToolPresetDocument)
        != (family == "function-tools")
    ):
        raise ReasoningProfileMissing("Profile unavailable.")
    if record.revision != validate_preset_revision(revision):
        raise ReasoningPreferenceConflict("Profile changed.")


def inspect_preference(home, family, profile_id, revision, *, storage_provider=None):
    with (
        preset_storage_scope(home, storage_provider) as provider,
        provider.session(readonly=True) as session,
        session.read_snapshot(),
    ):
        _require_profile(session, family, profile_id, revision)
        return profile_effort(session.settings_registry, family, profile_id)


def save_preference(
    home,
    family,
    profile_id,
    revision,
    expected,
    value,
    *,
    actor,
    command_origin,
    storage_provider=None,
):
    _require_command(SET_PROFILE_REASONING_COMMAND, command_origin, actor)
    validate_reasoning_effort(expected)
    validate_reasoning_effort(value)
    with (
        preset_storage_scope(home, storage_provider) as provider,
        provider.session(readonly=False) as session,
        session.transaction() as scope,
    ):
        session.require_participants(scope)
        _require_profile(session, family, profile_id, revision)
        previous = profile_effort(session.settings_registry, family, profile_id)
        if previous != expected:
            raise ReasoningPreferenceConflict("Reasoning preference changed.")
        if previous != value:
            coordinate = _coordinate(family, profile_id) | {"value": value}
            session.settings_registry.set_value(**coordinate)
            session.events.append(
                event_type=SETTING_EVENT_TYPE,
                source=SETTING_EVENT_SOURCE,
                actor_id=actor,
                payload=coordinate,
            )
    return value
