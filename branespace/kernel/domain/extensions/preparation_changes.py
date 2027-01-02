"""Committed configuration invalidation facts shared by real runtime consumers.

A cursor names canonical store/history and an observed event prefix, never a
transport path. These facts invalidate cached preparation; they grant no authority.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
    PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
    PLUGIN_UNINSTALLED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE

type ProfilePreparationDependencyKey = tuple[str, str]

_PROFILE_EVENTS = frozenset(
    (
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    )
)
_PROFILE_DEFAULT_EVENTS = frozenset(
    (
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_SET_EVENT_TYPE,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DEFAULT_CLEARED_EVENT_TYPE,
    )
)
MANAGED_SKILL_ID = re.compile(r"local[.]skills[.]s[0-9a-f]{32}")
SKILL_LIFECYCLE_EVENTS = frozenset(
    (
        PLUGIN_INSTALLED_EVENT_TYPE,
        PLUGIN_UNINSTALLED_EVENT_TYPE,
        PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
        PLUGIN_ENABLED_EVENT_TYPE,
        PLUGIN_DISABLED_EVENT_TYPE,
        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    )
)
_PLUGIN_EVENTS = SKILL_LIFECYCLE_EVENTS | frozenset(
    (
        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
        PLUGIN_MIGRATION_SUCCEEDED_EVENT_TYPE,
        PLUGIN_MIGRATION_FAILED_EVENT_TYPE,
    )
)
_RUNTIME_EVENT_TYPES = tuple(sorted(_PLUGIN_EVENTS))
_CONNECTION_EVENTS = frozenset(
    (
        CONNECTION_CREATED_EVENT_TYPE,
        CONNECTION_UPDATED_EVENT_TYPE,
        CONNECTION_DISABLED_EVENT_TYPE,
        CONNECTION_DELETED_EVENT_TYPE,
    )
)
_EVENT_TYPES = tuple(
    sorted(
        _PROFILE_EVENTS
        | _PROFILE_DEFAULT_EVENTS
        | _PLUGIN_EVENTS
        | _CONNECTION_EVENTS
        | {
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            CONNECTION_DEFAULT_SET_EVENT_TYPE,
            SETTING_EVENT_TYPE,
        }
    )
)
_SOURCES = (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_SETTINGS_EVENT_SOURCE,
    CONNECTION_EVENT_SOURCE,
    SETTING_EVENT_SOURCE,
)
_KINDS = frozenset(
    (
        "profile",
        "profile_default",
        "plugin",
        "plugin_runtime",
        "connection",
        "connection_type",
        "run_defaults",
    )
)
MAX_PREPARATION_PAYLOAD_BYTES = 4 * 1024 * 1024


class ProfilePreparationChangesUnavailable(RuntimeError):
    """No invalidation observation is available; callers must not reuse a plan."""


@dataclass(frozen=True, slots=True, repr=False)
class ProfilePreparationChangeCursor:
    store_id: str
    history_id: str
    sequence: int
    event_id: str | None
    event_type: str | None
    event_source: str | None


@dataclass(frozen=True, slots=True)
class ProfilePreparationChanges:
    cursor: ProfilePreparationChangeCursor
    changed_keys: frozenset[ProfilePreparationDependencyKey]
    invalidate_all: bool
    reason: str | None

    def affects(self, dependencies: Iterable[ProfilePreparationDependencyKey]) -> bool:
        keys = tuple(dependencies)
        if any(
            type(key) is not tuple
            or len(key) != 2
            or type(key[0]) is not str
            or key[0] not in _KINDS
            or type(key[1]) is not str
            or not key[1]
            for key in keys
        ):
            raise ValueError("profile_preparation_dependency_invalid")
        return self.invalidate_all or not self.changed_keys.isdisjoint(keys)


def preparation_event_filter(runtime_only: bool):
    return (
        (_RUNTIME_EVENT_TYPES, (PLUGIN_EVENT_SOURCE,)) if runtime_only else (_EVENT_TYPES, _SOURCES)
    )


def preparation_change_keys(event_type, source, payload):
    if type(payload) is not dict:
        raise ValueError

    def key(kind, field):
        value = payload[field]
        if type(value) is not str or not value or len(value.encode("utf-8")) > 1024:
            raise ValueError
        return ((kind, value),)

    if (
        event_type in _PROFILE_EVENTS
        and source == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    ):
        return key("profile", "preset_id")
    if (
        event_type in _PROFILE_DEFAULT_EVENTS
        and source == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    ):
        return (("profile_default", "sequential"),)
    if event_type in _PLUGIN_EVENTS and source == PLUGIN_EVENT_SOURCE:
        plugin = key("plugin", "plugin_id")
        digest = payload.get("managed_skill_manifest_digest")
        if (
            event_type in SKILL_LIFECYCLE_EVENTS
            and MANAGED_SKILL_ID.fullmatch(payload["plugin_id"])
            and type(digest) is str
            and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            and (
                event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
                or payload.get("manifest_digest") == digest
            )
        ):
            return plugin
        return plugin + key("plugin_runtime", "plugin_id")
    if event_type == PLUGIN_SETTINGS_REPLACED_EVENT_TYPE and source == PLUGIN_SETTINGS_EVENT_SOURCE:
        return key("plugin", "plugin_id")
    if event_type in _CONNECTION_EVENTS and source == CONNECTION_EVENT_SOURCE:
        return key("connection", "connection_id")
    if event_type == CONNECTION_DEFAULT_SET_EVENT_TYPE and source == CONNECTION_EVENT_SOURCE:
        return key("connection_type", "connection_type_id")
    if event_type == SETTING_EVENT_TYPE and source == SETTING_EVENT_SOURCE:
        coordinate = tuple(payload[name] for name in ("scope_type", "scope_id", "key"))
        if any(type(value) is not str or not value for value in coordinate):
            raise ValueError
        if coordinate == ("app", "agentic_engine", "run_defaults.v1"):
            return (("run_defaults", "agentic_engine"),)
        return ()
    # A new event in a configuration namespace or a known event with the wrong
    # canonical source cannot silently leave positive preparation entries valid.
    raise ValueError
