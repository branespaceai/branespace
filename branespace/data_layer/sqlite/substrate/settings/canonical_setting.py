"""Canonical revision custody for fixed, event-backed settings."""

from contextlib import nullcontext

from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.settings.store import (
    SQLiteSettingsStore,
    setting_from_row,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE

_SETTING_GET = SQLiteSettingsStore.get

_ACTOR = "local.node.operator"
_MAX_REVISION = 2**53 - 1


class CanonicalSettingRevisionConflict(ValueError):
    """The exact saved setting changed; no write was performed."""


class EventBackedSettingStore:
    def __init__(self, database, *, coordinate, transactions=None):
        if set(coordinate) != {"scope_type", "scope_id", "key"}:
            raise ValueError("canonical_setting_coordinate_invalid")
        self._coordinate = {key: coordinate[key] for key in ("scope_type", "scope_id", "key")}
        self._db = self._connection = database
        self._transactions = transactions
        self._settings = SQLiteSettingsStore(database)

    def get_current(self):
        """Require the projection and latest canonical setting fact to agree."""
        if self._transactions is not None and (
            self._transactions._connection is not self._db or not self._db.in_transaction
        ):
            raise ValueError("canonical_setting_snapshot_required")
        with (
            nullcontext()
            if self._db.in_transaction
            else sqlite_read_snapshot(self._db, transactions=self._transactions)
        ):
            from branespace.data_layer.common.transactions.fact_readers.settings import (
                current_setting,
            )

            if (
                type(self._settings) is SQLiteSettingsStore
                and self._settings._connection is self._db
                and getattr(self._settings.get, "__func__", None) is _SETTING_GET
            ):
                observed = current_setting(
                    self,
                    self._coordinate,
                    dialect="sqlite",
                    decode_setting=setting_from_row,
                    decode_event=event_from_row,
                    encode=encode_canonical_json,
                )
                if observed is not NotImplemented:
                    return observed
            setting = self._settings.get(**self._coordinate)
            row = self._db.execute(
                "SELECT * FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.scope_type') = ? "
                "AND json_extract(payload_json, '$.scope_id') = ? "
                "AND json_extract(payload_json, '$.key') = ? ORDER BY sequence DESC LIMIT 1",
                (SETTING_EVENT_TYPE, *self._coordinate.values()),
            ).fetchone()
            if row is None and setting is None:
                return None, None
            if row is None or setting is None:
                raise ValueError("canonical_setting_projection_unavailable")
            event = event_from_row(row)
            if (
                event.source != SETTING_EVENT_SOURCE
                or event.actor_id != _ACTOR
                or not 1 <= event.sequence <= _MAX_REVISION
                or encode_canonical_json(to_json_compatible(event.payload))
                != encode_canonical_json(
                    self._coordinate | {"value": to_json_compatible(setting.value)}
                )
            ):
                raise ValueError("canonical_setting_projection_unavailable")
            return setting, event.sequence

    def replace(self, *, expected_revision, value, require_valid_current, scope=None):
        if expected_revision is not None and (
            type(expected_revision) is not int or not 1 <= expected_revision <= _MAX_REVISION
        ):
            raise ValueError("canonical_setting_revision_invalid")
        if self._transactions is not None or scope is not None:
            return self.replace_in_transaction(
                expected_revision=expected_revision,
                value=value,
                require_valid_current=require_valid_current,
                scope=scope,
            )
        with SQLiteUnitOfWork(self._db).transaction():
            return self.replace_in_transaction(
                expected_revision=expected_revision,
                value=value,
                require_valid_current=require_valid_current,
            )

    def replace_in_transaction(
        self, *, expected_revision, value, require_valid_current, scope=None
    ):
        if self._transactions is not None:
            self._transactions.require_active_for_connection(scope, connection=self._db)
        elif scope is not None:
            raise ValueError("canonical_setting_scope_unowned")
        if not self._db.in_transaction:
            raise ValueError("canonical_setting_transaction_required")
        if expected_revision is not None and (
            type(expected_revision) is not int or not 1 <= expected_revision <= _MAX_REVISION
        ):
            raise ValueError("canonical_setting_revision_invalid")
        current, revision = self.get_current()
        if revision != expected_revision:
            raise CanonicalSettingRevisionConflict("canonical_setting_revision_conflict")
        if current is not None:
            require_valid_current(current.value)
        if current is not None and to_json_compatible(current.value) == value:
            return current, revision
        SQLiteEventStore(self._db).append(
            event_type=SETTING_EVENT_TYPE,
            source=SETTING_EVENT_SOURCE,
            actor_id=_ACTOR,
            payload=self._coordinate | {"value": value},
        )
        self._settings.set_value(**self._coordinate, value=value)
        result = self.get_current()
        if to_json_compatible(result[0].value) != value:
            raise ValueError("canonical_setting_readback_unavailable")
        return result
