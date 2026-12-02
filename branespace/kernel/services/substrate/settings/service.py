from __future__ import annotations

from typing import Any

from branespace.kernel.domain.agents.construction.response_construction_selection import (
    is_response_construction_selection_coordinate,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    COMPUTER_SHELL_SELECTION_KEY,
    COMPUTER_SHELL_SELECTION_SCOPE,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    is_plugin_settings_document_coordinate,
)
from branespace.kernel.domain.governance.agent_run_policy import is_agent_run_policy_coordinate
from branespace.kernel.domain.governance.computer_delegation_policy import (
    is_computer_delegation_policy_coordinate,
)
from branespace.kernel.domain.substrate.settings import (
    SETTING_EVENT_SOURCE,
    SETTING_EVENT_TYPE,
    Setting,
    SettingsValidationError,
    require_non_empty,
    validate_setting_value,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.settings import SettingsStore
from branespace.kernel.ports.substrate.transactions import TransactionManager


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
        _reject_plugin_settings_document_coordinate(
            scope_type=normalized_scope_type,
            key=normalized_key,
        )
        _reject_typed_host_setting_coordinate(
            scope_type=normalized_scope_type, scope_id=normalized_scope_id, key=normalized_key
        )
        validate_setting_value(normalized_key, value)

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
        normalized_scope_type = require_non_empty("scope_type", scope_type)
        normalized_scope_id = require_non_empty("scope_id", scope_id)
        normalized_key = require_non_empty("key", key)
        _reject_plugin_settings_document_coordinate(
            scope_type=normalized_scope_type,
            key=normalized_key,
        )
        _reject_typed_host_setting_coordinate(
            scope_type=normalized_scope_type, scope_id=normalized_scope_id, key=normalized_key
        )
        return self._settings.get(
            scope_type=normalized_scope_type,
            scope_id=normalized_scope_id,
            key=normalized_key,
        )


def _reject_plugin_settings_document_coordinate(*, scope_type: str, key: str) -> None:
    if is_plugin_settings_document_coordinate(scope_type=scope_type, key=key):
        raise SettingsValidationError(
            "plugin settings documents require the typed plugin settings service."
        )


def _reject_typed_host_setting_coordinate(*, scope_type: str, scope_id: str, key: str) -> None:
    from branespace.kernel.domain.models.reasoning import (
        PROFILE_REASONING_KEY,
        PROFILE_REASONING_SCOPE,
    )

    if scope_type == PROFILE_REASONING_SCOPE and key == PROFILE_REASONING_KEY:
        raise SettingsValidationError("Profile reasoning effort requires its saved profile.")
    if scope_type == COMPUTER_SHELL_SELECTION_SCOPE and key == COMPUTER_SHELL_SELECTION_KEY:
        raise SettingsValidationError("Computer shell selection requires its reviewed setup.")
    coordinate = {"scope_type": scope_type, "scope_id": scope_id, "key": key}
    if is_agent_run_policy_coordinate(**coordinate):
        raise SettingsValidationError("Agent run policy requires its typed policy service.")
    if is_computer_delegation_policy_coordinate(**coordinate):
        raise SettingsValidationError(
            "computer delegation policy requires its typed policy service."
        )
    if is_response_construction_selection_coordinate(**coordinate):
        raise SettingsValidationError(
            "response construction selection requires its typed selection service."
        )
