"""Plugin settings values shared by the native storage adapters."""

from branespace.kernel.domain.extensions.plugin_settings import PluginSettingsSnapshot

_HISTORY_FIELDS = frozenset(
    {"plugin_id", "plugin_version", "manifest_digest", "previous_revision", "settings"}
)


def _history_snapshot(plugin_id, event, payload) -> PluginSettingsSnapshot:
    return PluginSettingsSnapshot(
        plugin_id=plugin_id,
        plugin_version=payload["plugin_version"],
        manifest_digest=payload["manifest_digest"],
        revision=event.id,
        settings=payload["settings"],
        created_at=event.created_at,
        updated_at=event.created_at,
    )
