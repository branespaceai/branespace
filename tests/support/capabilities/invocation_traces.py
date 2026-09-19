from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"

HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"


def read_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()
