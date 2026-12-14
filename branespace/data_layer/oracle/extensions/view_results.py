"""Event-backed presentation results; no private plugin table or business writes."""

from branespace.data_layer.common.tool_results import view_results
from branespace.data_layer.common.tool_results.view_results import (
    validate_plugin_view_result_rows,
)
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE as BRANE_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_EVENT as EVENT
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_SOURCE as SOURCE


class OraclePluginViewResultStore:
    __init__ = view_results.__init__
    _require_participants = view_results._require_participants
    _require_conversation = view_results._require_conversation
    capture = view_results.capture

    def read(self, *, principal_scope, conversation_id, result_id=None):
        self._require_participants()
        if self._conversations.get_private_session(conversation_id, principal_scope) is None:
            return ()
        rows = native_rows(
            self._connection,
            (
                "SELECT e.id,b.id AS result_id FROM events e JOIN branes b ON b.source_event_id=e.id "
                "WHERE e.event_type=:event_type AND e.source=:source AND b.brane_type=:brane_type AND "
                'JSON_EXISTS(e.payload_json, \'$?(@.conversation_id.type() == "string" && '
                '@.conversation_id == $conversation)\' PASSING :conversation AS "conversation") AND '
                "(:result_id IS NULL OR b.id=:result_id) ORDER BY e.sequence DESC FETCH FIRST 32 ROWS "
                "ONLY"
            ),
            {
                "event_type": EVENT,
                "source": SOURCE,
                "brane_type": BRANE_TYPE,
                "conversation": conversation_id,
                "result_id": result_id,
            },
        )
        return validate_plugin_view_result_rows(self, rows)
