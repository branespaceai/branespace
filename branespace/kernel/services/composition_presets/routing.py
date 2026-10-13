"""Event-first, compare-and-set commands for routing configuration."""

from dataclasses import dataclass, replace

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    new_preset_revision,
    validate_command_origin,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_PREFIX,
    ROUTING_PROFILE_EVENT_SOURCE,
    ROUTING_PROFILE_FAMILY,
    RoutingProfileDocument,
    RoutingProfileRecord,
)
from branespace.kernel.ports.agents.routing import RoutingProfileStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import ScopedTransactionManager


class RoutingProfileConflict(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class RoutingProfileMutation:
    record: RoutingProfileRecord
    changed: bool
    event_id: str | None = None
    event_sequence: int | None = None


class RoutingProfileCommands:
    def __init__(
        self,
        *,
        profiles: RoutingProfileStore,
        events: EventAppender,
        transactions: ScopedTransactionManager,
        revision_factory=new_preset_revision,
    ):
        self._profiles, self._events, self._transactions = profiles, events, transactions
        self._revision = revision_factory

    def mutate(self, **values):
        with self._transactions.transaction() as scope:
            return self.mutate_in_current_transaction(scope=scope, **values)

    def mutate_in_current_transaction(
        self,
        *,
        scope,
        operation: str,
        profile_id: str,
        document: RoutingProfileDocument | None,
        expected_revision: str | None,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> RoutingProfileMutation:
        self._transactions.require_active(scope)
        validate_command_origin(command_origin)
        if operation not in {"create", "replace", "delete"}:
            raise ValueError("Unknown routing Profile command.")
        current = self._profiles.get(profile_id)
        if operation == "create":
            if current is not None or expected_revision is not None or document is None:
                raise RoutingProfileConflict("Routing Profile already exists.")
            prospective = RoutingProfileRecord(
                profile_id,
                document,
                self._revision(),
                AgentRunCompositionPresetStatus.ACTIVE,
                timestamp,
                timestamp,
            )
        else:
            if (
                current is None
                or current.status is not AgentRunCompositionPresetStatus.ACTIVE
                or current.revision != expected_revision
            ):
                raise RoutingProfileConflict("Routing Profile revision is not current.")
            if operation == "replace" and document == current.document:
                return RoutingProfileMutation(current, False)
            if operation == "replace" and document is None:
                raise ValueError("Replacement requires a complete document.")
            prospective = replace(
                current,
                document=current.document if operation == "delete" else document,
                revision=self._revision(),
                updated_at=timestamp,
                status=AgentRunCompositionPresetStatus.DELETED
                if operation == "delete"
                else AgentRunCompositionPresetStatus.ACTIVE,
                deleted_at=timestamp if operation == "delete" else None,
            )
        event = self._events.append(
            event_type=ROUTING_PROFILE_EVENT_PREFIX
            + {"create": "created", "replace": "replaced", "delete": "deleted"}[operation],
            actor_id=actor_id,
            source=ROUTING_PROFILE_EVENT_SOURCE,
            payload={
                "family": ROUTING_PROFILE_FAMILY,
                "profile_id": profile_id,
                "previous_revision": None if current is None else current.revision,
                "command_origin": command_origin,
                "record": prospective.payload,
            },
        )
        self._profiles.save(prospective)
        if self._profiles.get(profile_id) != prospective:
            raise RuntimeError("Routing Profile projection diverged from its event.")
        return RoutingProfileMutation(prospective, True, event.id, event.sequence)


def validate_routing_profile_transition(profile_id, canonical, *, event_type, payload):
    """Validate one canonical configuration transition for native storage readers."""
    if (
        set(payload) != {"family", "profile_id", "previous_revision", "command_origin", "record"}
        or payload["family"] != ROUTING_PROFILE_FAMILY
        or payload["profile_id"] != profile_id
    ):
        raise ValueError("Routing Profile canonical event is invalid.")
    validate_command_origin(payload["command_origin"])
    record = RoutingProfileRecord.from_payload(payload["record"])
    kind = event_type
    if record.profile_id != profile_id or kind not in {
        ROUTING_PROFILE_EVENT_PREFIX + value for value in ("created", "replaced", "deleted")
    }:
        raise ValueError("Routing Profile canonical identity is invalid.")
    if canonical is None:
        if (
            kind != ROUTING_PROFILE_EVENT_PREFIX + "created"
            or payload["previous_revision"] is not None
            or record.status is not AgentRunCompositionPresetStatus.ACTIVE
            or record.created_at != record.updated_at
        ):
            raise ValueError("Routing Profile creation lineage is invalid.")
    elif (
        kind == ROUTING_PROFILE_EVENT_PREFIX + "created"
        or canonical.status is not AgentRunCompositionPresetStatus.ACTIVE
        or payload["previous_revision"] != canonical.revision
        or record.revision == canonical.revision
        or record.created_at != canonical.created_at
        or record.updated_at < canonical.updated_at
        or (kind.endswith("deleted") != (record.status is AgentRunCompositionPresetStatus.DELETED))
        or (kind.endswith("deleted") and record.document != canonical.document)
    ):
        raise ValueError("Routing Profile transition lineage is invalid.")
    return record
