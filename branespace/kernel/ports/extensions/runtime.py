from __future__ import annotations

from collections.abc import Mapping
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


RUNTIME_READ_FAILED_REASON = "runtime state could not be read."


class RuntimeCommands(Protocol):
    """Fixed Job/Run/Move and event writes in the caller's admitted transaction.

    Existing RuntimeService rules govern these commands. A storage observation
    acknowledges their complete successful writes, never arbitrary caller work.
    """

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
        self, *, scope: TransactionScope, job_id: str, actor_id: str | None,
    ) -> Run: ...

    def transition_run_in_current_transaction(
        self, *, scope: TransactionScope, run_id: str, state: RunState | str,
        actor_id: str | None,
    ) -> Run: ...

    def create_move_in_current_transaction(
        self, *, scope: TransactionScope, run_id: str, move_type: str,
        payload: Mapping[str, Any], actor_id: str | None,
    ) -> Move: ...

    def transition_move_in_current_transaction(
        self, *, scope: TransactionScope, move_id: str, state: MoveState | str,
        actor_id: str | None,
    ) -> Move: ...


class RuntimeStore(Protocol):
    def read_jobs(self, *, limit: int) -> tuple[Job, ...]: ...

    def read_jobs_for_invocation(
        self, *, job_type: str, invocation_id: str, limit: int
    ) -> tuple[Job, ...]:
        """Bounded exact-string correlation, ordered by creation time then ID."""
        ...

    def read_jobs_for_agent_invocation(
        self, *, job_type: str, invocation_id: str, limit: int, offset: int = 0,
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

    def update_move_state(self, *, move_id: str, state: MoveState) -> Move: ...

    def list_moves_for_run(self, run_id: str) -> tuple[Move, ...]: ...
