from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import (
    PluginConfigurationProvider,
    PluginConfigurationStorageError,
)
from branespace.kernel.ports.substrate.transactions import TransactionError

from .dtos import (
    PluginSettingsInspectResult,
    PluginSettingsListResult,
    PluginSettingsSnapshotResult,
)

DEFAULT_PLUGIN_SETTINGS_LIMIT = 50
MAX_PLUGIN_SETTINGS_LIMIT = 100
PLUGIN_SETTINGS_QUERY_UNAVAILABLE_REASON = "plugin settings registry is unavailable."


class PluginSettingsQueryError(RuntimeError):
    """Raised when operational plugin settings cannot be inspected safely."""


class PluginSettingsNotFoundError(PluginSettingsQueryError):
    """Raised when an exact plugin has no operational settings snapshot."""


def get_plugin_settings(
    *,
    home: Path | None,
    plugin_id: str,
    storage_provider: PluginConfigurationProvider,
) -> PluginSettingsInspectResult:
    app_home = resolve_home(home)
    normalized_plugin_id = _validate_plugin_id(plugin_id)
    try:
        with (
            storage_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            snapshot = session.settings.get(plugin_id=normalized_plugin_id)
    except (
        PluginConfigurationStorageError,
        ConversationStorageError,
        TransactionError,
        ValueError,
    ) as exc:
        raise PluginSettingsQueryError(PLUGIN_SETTINGS_QUERY_UNAVAILABLE_REASON) from exc
    if snapshot is None:
        raise PluginSettingsNotFoundError("plugin settings snapshot not found.")
    return PluginSettingsInspectResult(
        app_home=app_home,
        snapshot=plugin_settings_snapshot_result(snapshot),
    )


def list_plugin_settings(
    *,
    home: Path | None,
    limit: int = DEFAULT_PLUGIN_SETTINGS_LIMIT,
    storage_provider: PluginConfigurationProvider,
) -> PluginSettingsListResult:
    app_home = resolve_home(home)
    normalized_limit = _validate_limit(limit)
    try:
        with (
            storage_provider.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            snapshots = session.settings.list(limit=normalized_limit)
    except (
        PluginConfigurationStorageError,
        ConversationStorageError,
        TransactionError,
        ValueError,
    ) as exc:
        raise PluginSettingsQueryError(PLUGIN_SETTINGS_QUERY_UNAVAILABLE_REASON) from exc
    results = tuple(plugin_settings_snapshot_result(snapshot) for snapshot in snapshots)
    return PluginSettingsListResult(
        app_home=app_home,
        limit=normalized_limit,
        returned_count=len(results),
        snapshots=results,
    )


def plugin_settings_snapshot_result(
    snapshot: PluginSettingsSnapshot,
) -> PluginSettingsSnapshotResult:
    return PluginSettingsSnapshotResult(
        plugin_id=snapshot.plugin_id,
        plugin_version=snapshot.plugin_version,
        manifest_digest=snapshot.manifest_digest,
        revision=snapshot.revision,
        settings=snapshot.settings,
        created_at=snapshot.created_at,
        updated_at=snapshot.updated_at,
    )


def _validate_plugin_id(value: str) -> str:
    try:
        return validate_plugin_settings_plugin_id(value)
    except PluginSettingsValidationError as exc:
        raise PluginSettingsQueryError(str(exc)) from exc


def _validate_limit(value: int) -> int:
    if type(value) is not int:
        raise PluginSettingsQueryError("limit must be an integer.")
    if not 1 <= value <= MAX_PLUGIN_SETTINGS_LIMIT:
        raise PluginSettingsQueryError(f"limit must be between 1 and {MAX_PLUGIN_SETTINGS_LIMIT}.")
    return value
