"""Validate the aggregate for a sequential Run against its durable Move prefix."""

from typing import Any


def move_aggregate_error(aggregate: dict[str, Any], *, prefix: Any) -> str | None:
    total = aggregate["total"]
    if (
        type(total) is not int
        or total != prefix.move_count
        or aggregate["distinct_sequences"] != total
        or aggregate["bad_prefix"] != 0
        or aggregate["bad_tail"] != 0
        or aggregate["foreign_moves"] != 0
        or aggregate["memory_moves"] > 1
        or aggregate["failed_computer_moves"] != 0
    ):
        return "Move prefix shape is invalid."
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
            return "empty Move prefix has a tail."
        return None
    if (
        aggregate["minimum_sequence"] != 1
        or aggregate["maximum_sequence"] != total
        or aggregate["tail_count"] != 1
        or aggregate["tail_id"] != prefix.last_move_id
        or aggregate["tail_state"] != prefix.last_move_state.value
        or aggregate["completed"] not in {total, total - 1}
    ):
        return "Move prefix projection is invalid."
    return None


def outer_shape_matches(
    aggregate: dict[str, Any],
    *,
    model,
    memory,
    computer,
    native_intents,
    native_traces,
    computer_operations,
    relation,
) -> bool:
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
        and model["selection_moves"] == model_count
        and model["intent_moves"] == model_count
        and model["foreign_rows"] == 0
        and memory["intents"] == memory_count
        and memory["operations"] == memory_count
        and memory_outcome_valid
        and computer["intents"] == computer_count
        and computer["terminals"] == aggregate["completed_computer_moves"]
        and computer["intent_moves"] == computer_count
        and computer["terminal_moves"] == aggregate["completed_computer_moves"]
        and computer["foreign_rows"] == 0
        and native_intents["intents"] == native_tool_count
        and native_intents["intent_moves"] == native_tool_count
        and native_intents["foreign_rows"] == 0
        and native_traces["traces"] == terminal_native_tool_count
        and native_traces["trace_moves"] == terminal_native_tool_count
        and native_traces["foreign_rows"] == 0
        and computer_operations["total"] == computer_count
        and computer_operations["distinct_operations"] == computer_count
        and computer_operations["distinct_moves"] == computer_count
        and computer_operations["terminal_recorded"] == aggregate["completed_computer_moves"]
        and computer_operations["intent_recorded"] == aggregate["running_computer_moves"]
        and computer_operations["invalid_rows"] == 0
        and relation["relation_count"] == completed_count
        and relation["noncompleted"] == 0
        and relation["wrong_role"] == 0
    )


def move_count_parameters(vocabulary, run_id: str, projected_total: int):
    return (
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


def counts_with_tail(row, tail) -> dict[str, Any]:
    return {
        **dict(row),
        "tail_id": None if not tail else tail[0]["id"],
        "tail_state": None if not tail else tail[0]["state"],
        "tail_count": len(tail),
    }


def model_event_parameters(vocabulary, run_id: str, invocation_id: str):
    return (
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


def memory_event_parameters(vocabulary, invocation_id: str):
    return (
        vocabulary.memory_intent_event_type,
        vocabulary.memory_outcome_event_type,
        vocabulary.memory_intent_event_type,
        vocabulary.memory_outcome_event_type,
        invocation_id,
        vocabulary.memory_recall_capability_name,
    )


def computer_event_parameters(vocabulary, run_id: str, invocation_id: str):
    return (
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


def native_intent_parameters(vocabulary, run_id: str, invocation_id: str):
    return (
        run_id,
        vocabulary.image_generation_move_type,
        vocabulary.web_search_move_type,
        vocabulary.native_tool_intent_event_type,
        invocation_id,
    )


def native_trace_parameters(vocabulary, run_id: str):
    return (
        vocabulary.image_generation_move_type,
        vocabulary.web_search_move_type,
        run_id,
        vocabulary.invocation_trace_event_type,
    )


def move_relation_parameters(vocabulary, run_id: str):
    return (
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
