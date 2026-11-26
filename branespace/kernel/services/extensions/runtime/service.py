from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
    RuntimeValidationError,
    is_terminal_job_state,
    is_terminal_run_state,
    require_non_empty,
    validate_job_state,
    validate_job_transition,
    validate_move_state_value,
    validate_move_transition,
    validate_payload,
    validate_run_state_value,
    validate_run_transition,
)
from branespace.kernel.ports.extensions.runtime import RuntimeStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


def start_job_and_run(service, *, scope, job_type, job_payload, job_actor, run_actor):
    """Record the four ordered parent lifecycle events through the existing state machine."""
    job = service.create_job_in_current_transaction(
        scope=scope, job_type=job_type, payload=job_payload, actor_id=job_actor
    )
    running_job = service.transition_job_in_current_transaction(
        scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id=job_actor
    )
    run = service.create_run_in_current_transaction(scope=scope, job_id=job.id, actor_id=run_actor)
    running_run = service.transition_run_in_current_transaction(
        scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id=run_actor
    )
    return job, run, running_job, running_run


def start_initial_move(
    service,
    allocation,
    *,
    scope,
    job_type,
    job_payload,
    move_type,
    move_payload,
    job_actor,
    run_actor,
):
    """Record the six ordered lifecycle facts in the single writer supplied by the caller."""
    allocation.job, allocation.run, _, _ = start_job_and_run(
        service,
        scope=scope,
        job_type=job_type,
        job_payload=job_payload,
        job_actor=job_actor,
        run_actor=run_actor,
    )
    allocation.move = service.create_move_in_current_transaction(
        scope=scope,
        run_id=allocation.run.id,
        move_type=move_type,
        payload=move_payload,
        actor_id=run_actor,
    )
    service.transition_move_in_current_transaction(
        scope=scope, move_id=allocation.move.id, state=MoveState.RUNNING, actor_id=run_actor
    )


def finish_single_move(
    service,
    *,
    scope,
    job_id,
    run_id,
    move_id,
    move_state,
    run_state,
    job_state,
    job_actor,
    run_actor,
):
    """Settle from child to parent through the existing validated transitions."""
    move = service.transition_move_in_current_transaction(
        scope=scope, move_id=move_id, state=move_state, actor_id=run_actor
    )
    run = service.transition_run_in_current_transaction(
        scope=scope, run_id=run_id, state=run_state, actor_id=run_actor
    )
    job = service.transition_job_in_current_transaction(
        scope=scope, job_id=job_id, state=job_state, actor_id=job_actor
    )
    return move, run, job


def job_creation_payload(job_id, job_type, state, payload):
    return {"job_id": job_id, "job_type": job_type, "state": state.value, "payload": dict(payload)}


def job_transition_payload(job_id, previous, target):
    return {"job_id": job_id, "from_state": previous.value, "to_state": target.value}


def run_creation_payload(run_id, job_id, state):
    return {"run_id": run_id, "job_id": job_id, "state": state.value}


def run_transition_payload(run_id, job_id, previous, target):
    return {
        "run_id": run_id,
        "job_id": job_id,
        "from_state": previous.value,
        "to_state": target.value,
    }


def move_creation_payload(move_id, run_id, sequence, move_type, state, payload):
    return {
        "move_id": move_id,
        "run_id": run_id,
        "sequence": sequence,
        "move_type": move_type,
        "state": state.value,
        "payload": dict(payload),
    }


def move_transition_payload(move_id, run_id, previous, target):
    return {
        "move_id": move_id,
        "run_id": run_id,
        "from_state": previous.value,
        "to_state": target.value,
    }


class RuntimeService:
    def __init__(
        self,
        *,
        runtime: RuntimeStore,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._runtime = runtime
        self._events = events
        self._transactions = transactions

    def create_job(
        self,
        *,
        job_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> Job:
        normalized_job_type = require_non_empty("job_type", job_type)
        validate_payload(payload)

        with self._transactions.transaction() as scope:
            return self.create_job_in_current_transaction(
                scope=scope,
                job_type=normalized_job_type,
                payload=payload,
                actor_id=actor_id,
            )

    def create_job_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        job_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> Job:
        self._transactions.require_active(scope)
        normalized_job_type = require_non_empty("job_type", job_type)
        validate_payload(payload)

        job = self._runtime.create_job(job_type=normalized_job_type, payload=payload)
        self._events.append(
            event_type=JOB_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=RUNTIME_EVENT_SOURCE,
            payload=job_creation_payload(job.id, job.job_type, job.state, job.payload),
        )
        return job

    def transition_job(
        self,
        *,
        job_id: str,
        state: JobState | str,
        actor_id: str | None,
    ) -> Job:
        normalized_job_id = require_non_empty("job_id", job_id)
        normalized_state = validate_job_state(state)

        with self._transactions.transaction() as scope:
            return self.transition_job_in_current_transaction(
                scope=scope,
                job_id=normalized_job_id,
                state=normalized_state,
                actor_id=actor_id,
            )

    def transition_job_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        job_id: str,
        state: JobState | str,
        actor_id: str | None,
    ) -> Job:
        self._transactions.require_active(scope)
        normalized_job_id = require_non_empty("job_id", job_id)
        normalized_state = validate_job_state(state)

        job = self._required_job(normalized_job_id)
        validate_job_transition(job.state, normalized_state)
        updated_job = self._runtime.update_job_state(
            job_id=normalized_job_id,
            state=normalized_state,
        )
        self._events.append(
            event_type=JOB_STATE_CHANGED_EVENT_TYPE,
            actor_id=actor_id,
            source=RUNTIME_EVENT_SOURCE,
            payload=job_transition_payload(updated_job.id, job.state, updated_job.state),
        )
        return updated_job

    def create_run(self, *, job_id: str, actor_id: str | None) -> Run:
        normalized_job_id = require_non_empty("job_id", job_id)

        with self._transactions.transaction() as scope:
            return self.create_run_in_current_transaction(
                scope=scope,
                job_id=normalized_job_id,
                actor_id=actor_id,
            )

    def create_run_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        job_id: str,
        actor_id: str | None,
    ) -> Run:
        self._transactions.require_active(scope)
        normalized_job_id = require_non_empty("job_id", job_id)

        job = self._required_job(normalized_job_id)
        if is_terminal_job_state(job.state):
            raise RuntimeValidationError("cannot create run for terminal job.")
        run = self._runtime.create_run(job_id=normalized_job_id)
        self._events.append(
            event_type=RUN_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=RUNTIME_EVENT_SOURCE,
            payload=run_creation_payload(run.id, run.job_id, run.state),
        )
        return run

    def transition_run(
        self,
        *,
        run_id: str,
        state: RunState | str,
        actor_id: str | None,
    ) -> Run:
        normalized_run_id = require_non_empty("run_id", run_id)
        normalized_state = validate_run_state_value(state)

        with self._transactions.transaction() as scope:
            return self.transition_run_in_current_transaction(
                scope=scope,
                run_id=normalized_run_id,
                state=normalized_state,
                actor_id=actor_id,
            )

    def transition_run_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        run_id: str,
        state: RunState | str,
        actor_id: str | None,
    ) -> Run:
        self._transactions.require_active(scope)
        normalized_run_id = require_non_empty("run_id", run_id)
        normalized_state = validate_run_state_value(state)

        run = self._required_run(normalized_run_id)
        validate_run_transition(run.state, normalized_state)
        updated_run = self._runtime.update_run_state(
            run_id=normalized_run_id,
            state=normalized_state,
        )
        self._events.append(
            event_type=RUN_STATE_CHANGED_EVENT_TYPE,
            actor_id=actor_id,
            source=RUNTIME_EVENT_SOURCE,
            payload=run_transition_payload(
                updated_run.id, updated_run.job_id, run.state, updated_run.state
            ),
        )
        return updated_run

    def create_move(
        self,
        *,
        run_id: str,
        move_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> Move:
        normalized_run_id = require_non_empty("run_id", run_id)
        normalized_move_type = require_non_empty("move_type", move_type)
        validate_payload(payload)

        with self._transactions.transaction() as scope:
            return self.create_move_in_current_transaction(
                scope=scope,
                run_id=normalized_run_id,
                move_type=normalized_move_type,
                payload=payload,
                actor_id=actor_id,
            )

    def create_move_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        run_id: str,
        move_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> Move:
        self._transactions.require_active(scope)
        normalized_run_id = require_non_empty("run_id", run_id)
        normalized_move_type = require_non_empty("move_type", move_type)
        validate_payload(payload)

        run = self._required_run(normalized_run_id)
        if is_terminal_run_state(run.state):
            raise RuntimeValidationError("cannot create move for terminal run.")
        move = self._runtime.create_move(
            run_id=normalized_run_id,
            move_type=normalized_move_type,
            payload=payload,
        )
        self._events.append(
            event_type=MOVE_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=RUNTIME_EVENT_SOURCE,
            payload=move_creation_payload(
                move.id, move.run_id, move.sequence, move.move_type, move.state, move.payload
            ),
        )
        return move

    def transition_move(
        self,
        *,
        move_id: str,
        state: MoveState | str,
        actor_id: str | None,
    ) -> Move:
        normalized_move_id = require_non_empty("move_id", move_id)
        normalized_state = validate_move_state_value(state)

        with self._transactions.transaction() as scope:
            return self.transition_move_in_current_transaction(
                scope=scope,
                move_id=normalized_move_id,
                state=normalized_state,
                actor_id=actor_id,
            )

    def transition_move_in_current_transaction(
        self,
        *,
        scope: TransactionScope | None,
        move_id: str,
        state: MoveState | str,
        actor_id: str | None,
    ) -> Move:
        self._transactions.require_active(scope)
        normalized_move_id = require_non_empty("move_id", move_id)
        normalized_state = validate_move_state_value(state)

        move = self._required_move(normalized_move_id)
        validate_move_transition(move.state, normalized_state)
        updated_move = self._runtime.update_move_state(
            move_id=normalized_move_id,
            state=normalized_state,
        )
        self._events.append(
            event_type=MOVE_STATE_CHANGED_EVENT_TYPE,
            actor_id=actor_id,
            source=RUNTIME_EVENT_SOURCE,
            payload=move_transition_payload(
                updated_move.id, updated_move.run_id, move.state, updated_move.state
            ),
        )
        return updated_move

    def _required_job(self, job_id: str) -> Job:
        job = self._runtime.get_job(job_id)
        if job is None:
            raise RuntimeValidationError(f"job not found: {job_id}.")
        return job

    def _required_run(self, run_id: str) -> Run:
        run = self._runtime.get_run(run_id)
        if run is None:
            raise RuntimeValidationError(f"run not found: {run_id}.")
        return run

    def _required_move(self, move_id: str) -> Move:
        move = self._runtime.get_move(move_id)
        if move is None:
            raise RuntimeValidationError(f"move not found: {move_id}.")
        return move
