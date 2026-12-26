"""Checks on managed queue evidence already read by a native session."""


def reviewed_turn_matches(row, first, latest, owner, session_id, turn_id, source):
    provider = first.payload.get("agent_provider_plugin_id")
    terminal_actor = (
        provider if row["state"] in {"failed", "outcome_unknown"} else owner.principal_id
    )
    return not (
        row["conversation_id"] != session_id
        or row["state"] not in {"failed", "cancelled", "outcome_unknown"}
        or first.source != source
        or latest.source != source
        or first.actor_id != owner.principal_id
        or type(provider) is not str
        or not provider
        or row["agent_provider_plugin_id"] != provider
        or latest.actor_id != terminal_actor
        or first.payload.get("turn_id") != turn_id
        or latest.payload.get("turn_id") != turn_id
        or latest.payload.get("conversation_id") != session_id
        or first.id != row["accepted_event_id"]
        or first.sequence != row["accepted_event_sequence"]
        or latest.id != row["latest_event_id"]
        or latest.sequence != row["latest_event_sequence"]
        or latest.event_type != "kernel.conversation.turn." + row["state"]
        or latest.payload.get("previous_revision") != row["revision"] - 1
    )


def review_required(latest_turn, control):
    return (
        latest_turn is not None
        and latest_turn.state.value in {"failed", "cancelled", "outcome_unknown"}
        and (
            control.reviewed_turn_id != latest_turn.turn_id
            or control.source_event_sequence is None
            or control.source_event_sequence <= latest_turn.latest_event_sequence
        )
    )


def head_matches(items, control, input_id, expected_revision, expected_control_revision):
    return not (
        type(expected_revision) is not int
        or type(expected_control_revision) is not int
        or control.paused
        or control.revision != expected_control_revision
        or not items
        or any(item.record.state != "pending" for item in items)
        or items[0].record.input_id != input_id
        or items[0].record.revision != expected_revision
    )
