"""Exact-scope persistence for the bounded private managed text queue."""

from dataclasses import dataclass, field
from typing import Protocol

from branespace.kernel.domain.agents.sessions.managed_input_content import ManagedInputCommand
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
    PendingInputControl,
    PendingInputFact,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject
from branespace.kernel.ports.substrate.transactions import TransactionScope


@dataclass(frozen=True, slots=True)
class PendingInputInspection:
    """The input and origin validated together, never permission for later work."""

    input: PendingInputFact
    capture: ManagedPendingInputCapture

    def __post_init__(self):
        if (
            type(self.input) is not PendingInputFact
            or type(self.capture) is not ManagedPendingInputCapture
            or (self.input.record.input_id, self.input.record.session_id)
            != (self.capture.input_id, self.capture.session_id)
        ):
            raise PendingInputConflict("Managed input inspection has mismatched canonical facts.")


@dataclass(frozen=True, slots=True)
class PendingInputHead:
    """A revalidated writer-local fact bundle, not authentication or a permit."""

    input: PendingInputFact
    control: PendingInputControl
    capture: ManagedPendingInputCapture
    scope: TransactionScope = field(repr=False)


class ManagedInputContentStore(Protocol):
    """Normalized command capture in the same selected writer as its input."""

    def publish(
        self, *, brane_id: str, command: ManagedInputCommand, scope: TransactionScope
    ) -> StoredObject: ...
    def read(self, *, brane_id: str, object_id: ObjectId) -> ManagedInputCommand: ...


class PendingInputStore(Protocol):
    def inspect(
        self, session_id: str, input_id: str, *, scope: TransactionScope
    ) -> PendingInputInspection | None: ...
    def list_active_inspections(
        self, session_id: str, *, scope: TransactionScope
    ) -> tuple[PendingInputInspection, ...]: ...
    def get(
        self, session_id: str, input_id: str, *, scope: TransactionScope
    ) -> PendingInputFact | None: ...
    def list_active(
        self, session_id: str, *, scope: TransactionScope
    ) -> tuple[PendingInputFact, ...]: ...
    def control(self, session_id: str, *, scope: TransactionScope) -> PendingInputControl: ...
    def get_capture(
        self, session_id: str, input_id: str, *, scope: TransactionScope
    ) -> ManagedPendingInputCapture | None: ...
    def create(
        self,
        record: PendingInput,
        capture: ManagedPendingInputCapture,
        *,
        command: ManagedInputCommand,
        scope: TransactionScope,
    ) -> PendingInputFact: ...
    def update(
        self, record: PendingInput, *, previous: PendingInputFact, scope: TransactionScope
    ) -> PendingInputFact: ...
    def set_control(
        self,
        session_id: str,
        *,
        expected_revision: int,
        paused: bool,
        reviewed_turn_id: str | None = None,
        principal_scope: PrincipalScope,
        scope: TransactionScope,
    ) -> PendingInputControl: ...
    def require_head(
        self,
        session_id: str,
        input_id: str,
        *,
        expected_revision: int,
        expected_control_revision: int,
        node_id: str,
        enrollment_event_id: str,
        scope: TransactionScope,
    ) -> PendingInputHead: ...
