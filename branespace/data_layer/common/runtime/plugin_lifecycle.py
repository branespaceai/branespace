"""Lifecycle projections and canonical activation evidence shared by native stores."""

import hashlib
from datetime import UTC, datetime, timedelta

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
)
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


# MySQL, Oracle and SQL Server index lifecycle rows by a binary plugin key.
def _plugin_key(plugin_id):
    return hashlib.sha256(plugin_id.encode("utf-8")).digest()


def _changed(count):
    if count != 1:
        raise PluginLifecycleValidationError("plugin lifecycle projection is unavailable.")


def _record(record):
    return PluginLifecycleRecord(
        plugin_id=record["plugin_id"],
        name=record["name"],
        version=record["version"],
        source_root=record["source_root"],
        manifest_path=record["manifest_path"],
        state=PluginLifecycleState(record["state"]),
        installed_at=record["installed_at"],
        updated_at=record["updated_at"],
    )


def _replacement_successor(current: PluginLifecycleRecord) -> str:
    # Replacement is a later release even when two writes share the same
    # millisecond. Compare native UTC strings to the exact successor value.
    return (
        (datetime.fromisoformat(current.updated_at).astimezone(UTC) + timedelta(milliseconds=1))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
