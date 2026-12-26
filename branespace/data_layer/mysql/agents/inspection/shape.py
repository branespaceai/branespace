"""MySQL aggregates for bounded failed-model Run diagnostics."""

from typing import Any

from pymysql import Connection

from branespace.data_layer.common.sequential.move_aggregate import (
    computer_event_parameters,
    counts_with_tail,
    memory_event_parameters,
    model_event_parameters,
    move_aggregate_error,
    move_count_parameters,
    move_relation_parameters,
    native_intent_parameters,
    native_trace_parameters,
    outer_shape_matches,
)
from branespace.data_layer.mysql.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.kernel.ports.tools.inspection import SequentialInspectionVocabulary


def _move_aggregate(
    connection: Connection,
    *,
    run_id: str,
    projected_total: int,
    vocabulary: SequentialInspectionVocabulary,
) -> dict[str, Any]:
    row = native_row(
        connection,
        (
            "SELECT COUNT(*) AS total, COUNT(DISTINCT sequence) AS distinct_sequences, "
            "MIN(sequence) AS minimum_sequence, MAX(sequence) AS maximum_sequence, "
            "COALESCE(SUM(CASE WHEN state = 'completed' THEN 1 ELSE 0 END), 0) AS "
            "completed, COALESCE(SUM(CASE WHEN sequence < %(1)s AND state != 'completed' "
            "THEN 1 ELSE 0 END), 0) AS bad_prefix, COALESCE(SUM(CASE WHEN sequence = %(2)s "
            "AND state NOT IN ('completed','running','failed') THEN 1 ELSE 0 END), 0) AS "
            "bad_tail, COALESCE(SUM(CASE WHEN STRCMP(move_type,%(3)s)=0 THEN 1 ELSE 0 "
            "END), 0) AS memory_moves, COALESCE(SUM(CASE WHEN STRCMP(move_type,%(4)s)=0 "
            "THEN 1 ELSE 0 END), 0) AS model_moves, COALESCE(SUM(CASE WHEN "
            "STRCMP(move_type,%(5)s)=0 THEN 1 ELSE 0 END), 0) AS computer_moves, "
            "COALESCE(SUM(CASE WHEN STRCMP(move_type,%(6)s)=0 THEN 1 ELSE 0 END), 0) AS "
            "image_generation_moves, COALESCE(SUM(CASE WHEN STRCMP(move_type,%(7)s)=0 THEN "
            "1 ELSE 0 END), 0) AS web_search_moves, COALESCE(SUM(CASE WHEN "
            "STRCMP(move_type,%(8)s)=0 AND state = 'completed' THEN 1 ELSE 0 END), 0) AS "
            "completed_memory_moves, COALESCE(SUM(CASE WHEN STRCMP(move_type,%(9)s)=0 AND "
            "state = 'running' THEN 1 ELSE 0 END), 0) AS running_memory_moves, "
            "COALESCE(SUM(CASE WHEN STRCMP(move_type,%(10)s)=0 AND state = 'completed' "
            "THEN 1 ELSE 0 END), 0) AS completed_computer_moves, COALESCE(SUM(CASE WHEN "
            "STRCMP(move_type,%(11)s)=0 AND state = 'running' THEN 1 ELSE 0 END), 0) AS "
            "running_computer_moves, COALESCE(SUM(CASE WHEN STRCMP(move_type,%(12)s)=0 AND "
            "state = 'failed' THEN 1 ELSE 0 END), 0) AS failed_computer_moves, "
            "COALESCE(SUM(CASE WHEN (STRCMP(move_type,%(13)s)=0 OR "
            "STRCMP(move_type,%(14)s)=0) AND state = 'completed' THEN 1 ELSE 0 END), 0) AS "
            "completed_native_tool_moves, COALESCE(SUM(CASE WHEN "
            "(STRCMP(move_type,%(15)s)=0 OR STRCMP(move_type,%(16)s)=0) AND state = "
            "'running' THEN 1 ELSE 0 END), 0) AS running_native_tool_moves, "
            "COALESCE(SUM(CASE WHEN (STRCMP(move_type,%(17)s)=0 OR "
            "STRCMP(move_type,%(18)s)=0) AND state = 'failed' THEN 1 ELSE 0 END), 0) AS "
            "failed_native_tool_moves, COALESCE(SUM(CASE WHEN (STRCMP(move_type,%(19)s)<>0 "
            "AND STRCMP(move_type,%(20)s)<>0 AND STRCMP(move_type,%(21)s)<>0 AND "
            "STRCMP(move_type,%(22)s)<>0 AND STRCMP(move_type,%(23)s)<>0) THEN 1 ELSE 0 "
            "END), 0) AS foreign_moves FROM moves WHERE run_id = %(24)s"
        ),
        native_bindings(move_count_parameters(vocabulary, run_id, projected_total)),
    )
    if row is None:
        raise ValueError("Move aggregate is unavailable.")
    tail = native_rows(
        connection,
        "SELECT id, state FROM moves WHERE run_id = %(1)s AND sequence = %(2)s LIMIT 2",
        native_bindings((run_id, projected_total)),
    )
    return counts_with_tail(row, tail)


def _require_move_aggregate(aggregate: dict[str, Any], *, prefix: Any) -> None:
    if (error := move_aggregate_error(aggregate, prefix=prefix)) is not None:
        raise ValueError(error)


def _outer_shape_is_valid(
    connection: Connection,
    *,
    run_id: str,
    invocation_id: str,
    aggregate: dict[str, Any],
    vocabulary: SequentialInspectionVocabulary,
) -> bool:
    model = native_row(
        connection,
        (
            "SELECT COALESCE(SUM(CASE WHEN event_type = %(1)s THEN 1 ELSE 0 END), 0) AS "
            "selections, COALESCE(SUM(CASE WHEN event_type = %(2)s THEN 1 ELSE 0 END), 0) "
            "AS intents, COUNT(DISTINCT CASE WHEN event_type = %(3)s THEN (CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) "
            "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
            "n, '$.move_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END END) END) AS selection_moves, "
            "COUNT(DISTINCT CASE WHEN event_type = %(4)s THEN (CASE WHEN CHAR_LENGTH(CASE "
            "WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END END) END) AS intent_moves, "
            "COALESCE(SUM(CASE WHEN NOT EXISTS ( SELECT 1 FROM moves WHERE moves.id = "
            "(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json"
            ", '$.move_id')) COLLATE utf8mb4_0900_bin) END END) AND moves.run_id = %(5)s "
            "AND STRCMP(moves.move_type,%(6)s)=0 ) THEN 1 ELSE 0 END), 0) AS foreign_rows "
            "FROM events WHERE event_type IN (%(7)s, %(8)s) AND (CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) = %(9)s"
        ),
        native_bindings(model_event_parameters(vocabulary, run_id, invocation_id)),
    )
    memory = native_row(
        connection,
        (
            "SELECT COALESCE(SUM(CASE WHEN event_type = %(1)s THEN 1 ELSE 0 END), 0) AS "
            "intents, COALESCE(SUM(CASE WHEN event_type = %(2)s THEN 1 ELSE 0 END), 0) AS "
            "outcomes, COUNT(DISTINCT (CASE WHEN CHAR_LENGTH(CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.operation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.operation_id')) COLLATE utf8mb4_0900_bin) END END)) AS operations FROM "
            "events WHERE event_type IN (%(3)s, %(4)s) AND (CASE WHEN CHAR_LENGTH(CASE "
            "WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.parent_operation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.parent_operation_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.parent_operation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.parent_operation_id')) COLLATE utf8mb4_0900_bin) END END) = %(5)s AND "
            "STRCMP((CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.capability_name')) "
            "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
            "n, '$.capability_name')) COLLATE utf8mb4_0900_bin) END),%(6)s)=0"
        ),
        native_bindings(memory_event_parameters(vocabulary, invocation_id)),
    )
    computer = native_row(
        connection,
        (
            "SELECT COALESCE(SUM(CASE WHEN event_type = %(1)s THEN 1 ELSE 0 END), 0) AS "
            "intents, COALESCE(SUM(CASE WHEN event_type = %(2)s THEN 1 ELSE 0 END), 0) AS "
            "terminals, COUNT(DISTINCT CASE WHEN event_type = %(3)s THEN (CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) "
            "COLLATE utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_jso"
            "n, '$.move_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END END) END) AS intent_moves, "
            "COUNT(DISTINCT CASE WHEN event_type = %(4)s THEN (CASE WHEN CHAR_LENGTH(CASE "
            "WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END END) END) AS terminal_moves, "
            "COALESCE(SUM(CASE WHEN NOT EXISTS ( SELECT 1 FROM moves WHERE moves.id = "
            "(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json"
            ", '$.move_id')) COLLATE utf8mb4_0900_bin) END END) AND moves.run_id = %(5)s "
            "AND STRCMP(moves.move_type,%(6)s)=0 ) THEN 1 ELSE 0 END), 0) AS foreign_rows "
            "FROM events WHERE event_type IN (%(7)s, %(8)s) AND (CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) = %(9)s"
        ),
        native_bindings(computer_event_parameters(vocabulary, run_id, invocation_id)),
    )
    native_intents = native_row(
        connection,
        (
            "SELECT COUNT(*) AS intents, COUNT(DISTINCT (CASE WHEN CHAR_LENGTH(CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin) END END)) AS intent_moves, "
            "COALESCE(SUM(CASE WHEN NOT EXISTS ( SELECT 1 FROM moves WHERE moves.id = "
            "(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, "
            "'$.move_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.move_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json"
            ", '$.move_id')) COLLATE utf8mb4_0900_bin) END END) AND moves.run_id = %(1)s "
            "AND (STRCMP(moves.move_type,%(2)s)=0 OR STRCMP(moves.move_type,%(3)s)=0) ) "
            "THEN 1 ELSE 0 END), 0) AS foreign_rows FROM events WHERE event_type = %(4)s "
            "AND (CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) = %(5)s"
        ),
        native_bindings(native_intent_parameters(vocabulary, run_id, invocation_id)),
    )
    native_traces = native_row(
        connection,
        (
            "SELECT COUNT(*) AS traces, COUNT(DISTINCT moves.id) AS trace_moves, "
            "COALESCE(SUM(CASE WHEN (STRCMP(moves.move_type,%(1)s)<>0 AND "
            "STRCMP(moves.move_type,%(2)s)<>0) THEN 1 ELSE 0 END), 0) AS foreign_rows FROM "
            "events JOIN moves ON moves.run_id = %(3)s AND moves.id = (CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(events.payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(events.payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=36 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(events.payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(events.payload_json"
            ", '$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) WHERE "
            "events.event_type = %(4)s"
        ),
        native_bindings(native_trace_parameters(vocabulary, run_id)),
    )
    computer_operations = native_row(
        connection,
        (
            "SELECT COUNT(*) AS total, COUNT(DISTINCT operations.operation_id) AS "
            "distinct_operations, COUNT(DISTINCT operations.move_id) AS distinct_moves, "
            "COALESCE(SUM(CASE WHEN operations.state = 'terminal_recorded' THEN 1 ELSE 0 "
            "END), 0) AS terminal_recorded, COALESCE(SUM(CASE WHEN operations.state = "
            "'intent_recorded' THEN 1 ELSE 0 END), 0) AS intent_recorded, "
            "COALESCE(SUM(CASE WHEN moves.id IS NULL OR moves.run_id != %(1)s OR "
            "STRCMP(moves.move_type,%(2)s)<>0 OR (operations.state = 'terminal_recorded' "
            "AND moves.state != 'completed') OR (operations.state = 'intent_recorded' AND "
            "moves.state != 'running') THEN 1 ELSE 0 END), 0) AS invalid_rows FROM "
            "agent_run_sequential_computer_operations operations LEFT JOIN moves ON "
            "moves.id = operations.move_id WHERE operations.run_id = %(3)s"
        ),
        native_bindings((run_id, vocabulary.computer_move_type, run_id)),
    )
    relation = native_row(
        connection,
        (
            "SELECT COUNT(DISTINCT relations.id) AS relation_count, COALESCE(SUM(CASE WHEN "
            "moves.state != 'completed' THEN 1 ELSE 0 END), 0) AS noncompleted, "
            "COALESCE(SUM(CASE WHEN (relations.relation_type = %(1)s AND "
            "STRCMP(moves.move_type,%(2)s)<>0) OR (relations.relation_type = %(3)s AND "
            "STRCMP(moves.move_type,%(4)s)<>0) OR (relations.relation_type = %(5)s AND "
            "STRCMP(moves.move_type,%(6)s)<>0) OR (relations.relation_type = %(7)s AND "
            "(STRCMP(moves.move_type,%(8)s)<>0 AND STRCMP(moves.move_type,%(9)s)<>0)) THEN "
            "1 ELSE 0 END), 0) AS wrong_role FROM relations JOIN relation_participants "
            "anchors ON anchors.relation_id = relations.id JOIN moves ON "
            "anchors.target_type = 'move' AND anchors.target_id = moves.id WHERE "
            "moves.run_id = %(10)s AND relations.relation_type IN (%(11)s, %(12)s, %(13)s, "
            "%(14)s)"
        ),
        native_bindings(move_relation_parameters(vocabulary, run_id)),
    )
    return outer_shape_matches(
        aggregate,
        model=model,
        memory=memory,
        computer=computer,
        native_intents=native_intents,
        native_traces=native_traces,
        computer_operations=computer_operations,
        relation=relation,
    )
