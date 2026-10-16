"""The bounded conversation input ledger; intent is separate from accepted work."""

from dataclasses import asdict, dataclass, replace
from uuid import UUID

from branespace.kernel.domain.substrate.objects import ObjectId, structured_content_identity

MAX_PENDING_INPUTS = 16
MAX_STEERING_BYTES = 16_384
INPUT_SOURCE = "kernel.conversation_inputs"
INPUT_EVENT = "kernel.conversation_inputs.updated"
INPUT_BRANE = "core.conversation.pending_input.v1"
PERSONAL_INPUT_CONTENT_SCHEMA_ID = "core.conversation.personal_input_content.v1"
MANAGED_INPUT_CONTENT_SCHEMA_ID = "core.conversation.managed_input_content.v1"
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


def require_pending_input_content(record, previous, content):
    """New content must exist in the same writer before projecting its reference."""
    if content is None:
        if previous is None or record.command_object_id != previous.command_object_id:
            raise PendingInputConflict("New pending input content is required.")
        return
    if type(content) is not bytes or not 1 <= len(content) <= 2_000_000:
        raise PendingInputConflict("Pending input content exceeds its bound.")
    stored, _ = structured_content_identity(content)
    if stored.object_id.value != record.command_object_id:
        raise PendingInputConflict("Pending input content differs from its identity.")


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


def require_personal_input_change(record, previous):
    """Validate local intent updates without importing managed origin authority."""
    if type(record) is not PendingInput:
        raise PendingInputConflict("Invalid personal input.")
    if previous is None:
        if record.revision != 1 or record.state != "pending" or record.turn_id is not None:
            raise PendingInputConflict("Invalid initial personal input.")
        return
    if (
        record.revision != previous.revision + 1
        or record.state not in TRANSITIONS[previous.state]
        or any(
            getattr(record, key) != getattr(previous, key)
            for key in ("input_id", "session_id", "mode", "request_digest", "target_turn_id")
        )
        or (
            previous.state != "pending"
            and (
                record.command_object_id != previous.command_object_id
                or record.position != previous.position
            )
        )
        or (previous.turn_id is not None and record.turn_id != previous.turn_id)
        or (record.turn_id != previous.turn_id and record.state not in {"running", "applied"})
    ):
        raise PendingInputConflict("Invalid personal input transition.")


def require_personal_input_facts(record, events):
    """Stream the existing lifecycle before using an input projection.

    Pending edits may be unbounded. Only the previous record and event endpoints
    are retained; a terminal head cannot conceal an invalid intermediate step.
    """
    first = latest = previous = None
    try:
        for event in events:
            current = PendingInput(**dict(event.payload))
            if (
                event.event_type != INPUT_EVENT
                or event.source != INPUT_SOURCE
                or event.actor_id != "local.node.operator"
                or current.payload() != dict(event.payload)
                or (latest is not None and event.sequence <= latest.sequence)
            ):
                raise ValueError
            require_personal_input_change(current, previous)
            if first is None:
                first = event
            latest, previous = event, current
        if latest is None or record != previous or record.payload() != dict(latest.payload):
            raise ValueError
        return first, latest
    except AttributeError, TypeError, ValueError:
        raise PendingInputConflict("Personal input contradicts canonical facts.") from None
