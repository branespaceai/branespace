"""Typed plugin settings and activation snapshots on native SQLServer storage."""

from collections.abc import Iterator, Mapping
from contextlib import closing
from typing import Any

from branespace.data_layer.sqlserver.database.statements import iter_rows
from branespace.data_layer.sqlserver.extensions.plugins import SQLServerPluginLifecycleStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.data_layer.sqlserver.substrate.settings import _SettingRows, decode, encode
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_EVENT_SOURCE,
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
    PLUGIN_SETTINGS_SCOPE_TYPE,
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.plugin_settings import (
    PluginSettingsSchemaActivationResolver,
)

_ENVELOPE_KEYS = frozenset({"revision", "plugin_version", "manifest_digest", "settings"})
_VALIDATION_TIMESTAMP = "1970-01-01T00:00:00.000Z"


class PluginSettingsStorageError(PluginConfigurationStorageError, ValueError):
    """An SQLServer projection or canonical plugin settings history is invalid."""


class SQLServerPluginSettingsStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions
        self._rows = _SettingRows(connection, transactions)

    def get(self, *, plugin_id: str) -> PluginSettingsSnapshot | None:
        record = self._rows.get(_coordinate(plugin_id))
        return None if record is None else _snapshot(record)

    def list(self, *, limit: int) -> tuple[PluginSettingsSnapshot, ...]:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise PluginSettingsStorageError("limit must be between 1 and 1000.")
        records = self._rows.for_document(
            PLUGIN_SETTINGS_SCOPE_TYPE, PLUGIN_SETTINGS_DOCUMENT_KEY, limit=limit
        )
        return tuple(_snapshot(record) for record in records)

    def history(self, *, plugin_id: str) -> Iterator[PluginSettingsSnapshot]:
        plugin_id = validate_plugin_settings_plugin_id(plugin_id)
        previous_revision = None
        # This port requests the complete history. Stream its event type and
        # compare full identifiers; JSON string extraction must not truncate IDs.
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            with closing(
                iter_rows(
                    self._connection,
                    "SELECT * FROM events WHERE event_type=%(event_type)s ORDER BY sequence",
                    {"event_type": PLUGIN_SETTINGS_REPLACED_EVENT_TYPE},
                )
            ) as records:
                for record in records:
                    event = _event(record)
                    payload = event.payload
                    if payload.get("plugin_id") != plugin_id:
                        continue
                    if (
                        event.source != PLUGIN_SETTINGS_EVENT_SOURCE
                        or set(payload)
                        != {
                            "plugin_id",
                            "plugin_version",
                            "manifest_digest",
                            "previous_revision",
                            "settings",
                        }
                        or payload["previous_revision"] != previous_revision
                    ):
                        raise PluginSettingsStorageError("plugin settings history is invalid.")
                    yield PluginSettingsSnapshot(
                        plugin_id=plugin_id,
                        plugin_version=payload["plugin_version"],
                        manifest_digest=payload["manifest_digest"],
                        revision=event.id,
                        settings=payload["settings"],
                        created_at=event.created_at,
                        updated_at=event.created_at,
                    )
                    previous_revision = event.id

    def upsert(
        self,
        *,
        plugin_id: str,
        plugin_version: str,
        manifest_digest: str,
        revision: str,
        settings: Mapping[str, Any],
    ) -> None:
        self._transactions.require_writable(self._connection)
        value = PluginSettingsSnapshot(
            plugin_id=plugin_id,
            plugin_version=plugin_version,
            manifest_digest=manifest_digest,
            revision=revision,
            settings=settings,
            created_at=_VALIDATION_TIMESTAMP,
            updated_at=_VALIDATION_TIMESTAMP,
        )
        self._rows.upsert(
            _coordinate(value.plugin_id),
            encode(
                {
                    "revision": value.revision,
                    "plugin_version": value.plugin_version,
                    "manifest_digest": value.manifest_digest,
                    "settings": value.settings,
                }
            ),
        )


class SQLServerPluginSettingsSchemaCurrentReader:
    def __init__(
        self, *, connection, transactions, resolver: PluginSettingsSchemaActivationResolver
    ):
        self._connection, self._transactions, self._resolver = connection, transactions, resolver

    def __call__(self) -> PluginSettingsSchemaArtifact | None:
        try:
            self._transactions.require_readable(self._connection)
            return self._resolver(
                lifecycle_records=SQLServerPluginLifecycleStore(
                    self._connection, self._transactions
                ).list_records(),
                activation_events=SQLServerEventStore(
                    self._connection, self._transactions
                ).list_events_by_type(
                    event_types=(
                        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                    )
                ),
            )
        except Exception:
            # A resolver never gains authority from an absent, expired, foreign
            # or merely ambient database transaction.
            return None


def _coordinate(plugin_id):
    return (
        PLUGIN_SETTINGS_SCOPE_TYPE,
        validate_plugin_settings_plugin_id(plugin_id),
        PLUGIN_SETTINGS_DOCUMENT_KEY,
    )


def _snapshot(record):
    try:
        envelope = decode(record["value_json"])
        if not isinstance(envelope, dict) or frozenset(envelope) != _ENVELOPE_KEYS:
            raise PluginSettingsValidationError("invalid envelope")
        return PluginSettingsSnapshot(
            plugin_id=record["scope_id"],
            plugin_version=envelope["plugin_version"],
            manifest_digest=envelope["manifest_digest"],
            revision=envelope["revision"],
            settings=envelope["settings"],
            created_at=record["created_at"],
            updated_at=record["updated_at"],
        )
    except KeyError, TypeError, ValueError, RecursionError:
        pass
    raise PluginSettingsStorageError(
        "plugin settings projection must contain valid JSON and values."
    )
