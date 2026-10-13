from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.settings import (
    Setting,
    require_non_empty,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.kernel.ports.substrate.settings import SETTINGS_READ_FAILED_REASON

from .dtos import SettingListResult, SettingResult

DEFAULT_SETTING_LIMIT = 50
MAX_SETTING_LIMIT = 100


def list_settings(
    *,
    home: Path | None,
    scope_type: str,
    scope_id: str,
    limit: int = DEFAULT_SETTING_LIMIT,
    storage_provider: PluginConfigurationProvider,
) -> SettingListResult:
    app_home = resolve_home(home)
    normalized_scope_type = require_non_empty("scope_type", scope_type)
    normalized_scope_id = require_non_empty("scope_id", scope_id)
    normalized_limit = validate_limit(limit)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            settings = session.settings_registry.list_for_scope(
                scope_type=normalized_scope_type,
                scope_id=normalized_scope_id,
                limit=normalized_limit,
            )
        # Disclose only after both snapshot and session settle successfully.
    except Exception:
        return SettingListResult(
            app_home=app_home,
            database_error=SETTINGS_READ_FAILED_REASON,
            scope_type=normalized_scope_type,
            scope_id=normalized_scope_id,
            limit=normalized_limit,
            returned_count=0,
            settings=(),
        )

    setting_results = tuple(setting_result(setting) for setting in settings)
    return SettingListResult(
        app_home=app_home,
        database_error=None,
        scope_type=normalized_scope_type,
        scope_id=normalized_scope_id,
        limit=normalized_limit,
        returned_count=len(setting_results),
        settings=setting_results,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_SETTING_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_SETTING_LIMIT}.")
    return value


def setting_result(setting: Setting) -> SettingResult:
    return SettingResult(
        scope_type=setting.scope_type,
        scope_id=setting.scope_id,
        key=setting.key,
        value=setting.value,
        created_at=setting.created_at,
        updated_at=setting.updated_at,
    )
