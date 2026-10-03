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
from branespace.kernel.ports.agents.routing_presets import RoutingProfileStore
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
