"""The bounded conversation input ledger; intent is separate from accepted work."""

from dataclasses import asdict, dataclass, replace
from uuid import UUID

from branespace.kernel.domain.substrate.objects import ObjectId

MAX_PENDING_INPUTS = 16
MAX_STEERING_BYTES = 16_384
INPUT_SOURCE = "kernel.conversation_inputs"
INPUT_EVENT = "kernel.conversation_inputs.updated"
INPUT_BRANE = "core.conversation.pending_input.v1"
ACTIVE_INPUT_STATES = frozenset({"pending", "dispatching", "running", "applied", "held"})
TRANSITIONS = {
    "pending": {"pending", "dispatching", "applied", "removed", "held"},
    "dispatching": {"running", "held"},
    "running": {"completed", "held"},
    "applied": {"completed", "held"},
    "held": {"removed"},
    "completed": set(),
    "removed": set(),
}


class PendingInputConflict(ValueError):
    pass


@dataclass(frozen=True)
class PendingInput:
    input_id: str
    session_id: str
    mode: str
    revision: int
    state: str
    position: int
    command_object_id: str
    request_digest: str
    target_turn_id: str | None = None
    turn_id: str | None = None
    reason: str | None = None

    def __post_init__(self):
        for value in (self.input_id, self.session_id, self.target_turn_id, self.turn_id):
            if value is not None and (not isinstance(value, str) or str(UUID(value)) != value):
                raise PendingInputConflict("Invalid pending-input identity.")
        if self.mode not in {"queue", "steer"} or self.state not in TRANSITIONS:
            raise PendingInputConflict("Invalid pending-input state.")
        if (
            type(self.revision) is not int
            or self.revision < 1
            or type(self.position) is not int
            or self.position < 1
        ):
            raise PendingInputConflict("Invalid pending-input revision or position.")
        ObjectId(self.command_object_id)
        ObjectId(self.request_digest)
        if (self.mode == "steer") != (self.target_turn_id is not None):
            raise PendingInputConflict("Invalid steering target.")
        if self.state in {"running", "applied"} and self.turn_id is None:
            raise PendingInputConflict("An admitted input must identify its turn.")
        if self.state == "applied" and self.mode != "steer":
            raise PendingInputConflict("Only steering inputs can enter model context.")

    def payload(self):
        return asdict(self)

    def advance(self, **changes):
        if changes.get("state", self.state) not in TRANSITIONS[self.state]:
            raise PendingInputConflict("This input is no longer editable or dispatchable.")
        return replace(self, revision=self.revision + 1, **changes)
