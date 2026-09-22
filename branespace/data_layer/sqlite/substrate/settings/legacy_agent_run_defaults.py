"""Read-only custody for the retired request template during startup conversion."""

from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    EventBackedSettingStore,
)

LEGACY_AGENT_RUN_DEFAULTS_COORDINATE = {
    "scope_type": "app",
    "scope_id": "agentic_engine",
    "key": "run_defaults.v1",
}


def read_legacy_agent_run_defaults(connection):
    return EventBackedSettingStore(
        connection, coordinate=LEGACY_AGENT_RUN_DEFAULTS_COORDINATE
    ).get_current()


def require_no_legacy_agent_run_defaults(connection) -> None:
    setting, _ = read_legacy_agent_run_defaults(connection)
    if setting is not None:
        raise ValueError("legacy_agent_run_defaults_migration_required")
