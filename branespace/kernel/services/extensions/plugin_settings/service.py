from __future__ import annotations

from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    ValidatedPluginSettingsDocument,
    validate_plugin_settings_revision,
)
from branespace.kernel.ports.extensions.plugin_settings import (
    PluginSettingsSchemaCurrentReader,
    PluginSettingsStore,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


class PluginSettingsRevisionConflictError(RuntimeError):
    """Raised when a replacement's expected revision is not current."""


class PluginSettingsPersistenceError(RuntimeError):
    """Raised when the transactional settings projection cannot be verified."""


class PluginSettingsSchemaDriftError(RuntimeError):
    """Raised when the activated schema is not current at the write boundary."""


class PluginSettingsService:
    def __init__(
        self,
        *,
        settings: PluginSettingsStore,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._settings = settings
        self._events = events
        self._transactions = transactions

    def get(self, *, plugin_id: str) -> PluginSettingsSnapshot | None:
        return self._settings.get(plugin_id=plugin_id)

    def list(self, *, limit: int) -> tuple[PluginSettingsSnapshot, ...]:
        return self._settings.list(limit=limit)

    def replace(
        self,
        *,
        schema_artifact: PluginSettingsSchemaArtifact,
        document: ValidatedPluginSettingsDocument,
        expected_revision: str | None,
        actor_id: str | None,
        current_schema_artifact: PluginSettingsSchemaCurrentReader,
    ) -> PluginSettingsSnapshot:
        normalized_expected_revision = validate_plugin_settings_revision(expected_revision)

        with self._transactions.transaction() as scope:
            return self.replace_in_current_transaction(
                scope=scope,
                schema_artifact=schema_artifact,
                document=document,
                expected_revision=normalized_expected_revision,
                actor_id=actor_id,
                current_schema_artifact=current_schema_artifact,
            )

    def replace_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        schema_artifact: PluginSettingsSchemaArtifact,
        document: ValidatedPluginSettingsDocument,
        expected_revision: str | None,
        actor_id: str | None,
        current_schema_artifact: PluginSettingsSchemaCurrentReader,
    ) -> PluginSettingsSnapshot:
        """Replace settings inside this service's exact active transaction."""

        normalized_expected_revision = validate_plugin_settings_revision(expected_revision)
        self._transactions.require_active(scope)
        if current_schema_artifact() != schema_artifact:
            raise PluginSettingsSchemaDriftError("plugin settings schema is no longer current.")
        current = self._settings.get(plugin_id=schema_artifact.plugin_id)
        current_revision = None if current is None else current.revision
        if current_revision != normalized_expected_revision:
            raise PluginSettingsRevisionConflictError(
                "plugin settings revision is no longer current."
            )

        event = self._events.append(
            event_type=PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
            actor_id=actor_id,
            source=PLUGIN_SETTINGS_EVENT_SOURCE,
            payload={
                "plugin_id": schema_artifact.plugin_id,
                "plugin_version": schema_artifact.plugin_version,
                "manifest_digest": schema_artifact.manifest_digest,
                "previous_revision": current_revision,
                "settings": document.settings,
            },
        )
        self._settings.upsert(
            plugin_id=schema_artifact.plugin_id,
            plugin_version=schema_artifact.plugin_version,
            manifest_digest=schema_artifact.manifest_digest,
            revision=event.id,
            settings=document.settings,
        )
        persisted = self._settings.get(plugin_id=schema_artifact.plugin_id)
        if persisted is None or not _snapshot_matches_replacement(
            persisted,
            schema_artifact=schema_artifact,
            revision=event.id,
            document=document,
        ):
            raise PluginSettingsPersistenceError(
                "plugin settings projection could not be verified."
            )
        return persisted


def _snapshot_matches_replacement(
    snapshot: PluginSettingsSnapshot,
    *,
    schema_artifact: PluginSettingsSchemaArtifact,
    revision: str,
    document: ValidatedPluginSettingsDocument,
) -> bool:
    return (
        snapshot.plugin_id == schema_artifact.plugin_id
        and snapshot.plugin_version == schema_artifact.plugin_version
        and snapshot.manifest_digest == schema_artifact.manifest_digest
        and snapshot.revision == revision
        and snapshot.settings == document.settings
    )
