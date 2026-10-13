"""Event-backed custody for the explicit response-construction selection."""

from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    CanonicalSettingRevisionConflict,
    EventBackedSettingStore,
)
from branespace.data_layer.sqlite.substrate.settings.legacy_agent_run_defaults import (
    require_no_legacy_agent_run_defaults,
)
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
    ResponseConstructionSelectionRevisionConflict,
    ResponseConstructionSelectionSnapshot,
    response_construction_selection_from_value,
)

RESPONSE_CONSTRUCTION_SELECTION_COORDINATE = {
    "scope_type": "app",
    "scope_id": "response_construction",
    "key": "selection.v1",
}


class SQLiteResponseConstructionSelectionStore(EventBackedSettingStore):
    def __init__(self, database, *, transactions=None):
        super().__init__(
            database,
            coordinate=RESPONSE_CONSTRUCTION_SELECTION_COORDINATE,
            transactions=transactions,
        )

    def inspect(self) -> ResponseConstructionSelectionSnapshot:
        if self._transactions is None:
            raise ValueError("response_construction_selection_session_required")
        setting, revision = self.get_current()
        if setting is None:
            require_no_legacy_agent_run_defaults(self._db)
        return ResponseConstructionSelectionSnapshot(
            revision,
            ResponseConstructionSelection()
            if setting is None
            else response_construction_selection_from_value(setting.value),
        )

    def replace_selection(self, *, expected_revision, selection, scope):
        ResponseConstructionSelectionSnapshot(expected_revision, selection)
        if self._transactions is None:
            raise ValueError("response_construction_selection_session_required")
        self._transactions.require_active_for_connection(scope, connection=self._db)
        self.inspect()
        try:
            self.replace_in_transaction(
                scope=scope,
                expected_revision=expected_revision,
                value=selection.value(),
                require_valid_current=response_construction_selection_from_value,
            )
        except CanonicalSettingRevisionConflict:
            raise ResponseConstructionSelectionRevisionConflict(
                "response_construction_selection_revision_conflict"
            ) from None
        return self.inspect()
