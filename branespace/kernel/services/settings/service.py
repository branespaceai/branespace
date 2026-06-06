from __future__ import annotations

from typing import Any

from branespace.kernel.domain.settings import (
    SETTING_EVENT_SOURCE,
    SETTING_EVENT_TYPE,
    Setting,
    SettingsValidationError,
    require_non_empty,
    validate_secret_boundary,
)
from branespace.kernel.ports.events import EventAppender
from branespace.kernel.ports.settings import SettingsStore
from branespace.kernel.ports.transactions import TransactionManager


class SettingsService:
    def __init__(
        self,
        *,
        settings: SettingsStore,
        events: EventAppender,
        transactions: TransactionManager,
    ) -> None:
        self._settings = settings
        self._events = events
        self._transactions = transactions

    def set(
        self,
        *,
        scope_type: str,
        scope_id: str,
        key: str,
        value: Any,
        actor_id: str | None,
    ) -> Setting:
        normalized_scope_type = require_non_empty("scope_type", scope_type)
        normalized_scope_id = require_non_empty("scope_id", scope_id)
        normalized_key = require_non_empty("key", key)
        validate_secret_boundary(normalized_key, value)

        with self._transactions.transaction():
            self._settings.set_value(
                scope_type=normalized_scope_type,
                scope_id=normalized_scope_id,
                key=normalized_key,
                value=value,
            )
            self._events.append(
                event_type=SETTING_EVENT_TYPE,
                actor_id=actor_id,
                source=SETTING_EVENT_SOURCE,
                payload={
                    "scope_type": normalized_scope_type,
                    "scope_id": normalized_scope_id,
                    "key": normalized_key,
                    "value": value,
                },
            )
            setting = self._settings.get(
                scope_type=normalized_scope_type,
                scope_id=normalized_scope_id,
                key=normalized_key,
            )
            if setting is None:
                raise SettingsValidationError("Setting was not persisted.")
            return setting

    def get(self, *, scope_type: str, scope_id: str, key: str) -> Setting | None:
        return self._settings.get(
            scope_type=require_non_empty("scope_type", scope_type),
            scope_id=require_non_empty("scope_id", scope_id),
            key=require_non_empty("key", key),
        )
