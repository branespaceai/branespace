"""Event-backed presentation results; no private plugin table or business writes."""

from branespace.data_layer.common.tool_results import view_results
from branespace.data_layer.common.tool_results.view_results import (
    validate_plugin_view_result_rows,
)
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE as BRANE_TYPE,
)
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_EVENT as EVENT
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_SOURCE as SOURCE


class SQLServerPluginViewResultStore:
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
                "SELECT e.id,b.id AS result_id FROM events e JOIN branes b ON "
                "b.source_event_id=e.id WHERE e.event_type=%(event_type)s AND "
                "e.source=%(source)s AND b.brane_type=%(brane_type)s AND ((CASE "
                "[__core__].core_json_type(e.payload_json,N'$',N'conversation_id') WHEN 0 "
                "THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                "'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                "CONVERT(varbinary(max),([__core__].core_json_scalar(e.payload_json,N'$',N'"
                "conversation_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varb"
                "inary(max),%(conversation)s)) AND (%(result_id)s IS NULL OR "
                "b.id=%(result_id)s) ORDER BY e.sequence DESC OFFSET 0 ROWS FETCH NEXT 32 "
                "ROWS ONLY"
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
