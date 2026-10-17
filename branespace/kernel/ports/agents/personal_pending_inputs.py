"""Caller-transaction local intent, separate from managed origin capture."""

from contextlib import AbstractContextManager
from typing import Protocol

from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.substrate.transactions import TransactionScope


class PersonalPendingInputReader(Protocol):
    def get(self, input_id: str) -> PendingInput | None: ...
    def list(self, session_id: str, *, active: bool = True) -> tuple[PendingInput, ...]: ...
    def control(self, session_id: str) -> dict: ...
    def latest_turn(self, session_id: str): ...
    def get_turn(self, turn_id: str): ...
    def routing_since_control(self, session_id: str): ...
    def command(self, record: PendingInput) -> dict:
        """Read captured execution fields from this exact private snapshot."""
        ...

    def steering_command(self, record: PendingInput) -> SteeringInputCommand:
        """Read exact captured steering fields from the caller's selected snapshot."""
        ...


class BoundPersonalPendingInputs(PersonalPendingInputReader, Protocol):
    def sessions(self) -> tuple[str, ...]: ...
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
    def advance(
        self, record: PendingInput, *, content: bytes | None = None, **changes
    ) -> PendingInput: ...
    def require_claim(self, record: PendingInput) -> PendingInput: ...
    def turn_for_run(self, run_id: str): ...
    def steering_count(self, turn_id: str) -> int: ...
    def active_route(self, session_id: str): ...
    def route_by_request(self, digest: str): ...
    def record_model_context(
        self, *, turn_id: str, run_id: str, invocation_id: str, input_ids: tuple[str, ...]
    ) -> None: ...


class PersonalPendingInputStore(Protocol):
    def reader(
        self, principal_scope: PrincipalScope
    ) -> AbstractContextManager[PersonalPendingInputReader]:
        """Read private facts inside the caller's coherent snapshot, without write authority."""
        ...

    def bound(
        self, principal_scope: PrincipalScope, scope: TransactionScope
    ) -> BoundPersonalPendingInputs: ...
