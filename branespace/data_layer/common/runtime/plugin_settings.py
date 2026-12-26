"""Plugin settings values shared by the native storage adapters."""

from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
)

_ENVELOPE_KEYS = frozenset({"revision", "plugin_version", "manifest_digest", "settings"})
_VALIDATION_TIMESTAMP = "1970-01-01T00:00:00.000Z"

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


def _projection_values(
    plugin_id, plugin_version, manifest_digest, revision, settings
) -> PluginSettingsSnapshot:
    return PluginSettingsSnapshot(
        plugin_id=plugin_id,
        plugin_version=plugin_version,
        manifest_digest=manifest_digest,
        revision=revision,
        settings=settings,
        created_at=_VALIDATION_TIMESTAMP,
        updated_at=_VALIDATION_TIMESTAMP,
    )


def _envelope(value: PluginSettingsSnapshot):
    return {
        "revision": value.revision,
        "plugin_version": value.plugin_version,
        "manifest_digest": value.manifest_digest,
        "settings": value.settings,
    }


def _projected_snapshot(record, envelope) -> PluginSettingsSnapshot:
    return PluginSettingsSnapshot(
        plugin_id=record["scope_id"],
        plugin_version=envelope["plugin_version"],
        manifest_digest=envelope["manifest_digest"],
        revision=envelope["revision"],
        settings=envelope["settings"],
        created_at=record["created_at"],
        updated_at=record["updated_at"],
    )


# MySQL, Oracle and SQL Server use keyed document rows with native codecs.
def _coordinate(plugin_id):
    return (
        PLUGIN_SETTINGS_SCOPE_TYPE,
        validate_plugin_settings_plugin_id(plugin_id),
        PLUGIN_SETTINGS_DOCUMENT_KEY,
    )


def _keyed_snapshot(record, decode, error) -> PluginSettingsSnapshot:
    try:
        envelope = decode(record["value_json"])
        if not isinstance(envelope, dict) or frozenset(envelope) != _ENVELOPE_KEYS:
            raise PluginSettingsValidationError("invalid envelope")
        return _projected_snapshot(record, envelope)
    except KeyError, TypeError, ValueError, RecursionError:
        pass
    raise error("plugin settings projection must contain valid JSON and values.")
