"""Process-local queue promotion handles; these are never durable authority.

The trusted queue coordinator supplies the authenticated Resume receipt's exact
binding. These values do not independently prove current node, enrollment, head
or queue control authority; the coordinator and service acceptance owner do so.
No handle or claim is exposed as a plugin permission or sent to Engine.
"""

from dataclasses import dataclass
from uuid import UUID

from branespace.app.runtime.managed.client import ManagedMetadataClient
from branespace.kernel.domain.governance.managed_identity import LocalManagedContext

MAX_QUEUE_ARMS = 32


@dataclass(frozen=True, slots=True)
class ManagedQueueBinding:
    conversation_id: str
    origin_binding_id: str
    origin_binding_revision: int
    node_id: str
    node_revision: int
    enrollment_event_id: str
    control_revision: int

    def __post_init__(self):
        try:
            for value in (
                self.conversation_id,
                self.origin_binding_id,
                self.node_id,
                self.enrollment_event_id,
            ):
                if str(UUID(value)) != value:
                    raise ValueError
            for value in (
                self.origin_binding_revision,
                self.node_revision,
                self.control_revision,
            ):
                if type(value) is not int or value < 1:
                    raise ValueError
        except ValueError, TypeError, AttributeError:
            raise ValueError("Managed queue binding is invalid.") from None


@dataclass(frozen=True, eq=False, slots=True, repr=False)
class ManagedQueueArm:
    """Only the creating owner's object-identity registry makes this handle live."""

    binding: ManagedQueueBinding


@dataclass(frozen=True, slots=True, repr=False)
class ManagedQueueClaim:
    context: LocalManagedContext
    client: ManagedMetadataClient
    binding: ManagedQueueBinding
