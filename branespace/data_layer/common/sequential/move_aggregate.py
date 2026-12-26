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
