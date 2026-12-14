"""Event-backed presentation results; no private plugin table or business writes."""

from branespace.data_layer.common.tool_results import view_results
from branespace.data_layer.common.tool_results.view_results import (
    validate_plugin_view_result_rows,
)
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE as BRANE_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_EVENT as EVENT,
)
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_SOURCE as SOURCE,
)


class PostgreSQLPluginViewResultStore:
    __init__ = view_results.__init__
    _require_participants = view_results._require_participants
    _require_conversation = view_results._require_conversation
    capture = view_results.capture

    def read(self, *, principal_scope, conversation_id, result_id=None):
        self._require_participants()
        if self._conversations.get_private_session(conversation_id, principal_scope) is None:
            return ()
        rows = self._connection.execute(
            """SELECT e.id, b.id AS result_id FROM events AS e JOIN branes AS b ON b.source_event_id = e.id
               WHERE e.event_type = %s AND e.source = %s AND b.brane_type = %s
                 AND e.payload_json::json->>'conversation_id' = %s
                 AND (%s::text IS NULL OR b.id = %s) ORDER BY e.sequence DESC LIMIT 32""",
            (EVENT, SOURCE, BRANE_TYPE, conversation_id, result_id, result_id),
        ).fetchall()
        return validate_plugin_view_result_rows(self, rows)
