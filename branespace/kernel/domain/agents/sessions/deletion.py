"""Content-free private deletion provenance retained after graph removal."""

from dataclasses import asdict, dataclass

from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    validate_uuid,
)
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.storage import storage_payload_digest


class ConversationDeletionError(RuntimeError):
    """Deletion projections or canonical provenance are unavailable."""


class ConversationDeletionNotFound(ConversationDeletionError):
    pass


RESTORED_DELETION_EVENT = "kernel.conversation.deletion_excluded_after_restore.v1"
RESTORED_DELETION_BRANE = "kernel.conversation.restored_deletion_exclusion.v1"
RESTORED_DELETION_RELATION = "kernel.storage.history_has_deletion_exclusion.v1"


@dataclass(frozen=True, slots=True)
class PermanentDeletionExclusion:
    """Cross-history deletion evidence; this never grants content or cleanup access."""

    source_history_id: str
    deletion: ConversationDeletion
    deletion_event_sequence: int
    provenance_digest: str

    def __post_init__(self):
        validate_uuid("source_history_id", self.source_history_id)
        if type(self.deletion) is not ConversationDeletion:
            raise ConversationDeletionError("Permanent exclusion provenance is invalid.")
        if type(self.deletion_event_sequence) is not int or self.deletion_event_sequence < 1:
            raise ConversationDeletionError("Permanent exclusion event sequence is invalid.")
        if (
            type(self.provenance_digest) is not str
            or len(self.provenance_digest) != 64
            or any(char not in "0123456789abcdef" for char in self.provenance_digest)
        ):
            raise ConversationDeletionError("Permanent exclusion digest is invalid.")

    def payload(self):
        return asdict(self)

    @classmethod
    def from_payload(cls, value):
        try:
            if set(value) != {
                "source_history_id",
                "deletion",
                "deletion_event_sequence",
                "provenance_digest",
            }:
                raise ValueError
            return cls(**{**value, "deletion": ConversationDeletion(**value["deletion"])})
        except KeyError, TypeError, ValueError:
            raise ConversationDeletionError("Permanent exclusion fields are invalid.") from None


def permanent_exclusions_digest(values):
    ordered = sorted(values, key=lambda value: value.deletion.conversation_id)
    if len({value.deletion.conversation_id for value in ordered}) != len(ordered):
        raise ConversationDeletionError("Permanent exclusion identities are duplicated.")
    return storage_payload_digest([value.payload() for value in ordered])


@dataclass(frozen=True, slots=True)
class ConversationDeletion:
    conversation_id: str
    principal_id: str
    private_space_id: str
    conversation_event_id: str
    ownership_relation_id: str
    ownership_event_id: str
    deletion_event_id: str
    previous_revision: int
    command_origin: str

    def __post_init__(self):
        for name in (
            "conversation_id",
            "principal_id",
            "private_space_id",
            "conversation_event_id",
            "ownership_relation_id",
            "ownership_event_id",
            "deletion_event_id",
        ):
            validate_uuid(name, getattr(self, name))
        PrincipalScope(self.principal_id, self.private_space_id)
        if type(self.previous_revision) is not int or self.previous_revision < 1:
            raise ConversationDeletionError("Deletion revision is invalid.")
        if self.command_origin not in {"local.cli", "local.http", "managed.http"}:
            raise ConversationDeletionError("Deletion origin is invalid.")

    def payload(self):
        return {
            "schema_version": 1,
            "session_id": self.conversation_id,
            "previous_revision": self.previous_revision,
            "command_origin": self.command_origin,
            "principal_id": self.principal_id,
            "private_space_id": self.private_space_id,
            "conversation_event_id": self.conversation_event_id,
            "ownership_relation_id": self.ownership_relation_id,
            "ownership_event_id": self.ownership_event_id,
        }


def require_deletion_provenance(
    record: ConversationDeletion,
    *,
    creation: Event | None,
    ownership: Event | None,
    deletion: Event | None,
) -> None:
    participants = tuple(
        {"role": role, "target_type": "brane", "target_id": target, "position": position}
        for position, (role, target) in enumerate(
            (
                ("resource", record.conversation_id),
                ("owner", record.principal_id),
                ("space", record.private_space_id),
            ),
            1,
        )
    )
    if (
        creation is None
        or ownership is None
        or deletion is None
        or creation.id != record.conversation_event_id
        or creation.source != BRANE_EVENT_SOURCE
        or creation.event_type != BRANE_CREATED_EVENT_TYPE
        or creation.payload
        != {"brane_id": record.conversation_id, "brane_type": "core.conversation"}
        or ownership.id != record.ownership_event_id
        or ownership.source != RELATION_EVENT_SOURCE
        or ownership.event_type != RELATION_CREATED_EVENT_TYPE
        or ownership.payload
        != freeze_json_like(
            {
                "relation_id": record.ownership_relation_id,
                "relation_type": RESOURCE_OWNERSHIP_RELATION_TYPE,
                "weight": 1.0,
                "schema_version": 1,
                "participants": participants,
            }
        )
        or deletion.id != record.deletion_event_id
        or deletion.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or deletion.event_type != AGENT_SESSION_DELETED_EVENT_TYPE
        or deletion.payload != freeze_json_like(record.payload())
        or not creation.sequence < ownership.sequence < deletion.sequence
    ):
        raise ResourceAuthorityError("Private deletion provenance is unavailable.")


@dataclass(frozen=True, slots=True)
class AgentSessionDeletionProjection:
    session_id: str
    turn_count: int
    message_count: int
    content_object_count: int


@dataclass(frozen=True, slots=True)
class PendingAgentSessionContentDeletion:
    session_id: str
    content_object_id: str


TURN_DELETION_EVENT_TYPES = tuple(
    "kernel.conversation.turn." + state
    for state in (
        "accepted",
        "dispatch_started",
        "cancellation_requested",
        "cancelled",
        "completed",
        "failed",
        "outcome_unknown",
    )
)


def require_terminal_turn_facts(conversation_id, rows, events):
    """Projection loss or an active canonical turn cannot be hidden by mutable rows."""
    latest, accepted = {}, {}
    for event in events:
        identity = event.payload.get("turn_id")
        if (
            event.source != AGENT_SESSION_TURN_EVENT_SOURCE
            or event.payload.get("conversation_id") != conversation_id
            or type(identity) is not str
        ):
            raise ConversationDeletionError("Conversation turn provenance is unavailable.")
        if event.event_type == TURN_DELETION_EVENT_TYPES[0]:
            if identity in accepted:
                raise ConversationDeletionError("Conversation acceptance is ambiguous.")
            accepted[identity] = event
        latest[identity] = event
    if set(latest) != {row["turn_id"] for row in rows} or set(accepted) != set(latest):
        raise ConversationDeletionError("Conversation turn projections need repair.")
    for row in rows:
        first, last = accepted[row["turn_id"]], latest[row["turn_id"]]
        if row["state"] not in {"completed", "failed", "cancelled", "outcome_unknown"}:
            raise ConversationDeletionError("Conversation has active work.")
        if (
            last.event_type != "kernel.conversation.turn." + row["state"]
            or last.id != row["latest_event_id"]
            or last.sequence != row["latest_event_sequence"]
            or last.payload.get("previous_revision") != row["revision"] - 1
            or first.id != row["accepted_event_id"]
            or first.sequence != row["accepted_event_sequence"]
            or any(
                first.payload.get(key) != row[key]
                for key in (
                    "submitted_message_id",
                    "submitted_content_object_id",
                )
            )
            or (
                row["state"] == "completed"
                and any(
                    last.payload.get(key) != row[key]
                    for key in ("output_message_id", "output_content_object_id")
                )
            )
        ):
            raise ConversationDeletionError("Conversation turn contradicts canonical history.")
    return tuple(accepted.values())


def require_deletion_intake_facts(
    conversation_id, *, pending_rows, routing_rows, events, pending_actor_ids=None
):
    """Deleting queued inputs must not trust mutable ownership coordinates."""
    from branespace.kernel.domain.agents.routing.attempts import (
        ROUTING_ATTEMPT_EVENT,
        ROUTING_ATTEMPT_SOURCE,
        routing_attempt_from_payload,
    )
    from branespace.kernel.domain.agents.sessions.pending_inputs import (
        INPUT_EVENT,
        INPUT_SOURCE,
        PendingInput,
    )
    from branespace.kernel.domain.substrate.json_values import to_json_compatible

    for event_type, source, key, parse, rows, active in (
        (
            INPUT_EVENT,
            INPUT_SOURCE,
            "input_id",
            lambda value: PendingInput(**value),
            pending_rows,
            {"dispatching", "running"},
        ),
        (
            ROUTING_ATTEMPT_EVENT,
            ROUTING_ATTEMPT_SOURCE,
            "attempt_id",
            routing_attempt_from_payload,
            routing_rows,
            {"reserved", "classifying", "selected", "dispatching"},
        ),
    ):
        current = {}
        for event in events:
            if event.event_type != event_type:
                continue
            expected_actor = (
                (pending_actor_ids or {}).get(event.payload.get("input_id"), "local.node.operator")
                if key == "input_id"
                else "local.node.operator"
            )
            if event.source != source or event.actor_id != expected_actor:
                raise ConversationDeletionError("Deletion intake authority is unavailable.")
            try:
                record = parse(to_json_compatible(event.payload))
            except TypeError, ValueError:
                raise ConversationDeletionError("Deletion intake facts are invalid.") from None
            if record.session_id != conversation_id or record.state in active:
                raise ConversationDeletionError("Conversation has active or inconsistent intake.")
            payload = record.payload()
            expected = (
                dict(
                    attempt_id=record.attempt_id,
                    conversation_id=record.session_id,
                    request_key_digest=record.request_key_digest,
                    state=record.state,
                    revision=record.revision,
                    turn_id=record.turn_id,
                    payload_json=payload,
                )
                if key == "attempt_id"
                else payload
            )
            current[getattr(record, key)] = {**expected, "latest_event_id": event.id}
        projected = {row[key]: dict(row) for row in rows}
        if current != projected:
            raise ConversationDeletionError("Deletion intake projection needs repair.")


def pending_input_content_inventory(conversation_id, *, rows, events, actor_ids):
    """Inventory retained content from canonical revisions, never relation projections."""
    from branespace.kernel.domain.agents.sessions.pending_inputs import (
        INPUT_EVENT,
        INPUT_SOURCE,
        TRANSITIONS,
        PendingInput,
    )

    projected = {row["input_id"]: dict(row) for row in rows}
    latest, objects = {}, {}
    for event in events:
        try:
            record = PendingInput(**dict(event.payload))
        except TypeError, ValueError:
            raise ConversationDeletionError("Pending content history is invalid.") from None
        if (
            event.event_type != INPUT_EVENT
            or event.source != INPUT_SOURCE
            or event.actor_id != actor_ids.get(record.input_id, "local.node.operator")
            or record.session_id != conversation_id
            or record.input_id not in projected
        ):
            raise ConversationDeletionError("Pending content canonical ownership differs.")
        previous = latest.get(record.input_id)
        if previous is None:
            if record.revision != 1 or record.state != "pending" or record.turn_id is not None:
                raise ConversationDeletionError("Pending content creation history is incomplete.")
        else:
            old = previous[0]
            if (
                record.revision != old.revision + 1
                or record.state not in TRANSITIONS[old.state]
                or any(
                    getattr(record, field) != getattr(old, field)
                    for field in (
                        "input_id",
                        "session_id",
                        "mode",
                        "request_digest",
                        "target_turn_id",
                    )
                )
            ):
                raise ConversationDeletionError("Pending content revision history differs.")
        latest[record.input_id] = (record, event.id)
        objects[record.command_object_id] = None
    expected = {
        key: {**record.payload(), "latest_event_id": event_id}
        for key, (record, event_id) in latest.items()
    }
    if expected != projected:
        raise ConversationDeletionError("Pending content projection history is incomplete.")
    return tuple(objects)
