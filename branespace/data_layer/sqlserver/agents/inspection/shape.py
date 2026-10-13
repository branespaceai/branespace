"""SQLServer aggregates for bounded failed-model Run diagnostics."""

from typing import Any

from pyodbc import Connection

from branespace.data_layer.sqlserver.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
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
            "bad_tail, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(3)s) THEN 0 WHEN "
            "move_type IS NULL OR %(3)s IS NULL THEN NULL ELSE 1 END)=0 THEN 1 ELSE 0 "
            "END), 0) AS memory_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(4)s) THEN 0 WHEN "
            "move_type IS NULL OR %(4)s IS NULL THEN NULL ELSE 1 END)=0 THEN 1 ELSE 0 "
            "END), 0) AS model_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(5)s) THEN 0 WHEN "
            "move_type IS NULL OR %(5)s IS NULL THEN NULL ELSE 1 END)=0 THEN 1 ELSE 0 "
            "END), 0) AS computer_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(6)s) THEN 0 WHEN "
            "move_type IS NULL OR %(6)s IS NULL THEN NULL ELSE 1 END)=0 THEN 1 ELSE 0 "
            "END), 0) AS image_generation_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(7)s) THEN 0 WHEN "
            "move_type IS NULL OR %(7)s IS NULL THEN NULL ELSE 1 END)=0 THEN 1 ELSE 0 "
            "END), 0) AS web_search_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(8)s) THEN 0 WHEN "
            "move_type IS NULL OR %(8)s IS NULL THEN NULL ELSE 1 END)=0 AND state = "
            "'completed' THEN 1 ELSE 0 END), 0) AS completed_memory_moves, "
            "COALESCE(SUM(CASE WHEN (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(va"
            "rbinary(max),%(9)s) THEN 0 WHEN move_type IS NULL OR %(9)s IS NULL THEN NULL "
            "ELSE 1 END)=0 AND state = 'running' THEN 1 ELSE 0 END), 0) AS "
            "running_memory_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(10)s) THEN 0 WHEN "
            "move_type IS NULL OR %(10)s IS NULL THEN NULL ELSE 1 END)=0 AND state = "
            "'completed' THEN 1 ELSE 0 END), 0) AS completed_computer_moves, "
            "COALESCE(SUM(CASE WHEN (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(va"
            "rbinary(max),%(11)s) THEN 0 WHEN move_type IS NULL OR %(11)s IS NULL THEN "
            "NULL ELSE 1 END)=0 AND state = 'running' THEN 1 ELSE 0 END), 0) AS "
            "running_computer_moves, COALESCE(SUM(CASE WHEN (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(12)s) THEN 0 WHEN "
            "move_type IS NULL OR %(12)s IS NULL THEN NULL ELSE 1 END)=0 AND state = "
            "'failed' THEN 1 ELSE 0 END), 0) AS failed_computer_moves, COALESCE(SUM(CASE "
            "WHEN ((CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(13"
            ")s) THEN 0 WHEN move_type IS NULL OR %(13)s IS NULL THEN NULL ELSE 1 END)=0 "
            "OR (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(14)s)"
            " THEN 0 WHEN move_type IS NULL OR %(14)s IS NULL THEN NULL ELSE 1 END)=0) AND "
            "state = 'completed' THEN 1 ELSE 0 END), 0) AS completed_native_tool_moves, "
            "COALESCE(SUM(CASE WHEN ((CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(v"
            "arbinary(max),%(15)s) THEN 0 WHEN move_type IS NULL OR %(15)s IS NULL THEN "
            "NULL ELSE 1 END)=0 OR (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(var"
            "binary(max),%(16)s) THEN 0 WHEN move_type IS NULL OR %(16)s IS NULL THEN NULL "
            "ELSE 1 END)=0) AND state = 'running' THEN 1 ELSE 0 END), 0) AS "
            "running_native_tool_moves, COALESCE(SUM(CASE WHEN ((CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(17)s) THEN 0 WHEN "
            "move_type IS NULL OR %(17)s IS NULL THEN NULL ELSE 1 END)=0 OR (CASE WHEN "
            "CONVERT(varbinary(max),move_type)=CONVERT(varbinary(max),%(18)s) THEN 0 WHEN "
            "move_type IS NULL OR %(18)s IS NULL THEN NULL ELSE 1 END)=0) AND state = "
            "'failed' THEN 1 ELSE 0 END), 0) AS failed_native_tool_moves, "
            "COALESCE(SUM(CASE WHEN ((CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(v"
            "arbinary(max),%(19)s) THEN 0 WHEN move_type IS NULL OR %(19)s IS NULL THEN "
            "NULL ELSE 1 END)<>0 AND (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(v"
            "arbinary(max),%(20)s) THEN 0 WHEN move_type IS NULL OR %(20)s IS NULL THEN "
            "NULL ELSE 1 END)<>0 AND (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(v"
            "arbinary(max),%(21)s) THEN 0 WHEN move_type IS NULL OR %(21)s IS NULL THEN "
            "NULL ELSE 1 END)<>0 AND (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(v"
            "arbinary(max),%(22)s) THEN 0 WHEN move_type IS NULL OR %(22)s IS NULL THEN "
            "NULL ELSE 1 END)<>0 AND (CASE WHEN CONVERT(varbinary(max),move_type)=CONVERT(v"
            "arbinary(max),%(23)s) THEN 0 WHEN move_type IS NULL OR %(23)s IS NULL THEN "
            "NULL ELSE 1 END)<>0) THEN 1 ELSE 0 END), 0) AS foreign_moves FROM moves WHERE "
            "run_id = %(24)s"
        ),
        native_bindings(
            (
                projected_total,
                projected_total,
                vocabulary.memory_move_type,
                vocabulary.model_move_type,
                vocabulary.computer_move_type,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                vocabulary.memory_move_type,
                vocabulary.memory_move_type,
                vocabulary.computer_move_type,
                vocabulary.computer_move_type,
                vocabulary.computer_move_type,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                vocabulary.memory_move_type,
                vocabulary.model_move_type,
                vocabulary.computer_move_type,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                run_id,
            )
        ),
    )
    if row is None:
        raise ValueError("Move aggregate is unavailable.")
    tail = native_rows(
        connection,
        "SELECT TOP (2) id, state FROM moves WHERE run_id = %(1)s AND sequence = %(2)s ",
        native_bindings((run_id, projected_total)),
    )
    return {
        **dict(row),
        "tail_id": None if not tail else tail[0]["id"],
        "tail_state": None if not tail else tail[0]["state"],
        "tail_count": len(tail),
    }


def _require_move_aggregate(aggregate: dict[str, Any], *, prefix: Any) -> None:
    total = aggregate["total"]
    if (
        type(total) is not int
        or total != prefix.move_count
        or aggregate["distinct_sequences"] != total
        or (aggregate["bad_prefix"] != 0)
        or (aggregate["bad_tail"] != 0)
        or (aggregate["foreign_moves"] != 0)
        or (aggregate["memory_moves"] > 1)
        or (aggregate["failed_computer_moves"] != 0)
    ):
        raise ValueError("Move prefix shape is invalid.")
    if total == 0:
        if any(
            value is not None
            for value in (
                aggregate["minimum_sequence"],
                aggregate["maximum_sequence"],
                aggregate["tail_id"],
                aggregate["tail_state"],
                prefix.last_move_id,
                prefix.last_move_state,
            )
        ):
            raise ValueError("empty Move prefix has a tail.")
        return
    if (
        aggregate["minimum_sequence"] != 1
        or aggregate["maximum_sequence"] != total
        or aggregate["tail_count"] != 1
        or (aggregate["tail_id"] != prefix.last_move_id)
        or (aggregate["tail_state"] != prefix.last_move_state.value)
        or (aggregate["completed"] not in {total, total - 1})
    ):
        raise ValueError("Move prefix projection is invalid.")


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
            "AS intents, COUNT(DISTINCT CASE WHEN event_type = %(3)s THEN CASE WHEN "
            "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8) END END) AS selection_moves, COUNT(DISTINCT "
            "CASE WHEN event_type = %(4)s THEN CASE WHEN "
            "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8) END END) AS intent_moves, COALESCE(SUM(CASE "
            "WHEN NOT EXISTS ( SELECT 1 FROM moves WHERE moves.id = CASE WHEN "
            "(LEN((([__core__].core_json_scalar(events.payload_json,N'$',N'move_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(events.payload_json,N'$',N'move_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END AND moves.run_id = %(5)s AND (CASE "
            "WHEN CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(6)s) "
            "THEN 0 WHEN moves.move_type IS NULL OR %(6)s IS NULL THEN NULL ELSE 1 END)=0 "
            ") THEN 1 ELSE 0 END), 0) AS foreign_rows FROM events WHERE event_type IN "
            "(%(7)s, %(8)s) AND CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N"
            "'$',N'invocation_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36"
            " THEN ([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END = %(9)s"
        ),
        native_bindings(
            (
                vocabulary.model_selection_event_type,
                vocabulary.model_intent_event_type,
                vocabulary.model_selection_event_type,
                vocabulary.model_intent_event_type,
                run_id,
                vocabulary.model_move_type,
                vocabulary.model_selection_event_type,
                vocabulary.model_intent_event_type,
                invocation_id,
            )
        ),
    )
    memory = native_row(
        connection,
        (
            "SELECT COALESCE(SUM(CASE WHEN event_type = %(1)s THEN 1 ELSE 0 END), 0) AS "
            "intents, COALESCE(SUM(CASE WHEN event_type = %(2)s THEN 1 ELSE 0 END), 0) AS "
            "outcomes, COUNT(DISTINCT CASE WHEN (LEN((([__core__].core_json_scalar(payload_"
            "json,N'$',N'operation_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1"
            ")<=36 THEN ([__core__].core_json_scalar(payload_json,N'$',N'operation_id',N'1'"
            ") COLLATE Latin1_General_100_BIN2_UTF8) END) AS operations FROM events WHERE "
            "event_type IN (%(3)s, %(4)s) AND CASE WHEN "
            "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'parent_operation_id',N'"
            "1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(payload_json,N'$',N'parent_operation_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END = %(5)s AND (CASE WHEN "
            "CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'capabi"
            "lity_name',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max)"
            ",%(6)s) THEN 0 WHEN ([__core__].core_json_scalar(payload_json,N'$',N'capabilit"
            "y_name',N'1') COLLATE Latin1_General_100_BIN2_UTF8) IS NULL OR %(6)s IS NULL "
            "THEN NULL ELSE 1 END)=0"
        ),
        native_bindings(
            (
                vocabulary.memory_intent_event_type,
                vocabulary.memory_outcome_event_type,
                vocabulary.memory_intent_event_type,
                vocabulary.memory_outcome_event_type,
                invocation_id,
                vocabulary.memory_recall_capability_name,
            )
        ),
    )
    computer = native_row(
        connection,
        (
            "SELECT COALESCE(SUM(CASE WHEN event_type = %(1)s THEN 1 ELSE 0 END), 0) AS "
            "intents, COALESCE(SUM(CASE WHEN event_type = %(2)s THEN 1 ELSE 0 END), 0) AS "
            "terminals, COUNT(DISTINCT CASE WHEN event_type = %(3)s THEN CASE WHEN "
            "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8) END END) AS intent_moves, COUNT(DISTINCT CASE "
            "WHEN event_type = %(4)s THEN CASE WHEN (LEN((([__core__].core_json_scalar(payl"
            "oad_json,N'$',N'move_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)"
            "<=36 THEN ([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END END) AS terminal_moves, "
            "COALESCE(SUM(CASE WHEN NOT EXISTS ( SELECT 1 FROM moves WHERE moves.id = CASE "
            "WHEN (LEN((([__core__].core_json_scalar(events.payload_json,N'$',N'move_id',N'"
            "1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(events.payload_json,N'$',N'move_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END AND moves.run_id = %(5)s AND (CASE "
            "WHEN CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(6)s) "
            "THEN 0 WHEN moves.move_type IS NULL OR %(6)s IS NULL THEN NULL ELSE 1 END)=0 "
            ") THEN 1 ELSE 0 END), 0) AS foreign_rows FROM events WHERE event_type IN "
            "(%(7)s, %(8)s) AND CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N"
            "'$',N'invocation_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36"
            " THEN ([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END = %(9)s"
        ),
        native_bindings(
            (
                vocabulary.computer_intent_event_type,
                vocabulary.computer_terminal_event_type,
                vocabulary.computer_intent_event_type,
                vocabulary.computer_terminal_event_type,
                run_id,
                vocabulary.computer_move_type,
                vocabulary.computer_intent_event_type,
                vocabulary.computer_terminal_event_type,
                invocation_id,
            )
        ),
    )
    native_intents = native_row(
        connection,
        (
            "SELECT COUNT(*) AS intents, COUNT(DISTINCT CASE WHEN "
            "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(payload_json,N'$',N'move_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8) END) AS intent_moves, COALESCE(SUM(CASE WHEN "
            "NOT EXISTS ( SELECT 1 FROM moves WHERE moves.id = CASE WHEN "
            "(LEN((([__core__].core_json_scalar(events.payload_json,N'$',N'move_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(events.payload_json,N'$',N'move_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END AND moves.run_id = %(1)s AND ((CASE "
            "WHEN CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(2)s) "
            "THEN 0 WHEN moves.move_type IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)=0 "
            "OR (CASE WHEN CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%"
            "(3)s) THEN 0 WHEN moves.move_type IS NULL OR %(3)s IS NULL THEN NULL ELSE 1 "
            "END)=0) ) THEN 1 ELSE 0 END), 0) AS foreign_rows FROM events WHERE event_type "
            "= %(4)s AND CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N'$',N'i"
            "nvocation_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(payload_json,N'$',N'invocation_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8) END = %(5)s"
        ),
        native_bindings(
            (
                run_id,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                vocabulary.native_tool_intent_event_type,
                invocation_id,
            )
        ),
    )
    native_traces = native_row(
        connection,
        (
            "SELECT COUNT(*) AS traces, COUNT(DISTINCT moves.id) AS trace_moves, "
            "COALESCE(SUM(CASE WHEN ((CASE WHEN CONVERT(varbinary(max),moves.move_type)=CON"
            "VERT(varbinary(max),%(1)s) THEN 0 WHEN moves.move_type IS NULL OR %(1)s IS "
            "NULL THEN NULL ELSE 1 END)<>0 AND (CASE WHEN "
            "CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(2)s) THEN 0 "
            "WHEN moves.move_type IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)<>0) THEN "
            "1 ELSE 0 END), 0) AS foreign_rows FROM events JOIN moves ON moves.run_id = "
            "%(3)s AND moves.id = CASE WHEN (LEN((([__core__].core_json_scalar(events.paylo"
            "ad_json,N'$',N'invocation_id',N'1') COLLATE "
            "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=36 THEN "
            "([__core__].core_json_scalar(events.payload_json,N'$',N'invocation_id',N'1') "
            "COLLATE Latin1_General_100_BIN2_UTF8) END WHERE events.event_type = %(4)s"
        ),
        native_bindings(
            (
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                run_id,
                vocabulary.invocation_trace_event_type,
            )
        ),
    )
    computer_operations = native_row(
        connection,
        (
            "SELECT COUNT(*) AS total, COUNT(DISTINCT operations.operation_id) AS "
            "distinct_operations, COUNT(DISTINCT operations.move_id) AS distinct_moves, "
            "COALESCE(SUM(CASE WHEN operations.state = 'terminal_recorded' THEN 1 ELSE 0 "
            "END), 0) AS terminal_recorded, COALESCE(SUM(CASE WHEN operations.state = "
            "'intent_recorded' THEN 1 ELSE 0 END), 0) AS intent_recorded, "
            "COALESCE(SUM(CASE WHEN moves.id IS NULL OR moves.run_id != %(1)s OR (CASE "
            "WHEN CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(2)s) "
            "THEN 0 WHEN moves.move_type IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)<>0 "
            "OR (operations.state = 'terminal_recorded' AND moves.state != 'completed') OR "
            "(operations.state = 'intent_recorded' AND moves.state != 'running') THEN 1 "
            "ELSE 0 END), 0) AS invalid_rows FROM agent_run_sequential_computer_operations "
            "operations LEFT JOIN moves ON moves.id = operations.move_id WHERE "
            "operations.run_id = %(3)s"
        ),
        native_bindings((run_id, vocabulary.computer_move_type, run_id)),
    )
    relation = native_row(
        connection,
        (
            "SELECT COUNT(DISTINCT relations.id) AS relation_count, COALESCE(SUM(CASE WHEN "
            "moves.state != 'completed' THEN 1 ELSE 0 END), 0) AS noncompleted, "
            "COALESCE(SUM(CASE WHEN (relations.relation_type = %(1)s AND (CASE WHEN "
            "CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(2)s) THEN 0 "
            "WHEN moves.move_type IS NULL OR %(2)s IS NULL THEN NULL ELSE 1 END)<>0) OR "
            "(relations.relation_type = %(3)s AND (CASE WHEN "
            "CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(4)s) THEN 0 "
            "WHEN moves.move_type IS NULL OR %(4)s IS NULL THEN NULL ELSE 1 END)<>0) OR "
            "(relations.relation_type = %(5)s AND (CASE WHEN "
            "CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(6)s) THEN 0 "
            "WHEN moves.move_type IS NULL OR %(6)s IS NULL THEN NULL ELSE 1 END)<>0) OR "
            "(relations.relation_type = %(7)s AND ((CASE WHEN "
            "CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(8)s) THEN 0 "
            "WHEN moves.move_type IS NULL OR %(8)s IS NULL THEN NULL ELSE 1 END)<>0 AND "
            "(CASE WHEN CONVERT(varbinary(max),moves.move_type)=CONVERT(varbinary(max),%(9)"
            "s) THEN 0 WHEN moves.move_type IS NULL OR %(9)s IS NULL THEN NULL ELSE 1 "
            "END)<>0)) THEN 1 ELSE 0 END), 0) AS wrong_role FROM relations JOIN "
            "relation_participants anchors ON anchors.relation_id = relations.id JOIN "
            "moves ON anchors.target_type = 'move' AND anchors.target_id = moves.id WHERE "
            "moves.run_id = %(10)s AND relations.relation_type IN (%(11)s, %(12)s, %(13)s, "
            "%(14)s)"
        ),
        native_bindings(
            (
                vocabulary.memory_relation_type,
                vocabulary.memory_move_type,
                vocabulary.model_relation_type,
                vocabulary.model_move_type,
                vocabulary.computer_relation_type,
                vocabulary.computer_move_type,
                vocabulary.native_tool_relation_type,
                vocabulary.image_generation_move_type,
                vocabulary.web_search_move_type,
                run_id,
                vocabulary.memory_relation_type,
                vocabulary.model_relation_type,
                vocabulary.computer_relation_type,
                vocabulary.native_tool_relation_type,
            )
        ),
    )
    model_count = aggregate["model_moves"]
    memory_count = aggregate["memory_moves"]
    computer_count = aggregate["computer_moves"]
    native_tool_count = aggregate["image_generation_moves"] + aggregate["web_search_moves"]
    terminal_native_tool_count = (
        aggregate["completed_native_tool_moves"] + aggregate["failed_native_tool_moves"]
    )
    completed_count = aggregate["completed"]
    memory_outcomes = memory["outcomes"]
    memory_outcome_valid = (
        memory_outcomes == aggregate["completed_memory_moves"]
        if aggregate["completed_memory_moves"] or aggregate["running_memory_moves"]
        else memory_outcomes <= memory_count
    )
    return bool(
        model["selections"] == model_count
        and model["intents"] == model_count
        and (model["selection_moves"] == model_count)
        and (model["intent_moves"] == model_count)
        and (model["foreign_rows"] == 0)
        and (memory["intents"] == memory_count)
        and (memory["operations"] == memory_count)
        and memory_outcome_valid
        and (computer["intents"] == computer_count)
        and (computer["terminals"] == aggregate["completed_computer_moves"])
        and (computer["intent_moves"] == computer_count)
        and (computer["terminal_moves"] == aggregate["completed_computer_moves"])
        and (computer["foreign_rows"] == 0)
        and (native_intents["intents"] == native_tool_count)
        and (native_intents["intent_moves"] == native_tool_count)
        and (native_intents["foreign_rows"] == 0)
        and (native_traces["traces"] == terminal_native_tool_count)
        and (native_traces["trace_moves"] == terminal_native_tool_count)
        and (native_traces["foreign_rows"] == 0)
        and (computer_operations["total"] == computer_count)
        and (computer_operations["distinct_operations"] == computer_count)
        and (computer_operations["distinct_moves"] == computer_count)
        and (computer_operations["terminal_recorded"] == aggregate["completed_computer_moves"])
        and (computer_operations["intent_recorded"] == aggregate["running_computer_moves"])
        and (computer_operations["invalid_rows"] == 0)
        and (relation["relation_count"] == completed_count)
        and (relation["noncompleted"] == 0)
        and (relation["wrong_role"] == 0)
    )
