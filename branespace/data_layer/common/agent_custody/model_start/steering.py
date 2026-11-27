"""Exact queue Run correlation and deletion evidence for a guarded model claim."""

from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.run_binding import input_run_turn_query


def steering_part(request, dialect):
    native = _Native(dialect)
    query = (
        "SELECT turn_id FROM (" + input_run_turn_query(dialect) + ") source_turns ORDER BY turn_id"
    )
    if dialect == "sqlserver":
        query = query.replace("SELECT turn_id", "SELECT TOP (2) turn_id", 1)
    else:
        query += " FETCH FIRST 2 ROWS ONLY" if dialect == "oracle" else " LIMIT 2"
    return (
        [
            "model_steering_turns AS (SELECT v.turn_id,ROW_NUMBER() OVER(ORDER BY v.turn_id) AS ordinal "
            "FROM (" + query + ") v)"
        ],
        [
            "SELECT 'model_steering' AS record_role,'1' AS record_key,ordinal AS record_position "
            "FROM model_steering_turns"
        ],
        [
            "mt.turn_id AS model_input_turn_id",
            "CASE WHEN EXISTS(SELECT 1 FROM "
            + native.table("private_conversation_deletions")
            + " WHERE conversation_id="
            + native.bind("model_input_conversation")
            + ") THEN 1 ELSE 0 END AS model_input_deleted",
        ],
        [
            "LEFT JOIN model_steering_turns mt ON k.record_role='model_steering' AND mt.ordinal=k.record_position"
        ],
        dict(
            input_run=request.run_id,
            input_turn_pattern="kernel.conversation.turn.%",
            model_input_conversation=request.conversation_id,
        ),
    )
