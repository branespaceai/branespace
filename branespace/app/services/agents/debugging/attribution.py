"""Canonical saved-Profile attribution without execution or inspection imports."""

from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.conversation_turns.work import (
    read_early_sequential_turn_run,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
)


def capture_profile_coordinates(connection, *, job, authority_scope, run_id, turn_id):
    """Treat caller metadata as a candidate; only canonical owner joins attribute it."""
    try:
        turn = SQLiteAgentSessionTurnStore(connection).get(turn_id)
        if turn is None:
            return None
        metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
        accepted = SQLiteEventStore(connection).get_event(turn.accepted_event_id)
        require_profile_lineage(turn, accepted, job, turn.selection.preset_id, metadata)
        if (
            read_early_sequential_turn_run(
                connection, turn=turn, job=job, authority_scope=authority_scope
            )
            != run_id
        ):
            return None
        return {
            "preset_id": turn.selection.preset_id,
            "preset_revision": turn.selection.preset_revision,
            "session_id": turn.conversation_id,
            "turn_id": turn.turn_id,
        }
    except Exception:
        return None


def require_profile_lineage(turn, accepted, job, preset_id, metadata):
    fields = {
        "preset_id": preset_id,
        "preset_revision": turn.selection.preset_revision,
        "turn_id": turn.turn_id,
        "conversation_id": turn.conversation_id,
        "execution_profile": turn.execution_profile,
    }
    if (
        accepted is None
        or turn.selection.preset_id != preset_id
        or accepted.event_type != AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE
        or accepted.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or (accepted.id, accepted.sequence)
        != (turn.accepted_event_id, turn.accepted_event_sequence)
        or any(accepted.payload.get(key) != value for key, value in fields.items())
        or job.job_type != "agent.run.v1"
        or metadata["execution_profile"] != turn.execution_profile
    ):
        raise ValueError
    for key in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
    ):
        if accepted.payload.get(key) != getattr(turn.selection, key) or metadata["binding"][
            key
        ] != getattr(turn.selection, key):
            raise ValueError
