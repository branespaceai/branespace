"""Canonical saved-Profile attribution without execution or adapter dependencies."""

from contextlib import nullcontext

from branespace.app.services.agents.debugging.history_facts import (
    require_early_profile_link,
    require_profile_lineage,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)


def capture_profile_coordinates(
    *, storage, job, authority_scope, run_id, turn_id, expected_history=None, storage_phase=None
):
    """Treat caller metadata as a candidate; canonical joins alone attribute it."""
    try:
        if storage_phase is not None:
            storage_phase.require()
            if storage is not storage_phase.session:
                raise ValueError("Profile attribution storage phase changed.")
        with nullcontext() if storage_phase is not None else storage.read_snapshot():
            history = storage.history.require_current(
                storage.admitted_history if expected_history is None else expected_history
            )
            turn = storage.turns.get(turn_id)
            run = storage.runtime.get_run(run_id)
            if turn is None or run is None or run.job_id != job.id:
                return None
            metadata = validate_recorded_sequential_agent_run_job_metadata(job.payload)
            require_profile_lineage(
                turn,
                storage.events.get_event(turn.accepted_event_id),
                job,
                turn.selection.preset_id,
                metadata,
            )
            require_early_profile_link(storage, turn, job, run, authority_scope)
            storage.history.require_current(history)
            return {
                "preset_id": turn.selection.preset_id,
                "preset_revision": turn.selection.preset_revision,
                "session_id": turn.conversation_id,
                "turn_id": turn.turn_id,
            }
    except Exception:
        return None
