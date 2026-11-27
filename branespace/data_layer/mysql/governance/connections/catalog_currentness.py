"""MySQL predicates for the current saved catalog binding."""

from branespace.data_layer.common.agent_custody.graph_sets.catalog_bindings import (
    selected_currentness_query,
)
from branespace.kernel.domain.tools.remote.selection import catalog_selection_matches


def _currentness_parts(expected, *, selected_definitions=None):
    value = expected.record.payload
    if selected_definitions is not None and not catalog_selection_matches(
        expected,
        selected_definitions,
        original_catalog_digest=expected.terminal_fact["catalog_digest"],
    ):
        raise ValueError("Selected definitions do not belong to the saved observation.")
    parameters = {
        "sc_operation": value["operation_id"],
        "sc_source": value["authority_scope"]["remote_source_binding_digest"],
        "sc_client": value["authority_scope"]["remote_client_binding_digest"],
        "sc_connection": value["connection_id"],
        "sc_digest": expected.terminal_fact["catalog_digest"],
    }
    ctes = (
        "selected_observation AS (SELECT sequence FROM events WHERE event_type IN ( "
        "'kernel.agent_tool.catalog.reserved', 'kernel.agent_tool.catalog.dispatch_started', "
        "'kernel.agent_tool.catalog.observed', 'kernel.agent_tool.catalog.rejected') AND ((CASE WHEN "
        "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) "
        "COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
        "'$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
        "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE utf8mb4_0900_bin) END END)) "
        "= %(sc_operation)s AND event_type = 'kernel.agent_tool.catalog.observed'), later_conflict AS "
        "(SELECT later.payload_json FROM events later JOIN events reserved ON reserved.event_type = "
        "'kernel.agent_tool.catalog.reserved' AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(reserved.payload_json, '$.operation_id')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(reserved.payload_json, "
        "'$.operation_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(reserved.payload_json, '$.operation_id')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(reserved.payload_json, "
        "'$.operation_id')) COLLATE utf8mb4_0900_bin) END END)) = ((CASE WHEN CHAR_LENGTH(CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.operation_id')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.operation_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.operation_id')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.operation_id')) COLLATE utf8mb4_0900_bin) END END)) WHERE later.event_type = "
        "'kernel.agent_tool.catalog.observed' AND later.sequence > (SELECT sequence FROM "
        "selected_observation) AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.source_binding_digest')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.source_binding_digest')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.source_binding_digest')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.source_binding_digest')) COLLATE utf8mb4_0900_bin) END END)) = %(sc_source)s AND ((CASE WHEN "
        "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.client_binding_digest')) "
        "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.client_binding_digest')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.client_binding_digest')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.client_binding_digest')) COLLATE utf8mb4_0900_bin) END END)) = %(sc_client)s AND ((CASE WHEN "
        "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(reserved.payload_json, '$.record.connection_id')) "
        "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(reserved.payload_json, "
        "'$.record.connection_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
        "(JSON_TYPE(JSON_EXTRACT(reserved.payload_json, '$.record.connection_id')) COLLATE "
        "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(reserved.payload_json, "
        "'$.record.connection_id')) COLLATE utf8mb4_0900_bin) END END)) = %(sc_connection)s AND "
        "coalesce(((CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(later.payload_json, "
        "'$.catalog_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
        "(JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, '$.catalog_digest')) COLLATE utf8mb4_0900_bin) "
        "END)<=4000 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.catalog_digest')) "
        "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_json, "
        "'$.catalog_digest')) COLLATE utf8mb4_0900_bin) END END)), CHAR(0)) != %(sc_digest)s ORDER BY "
        "later.sequence LIMIT 1)"
    )
    ctes, parameters = selected_currentness_query(
        ctes,
        parameters,
        selected_definitions=selected_definitions,
        dialect="mysql",
    )
    query = (
        "SELECT selected_observation.sequence, later_conflict.payload_json AS conflict_payload_json FROM "
        "selected_observation LEFT JOIN later_conflict ON 1 = 1"
    )
    return ctes, query, parameters
