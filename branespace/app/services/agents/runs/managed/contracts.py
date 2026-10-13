"""Internal origin/service calls; these values confer no wire authority."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid5

from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
    BoundModelControllerSnapshot,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunProviderResult
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.scoped_permissions import validate_scope_digest
from branespace.kernel.domain.substrate.events import Event


def validate_attachment_recipient(attachments, recipient_digest):
    """A confirmation names the exact displayed model authority, never a grant."""
    if attachments:
        validate_scope_digest(recipient_digest)
    elif recipient_digest is not None:
        raise ValueError("An attachment recipient requires selected material.")


def managed_input_operation_id(input_id: str) -> str:
    """One origin operation per input, materialized only at first promotion.

    Editing unaccepted content does not allocate an attempt. Once custody exists,
    neither another revision nor a new process can mint a replacement operation.
    """
    if type(input_id) is not str or str(UUID(input_id)) != input_id:
        raise ValueError("Managed pending input identity is invalid.")
    return str(uuid5(UUID(input_id), "branespace.managed-pending-input-operation.v1"))


@dataclass(frozen=True, slots=True)
class ManagedModelDispatch:
    child_model_invocation_id: str
    intent_event: Event
    started_event: Event
    retained_authority_id: str
    retained_authority_revision: int

    def __post_init__(self):
        for value in (self.child_model_invocation_id, self.retained_authority_id):
            if type(value) is not str or str(UUID(value)) != value:
                raise ValueError("Managed model dispatch identity is invalid.")
        if (
            type(self.intent_event) is not Event
            or type(self.started_event) is not Event
            or type(self.retained_authority_revision) is not int
            or self.retained_authority_revision < 1
        ):
            raise ValueError("Managed model dispatch evidence is invalid.")


class ManagedOriginCallbacks(Protocol):
    """Bound to one admitted operation and exact node/attempt credential target.

    begin_model returns only after canonical intent/start and independent prior
    attempt authority commit. finish_model uses that retained evidence authority;
    it does not require continuing membership and never reexecutes an effect.
    Implementations own credential custody, transport, admission and idempotency.
    """

    def begin_model(self, request: CapabilityInvocationRequestEnvelope) -> ManagedModelDispatch: ...

    def finish_model(
        self, dispatch: ManagedModelDispatch, result: CapabilityProviderInvocationResult
    ) -> AgentRunBoundModelAttemptResult: ...


@dataclass(frozen=True, slots=True)
class OriginEngineResult:
    provider_result: AgentRunProviderResult | None
    provider_failed: bool
    snapshot: BoundModelControllerSnapshot
