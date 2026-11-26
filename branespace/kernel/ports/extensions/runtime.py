from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import NotImplementedType
from typing import Any, Protocol

from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class RuntimeReadError(RuntimeError):
    """Runtime inspection could not return a complete valid page."""


@dataclass(frozen=True, slots=True)
class RunInspectionPrefix:
    """One Job, its unique Run and that Run's entire bounded Move inventory."""

    job: Job
    run: Run
    moves: tuple[Move, ...]


def inspection_prefix(store, job_id):
    acquire = getattr(store, "read_inspection_prefix", None)
    if acquire is not None:
        result = acquire(job_id)
        if type(result) is RunInspectionPrefix:
            return result
    return None


RUNTIME_READ_FAILED_REASON = "runtime state could not be read."


@dataclass(slots=True)
class RuntimeAllocation:
    """Identifiers as each initial row is allocated, including on an uncertain exit."""

    job: Job | None = None
    run: Run | None = None
    move: Move | None = None


@dataclass(frozen=True, slots=True)
class SingleMoveRows:
    """Unambiguous parent projections from one observation, with optional Job index evidence."""

    job: Job | None
    run: Run | None
    move: Move | None
    unique_invocation_id: str | None


def read_job_and_run(
    store, job_id: str, run_id: str, *, run_first: bool = False
) -> tuple[Job | None, Run | None]:
    """Acquire both independent parent records in the caller's current storage scope."""
    if getattr(type(store), "get_job_and_run", None) is not None:
        parents = store.get_job_and_run(job_id, run_id)
        if parents is not NotImplemented:
            return parents
    if run_first:
        run = store.get_run(run_id)
        return store.get_job(job_id), run
    return store.get_job(job_id), store.get_run(run_id)


class RuntimeCommands(Protocol):
    """Fixed Job/Run/Move and event writes in the caller's admitted transaction.

    Existing RuntimeService rules govern these commands. A storage observation
    acknowledges their complete successful writes, never arbitrary caller work.
    """

    def initialize_running_move(
        self,
        identities: tuple[str, str, str],
        *,
        scope: TransactionScope,
        job_type: str,
        job_payload: Mapping[str, Any],
        move_type: str,
        move_payload: Mapping[str, Any],
        job_actor: str | None,
        run_actor: str | None,
    ) -> tuple[Job, Run, Move] | NotImplementedType:
        """Start the given identities and return the post-write running records."""
        return NotImplemented

    def advance_sequence_move(
        self,
        *,
        scope: TransactionScope,
        run: Run,
        ordinal: int,
        move_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
        target: MoveState,
        current: Move | None = None,
    ) -> Move | NotImplementedType:
        """Allocate/start or settle the exact next Move and its ordered lifecycle events."""
        return NotImplemented

    def create_job_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        job_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> Job: ...

    def transition_job_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        job_id: str,
        state: JobState | str,
        actor_id: str | None,
    ) -> Job: ...

    def create_run_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        job_id: str,
        actor_id: str | None,
    ) -> Run: ...

    def transition_run_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        run_id: str,
        state: RunState | str,
        actor_id: str | None,
    ) -> Run: ...

    def create_move_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        run_id: str,
        move_type: str,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> Move: ...

    def transition_move_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        move_id: str,
        state: MoveState | str,
        actor_id: str | None,
    ) -> Move: ...


class RuntimeStore(Protocol):
    def read_inspection_prefix(self, job_id: str) -> RunInspectionPrefix | NotImplementedType:
        """Return a complete short prefix or decline for the ordinary paged reader."""
        return NotImplemented

    def read_jobs(self, *, limit: int) -> tuple[Job, ...]: ...

    def read_jobs_for_invocation(
        self, *, job_type: str, invocation_id: str, limit: int
    ) -> tuple[Job, ...]:
        """Bounded exact-string correlation, ordered by creation time then ID."""
        ...

    def read_jobs_for_agent_invocation(
        self,
        *,
        job_type: str,
        invocation_id: str,
        limit: int,
        offset: int = 0,
    ) -> tuple[Job, ...] | NotImplementedType:
        """Optional complete agent_run_invocation_id candidates in one snapshot.

        Keep ambiguous duplicate-key candidates; malformed rows fail the page.
        Order by creation time then ID. Readers that decline or lack this operation use the
        complete Job inventory, never the ordinary invocation_id selector.
        """
        ...

    def read_runs_for_job(self, *, job_id: str, limit: int) -> tuple[Run, ...]: ...

    def read_moves_for_run(
        self, *, run_id: str, limit: int, after_sequence: int = 0
    ) -> tuple[Move, ...]: ...

    def count_moves_for_run(self, *, run_id: str) -> int:
        """Aggregate on this session's snapshot without materializing Move rows."""
        ...

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job: ...

    def get_job(self, job_id: str) -> Job | None: ...

    def list_jobs(self) -> tuple[Job, ...]: ...

    def update_job_state(self, *, job_id: str, state: JobState) -> Job: ...

    def create_run(self, *, job_id: str) -> Run: ...

    def get_run(self, run_id: str) -> Run | None: ...

    def list_runs_for_job(self, job_id: str) -> tuple[Run, ...]: ...

    def update_run_state(self, *, run_id: str, state: RunState) -> Run: ...

    def create_move(
        self,
        *,
        run_id: str,
        move_type: str,
        payload: Mapping[str, Any],
    ) -> Move: ...

    def get_move(self, move_id: str) -> Move | None: ...

    def get_job_run_moves(
        self, job_id: str, run_id: str, move_ids: tuple[str, ...] = (), *, prefix_limit=None
    ):
        """Read the parents with exact Moves or a bounded, ordered Run prefix at one cut."""
        return NotImplemented

    def update_move_state(self, *, move_id: str, state: MoveState) -> Move: ...

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]: ...
