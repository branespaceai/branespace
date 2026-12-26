"""Canonical activation evidence shared by the native plugin lifecycle projections."""

from branespace.kernel.domain.extensions.plugins import PluginLifecycleValidationError
from branespace.kernel.services.extensions.plugins.activation_current import current_activation_fact

ACTIVATION_FACT_COLUMNS = (
    "p.*, e.sequence AS activation_e_sequence, e.id AS activation_e_id, "
    "e.event_type AS activation_e_event_type, e.actor_id AS activation_e_actor_id, "
    "e.source AS activation_e_source, e.payload_json AS activation_e_payload_json, "
    "e.created_at AS activation_e_created_at"
)
ACTIVATION_FACT_FROM = "plugin_lifecycle p LEFT JOIN events e ON e.id=p.activation_event_id"
_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def decode_activation_rows(records, selected, *, lifecycle_from_row, event_from_row):
    result, seen = [], set()
    for record in records:
        lifecycle = lifecycle_from_row(record)
        if lifecycle.plugin_id in seen or (
            selected is not None and lifecycle.plugin_id not in selected
        ):
            raise PluginLifecycleValidationError("plugin activation inventory is inconsistent.")
        seen.add(lifecycle.plugin_id)
        event = (
            None
            if record["activation_e_id"] is None
            else event_from_row({name: record["activation_e_" + name] for name in _EVENT_FIELDS})
        )
        result.append(
            current_activation_fact(
                lifecycle,
                event,
                event_id=record["activation_event_id"],
                event_sequence=record["activation_event_sequence"],
                complete=record["activation_projection_complete"],
            )
        )
    return tuple(sorted(result, key=lambda item: item.lifecycle.plugin_id))
