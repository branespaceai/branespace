"""Build bounded SQLite selectors for current remote-catalog evidence."""

from branespace.data_layer.common.agent_custody.graph_sets.catalog_bindings import (
    selected_currentness_query,
)
from branespace.kernel.domain.tools.remote.selection import catalog_selection_matches


def _currentness_parts(expected, *, selected_definitions=None):
    """The ordinary complete observed-sequence/permanent-conflict query."""
    value = expected.record.payload
    parts = (
        (
            "selected_observation AS (\n                   SELECT sequence FROM events WHERE "
            "event_type IN (\n                       'kernel.agent_tool.catalog.reserved', "
            "'kernel.agent_tool.catalog.dispatch_started',\n                       "
            "'kernel.agent_tool.catalog.observed', "
            "'kernel.agent_tool.catalog.rejected')\n                   AND json_extract(payload_json, "
            "'$.operation_id') = :sc_operation\n                   AND event_type = "
            "'kernel.agent_tool.catalog.observed'\n                   ), later_conflict AS "
            "(\n                   SELECT later.payload_json FROM events AS later JOIN events AS "
            "reserved\n                   ON reserved.event_type IN (\n                       "
            "'kernel.agent_tool.catalog.reserved', "
            "'kernel.agent_tool.catalog.dispatch_started',\n                       "
            "'kernel.agent_tool.catalog.observed', "
            "'kernel.agent_tool.catalog.rejected')\n                   AND reserved.event_type = "
            "'kernel.agent_tool.catalog.reserved'\n                   AND "
            "json_extract(reserved.payload_json, '$.operation_id') =\n                       "
            "json_extract(later.payload_json, '$.operation_id')\n                   WHERE "
            "later.event_type = 'kernel.agent_tool.catalog.observed'\n                   AND "
            "later.sequence > (SELECT sequence FROM selected_observation)\n                   AND "
            "json_extract(later.payload_json, '$.source_binding_digest') = "
            ":sc_source\n                   AND json_extract(later.payload_json, "
            "'$.client_binding_digest') = :sc_client\n                   AND "
            "json_extract(reserved.payload_json, '$.record.connection_id') = "
            ":sc_connection\n                   AND coalesce(json_extract(later.payload_json, "
            "'$.catalog_digest'), '') != :sc_digest\n                   ORDER BY later.sequence LIMIT "
            "1\n                   )"
        ),
        (
            "SELECT selected_observation.sequence,\n                       "
            "later_conflict.payload_json AS conflict_payload_json\n                   FROM "
            "selected_observation LEFT JOIN later_conflict ON 1 = 1"
        ),
        {
            "sc_operation": value["operation_id"],
            "sc_source": value["authority_scope"]["remote_source_binding_digest"],
            "sc_client": value["authority_scope"]["remote_client_binding_digest"],
            "sc_connection": value["connection_id"],
            "sc_digest": expected.terminal_fact["catalog_digest"],
        },
    )

    if selected_definitions is not None and not catalog_selection_matches(
        expected,
        selected_definitions,
        original_catalog_digest=expected.terminal_fact["catalog_digest"],
    ):
        raise ValueError("Selected definitions do not belong to the saved observation.")
    ctes, query, parameters = parts
    ctes, parameters = selected_currentness_query(
        ctes,
        parameters,
        selected_definitions=selected_definitions,
        dialect="sqlite",
    )
    return ctes, query, parameters
