"""Caller-transaction local intent, separate from managed origin capture."""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnRecord,
)
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.substrate.transactions import TransactionScope


@dataclass(frozen=True, slots=True)
class PersonalQueueControl:
    session_id: str
    revision: int
    paused: bool
    reviewed_turn_id: str | None

    def payload(self) -> dict:
        return dict(
            session_id=self.session_id,
            revision=self.revision,
            paused=self.paused,
            reviewed_turn_id=self.reviewed_turn_id,
        )


@dataclass(frozen=True, slots=True)
class PersonalQueueSnapshotFacts:
    """Immutable observations; they grant no mutation or dispatch authority."""

    session: AgentSessionRecord
    inputs: tuple[PendingInput, ...]
    control: PersonalQueueControl
    route_since_control: RoutingAttempt | None
    turns: tuple[tuple[str, AgentSessionTurnRecord | None], ...]
    latest_route: RoutingAttempt | None = None


class PersonalPendingInputReader(Protocol):
    def snapshot_facts(self, session_id: str) -> PersonalQueueSnapshotFacts:
        """Acquire queue reconciliation facts in one fixed, current read operation."""
        ...

    def snapshot_for_enqueue(
        self, session_id: str, input_id: str
    ) -> tuple[PersonalQueueSnapshotFacts, PendingInput | None]:
        """Acquire this queue and the global command identity in the same operation."""
        return self.snapshot_facts(session_id), self.get(input_id)

    def ledger_is_empty(self) -> bool:
        """Confirm absence of both canonical input events and projected input rows."""
        ...

    def has_work_candidates(self) -> bool:
        """Fresh canonical inventory hint; positive results still require writer admission."""
        ...

    def get(self, input_id: str) -> PendingInput | None: ...
    def list(self, session_id: str, *, active: bool = True) -> tuple[PendingInput, ...]: ...
    def control(self, session_id: str) -> dict: ...
    def latest_turn(self, session_id: str): ...
    def get_turn(self, turn_id: str): ...
    def turn_for_run(self, run_id: str):
        """Read the exact projected/canonical Run-to-turn join in this snapshot."""
        ...

    def routing_since_control(self, session_id: str): ...
    def active_route(self, session_id: str): ...
    def route_by_request(self, digest: str): ...
    def command(self, record: PendingInput) -> dict:
        """Read captured execution fields from this exact private snapshot."""
        ...

    def steering_command(self, record: PendingInput) -> SteeringInputCommand:
        """Read exact captured steering fields from the caller's selected snapshot."""
        ...


class BoundPersonalPendingInputs(PersonalPendingInputReader, Protocol):
    def sessions(self) -> tuple[str, ...]: ...
    def pending_signal_at_entry(self):
        """Optional existing worker observation used to coalesce duplicate wakeups."""
        return None

    def rebuild_commands(self, input_id: str) -> None:
        """Reconstruct this owned input's command revisions in the caller's writer."""
        ...

    def set_control(
        self,
        session_id: str,
        *,
        expected_revision: int,
        paused: bool,
        reviewed_turn_id: str | None = None,
    ) -> dict: ...
    def put(
        self,
        record: PendingInput,
        *,
        previous: PendingInput | None = None,
        content: bytes | None = None,
    ) -> PendingInput: ...
    def link_accepted_turn(self, record: PendingInput, accepted) -> PendingInput:
        """Link the current private turn to its dispatching input in this writer."""
        ...

    def settle_linked_input(self, session_id, input_id, revision, turn_id):
        """Return the completed current input or decline for ordinary reconciliation."""
        return NotImplemented

    def advance(
        self, record: PendingInput, *, content: bytes | None = None, **changes
    ) -> PendingInput: ...
    def require_claim(self, record: PendingInput) -> PendingInput: ...
    def steering_count(self, turn_id: str) -> int: ...
    def record_model_context(
        self, *, turn_id: str, run_id: str, invocation_id: str, input_ids: tuple[str, ...]
    ) -> None: ...


class PersonalPendingInputStore(Protocol):
    def preparation_input(self, principal: PrincipalScope, session_id: str, input_id: str):
        """Return current conversation ownership and input for a read-only preparation check."""
        return NotImplemented

    def reader(
        self, principal_scope: PrincipalScope
    ) -> AbstractContextManager[PersonalPendingInputReader]:
        """Read private facts inside the caller's coherent snapshot, without write authority."""
        ...

    def bound(
        self, principal_scope: PrincipalScope, scope: TransactionScope
    ) -> BoundPersonalPendingInputs: ...
