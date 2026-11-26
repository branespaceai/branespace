"""Pure validation of the bounded installed-plugin activation projection."""

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_UNINSTALLED_EVENT_TYPE,
    PluginLifecycleValidationError,
    validate_lifecycle_identifier,
)
from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts

from .activation import activation_statuses_from_events

ACTIVATION_EVENT_TYPES = (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
)

ACTIVATION_HISTORY_EVENT_TYPES = (*ACTIVATION_EVENT_TYPES, PLUGIN_UNINSTALLED_EVENT_TYPE)


def latest_installed_activation_events(events, wanted):
    """Backfill legacy rows only from events in the current installation."""
    latest = {}
    for event in events:
        if (
            event.event_type == PLUGIN_UNINSTALLED_EVENT_TYPE
            and event.source == PLUGIN_EVENT_SOURCE
        ):
            latest.pop(
                validate_lifecycle_identifier("plugin_id", event.payload.get("plugin_id")), None
            )
            continue
        plugin_id = activation_plugin_id(event)
        if plugin_id in wanted:
            latest[plugin_id] = event
    return latest


def current_activation_fact(lifecycle, event, *, event_id, event_sequence, complete):
    """Verify exact canonical evidence; this is not an activation decision."""
    if complete != 1 or type(complete) is not int:
        raise PluginLifecycleValidationError("plugin activation projection is incomplete.")
    if type(event_sequence) is not int or event_sequence < 0:
        raise PluginLifecycleValidationError("plugin activation sequence is invalid.")
    if event_id is None:
        if event_sequence != 0 or event is not None:
            raise PluginLifecycleValidationError("plugin activation evidence is missing.")
    elif (
        event is None
        or event.id != event_id
        or event.sequence != event_sequence
        or event.event_type not in ACTIVATION_EVENT_TYPES
        or event.source != PLUGIN_EVENT_SOURCE
        or event.payload.get("plugin_id") != lifecycle.plugin_id
    ):
        raise PluginLifecycleValidationError("plugin activation evidence is inconsistent.")
    else:
        # Preserve the same declaration-field validation as canonical replay.
        activation_statuses_from_events((event,))
    return PluginActivationCurrentFacts(lifecycle, event)


def activation_plugin_id(event):
    """Validate a canonical activation event before publishing its current ref."""
    if event.event_type not in ACTIVATION_EVENT_TYPES or event.source != PLUGIN_EVENT_SOURCE:
        raise PluginLifecycleValidationError("plugin activation event is invalid.")
    plugin_id = validate_lifecycle_identifier("plugin_id", event.payload.get("plugin_id"))
    activation_statuses_from_events((event,))
    return plugin_id


def current_plugin_ids(plugin_ids):
    if plugin_ids is None:
        return None
    if type(plugin_ids) is not tuple:
        raise PluginLifecycleValidationError("plugin identities must be an exact tuple.")
    return tuple(sorted({validate_lifecycle_identifier("plugin_id", item) for item in plugin_ids}))
