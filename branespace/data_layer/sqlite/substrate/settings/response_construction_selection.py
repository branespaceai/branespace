"""Event-backed custody for the explicit response-construction selection."""

from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    EventBackedSettingStore,
)

RESPONSE_CONSTRUCTION_SELECTION_COORDINATE = {
    "scope_type": "app",
    "scope_id": "response_construction",
    "key": "selection.v1",
}


class SQLiteResponseConstructionSelectionStore(EventBackedSettingStore):
    def __init__(self, database):
        super().__init__(database, coordinate=RESPONSE_CONSTRUCTION_SELECTION_COORDINATE)
