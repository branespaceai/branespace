"""Closed, content-free state for one pre-execution routing attempt (ADR-171)."""

from dataclasses import asdict, dataclass, replace
from typing import Any

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)

ROUTING_ATTEMPT_SOURCE = "kernel.profile_routing"
ROUTING_ATTEMPT_EVENT = "kernel.profile_routing.attempt.updated"
ROUTING_ATTEMPT_BRANE = "core.conversation.routing_attempt.v1"
ROUTING_ACTIVE_STATES = frozenset({"reserved", "classifying", "selected", "dispatching"})
ROUTING_TERMINAL_STATES = frozenset({"submitted", "failed", "outcome_unknown", "cancelled"})
_TRANSITIONS = {
    "reserved": {"classifying", "failed", "cancelled"},
    "classifying": {"selected", "failed", "outcome_unknown", "cancelled"},
    "selected": {"dispatching", "failed", "cancelled"},
    "dispatching": {"submitted", "failed", "outcome_unknown", "cancelled"},
}


class RoutingAttemptConflict(RuntimeError):
    """A routing command conflicts with its canonical receipt."""


@dataclass(frozen=True, slots=True)
class RoutingTarget:
    alias: str
    family: str
    preset_id: str
    preset_revision: str

    def __post_init__(self):
        if type(self.alias) is not str or not 1 <= len(self.alias.encode("utf-8")) <= 64:
            raise ValueError("Invalid routing alias.")
        if self.family not in {
            "agent.run.composition_preset.model_only.v1",
            "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
        }:
            raise ValueError("Invalid routing target family.")
        validate_preset_id(self.preset_id)
        validate_preset_revision(self.preset_revision)


@dataclass(frozen=True, slots=True)
class RoutingAttempt:
    attempt_id: str
    session_id: str
    router_profile_id: str
    router_profile_revision: str
    request_key_digest: str
    request_digest: str
    submitted_content_object_id: str
    revision: int = 1
    state: str = "reserved"
    selected_target: RoutingTarget | None = None
    used_fallback: bool = False
    router_invocation_id: str | None = None
    classifier_invocation_id: str | None = None
    turn_id: str | None = None
    cancellation_requested: bool = False
    reason_code: str | None = None

    def __post_init__(self):
        require_correlation_id(self.attempt_id)
        require_correlation_id(self.session_id)
        validate_preset_id(self.router_profile_id)
        validate_preset_revision(self.router_profile_revision)
        for digest in (self.request_key_digest, self.request_digest):
            require_digest(digest)
        ObjectId(self.submitted_content_object_id)
        if type(self.revision) is not int or not 1 <= self.revision <= 12:
            raise ValueError("Invalid routing revision.")
        if self.state not in ROUTING_ACTIVE_STATES | ROUTING_TERMINAL_STATES:
            raise ValueError("Invalid routing state.")
        if self.selected_target is not None and type(self.selected_target) is not RoutingTarget:
            raise ValueError("Invalid routing target.")
        if self.state in {"selected", "dispatching", "submitted"} and self.selected_target is None:
            raise ValueError("Routing target is required.")
        if self.state in {"reserved", "classifying"} and self.selected_target is not None:
            raise ValueError("Routing target is premature.")
        if type(self.used_fallback) is not bool or type(self.cancellation_requested) is not bool:
            raise ValueError("Invalid routing flags.")
        if self.used_fallback and self.selected_target is None:
            raise ValueError("Fallback requires a selected target.")
        for value in (self.router_invocation_id, self.classifier_invocation_id, self.turn_id):
            if value is not None:
                require_correlation_id(value)
        if (self.turn_id is not None) != (self.state == "submitted"):
            raise ValueError("Routing turn identity is inconsistent.")
        if self.reason_code is not None and (
            type(self.reason_code) is not str
            or not 1 <= len(self.reason_code) <= 96
            or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_." for c in self.reason_code)
        ):
            raise ValueError("Invalid routing reason.")

    @property
    def target_idempotency_key(self):
        return "routed-turn-" + self.attempt_id

    def payload(self) -> dict[str, Any]:
        return asdict(self)

    def advance(self, **changes):
        if set(changes) - {
            "state",
            "selected_target",
            "used_fallback",
            "router_invocation_id",
            "classifier_invocation_id",
            "turn_id",
            "cancellation_requested",
            "reason_code",
        }:
            raise RoutingAttemptConflict("routing_attempt_conflict")
        updated = replace(self, revision=self.revision + 1, **changes)
        validate_routing_transition(self, updated)
        return updated


def routing_attempt_from_payload(payload):
    if type(payload) is not dict or set(payload) != set(RoutingAttempt.__dataclass_fields__):
        raise ValueError("Invalid routing receipt.")
    values = dict(payload)
    if values["selected_target"] is not None:
        values["selected_target"] = RoutingTarget(**values["selected_target"])
    return RoutingAttempt(**values)


def validate_routing_transition(previous, current):
    immutable = (
        "attempt_id",
        "session_id",
        "router_profile_id",
        "router_profile_revision",
        "request_key_digest",
        "request_digest",
        "submitted_content_object_id",
    )
    if any(getattr(previous, key) != getattr(current, key) for key in immutable):
        raise RoutingAttemptConflict("routing_attempt_identity_changed")
    cancellation_only = (
        previous.state in ROUTING_ACTIVE_STATES
        and current
        == replace(previous, revision=previous.revision + 1, cancellation_requested=True)
        and not previous.cancellation_requested
    )
    if not cancellation_only and current.state not in _TRANSITIONS.get(previous.state, set()):
        raise RoutingAttemptConflict("routing_attempt_transition_invalid")
    if current.revision != previous.revision + 1 or (
        previous.cancellation_requested and not current.cancellation_requested
    ):
        raise RoutingAttemptConflict("routing_attempt_revision_invalid")
    for key in ("selected_target", "router_invocation_id", "classifier_invocation_id"):
        old = getattr(previous, key)
        if old is not None and getattr(current, key) != old:
            raise RoutingAttemptConflict("routing_attempt_selection_changed")
    if previous.selected_target is not None and current.used_fallback != previous.used_fallback:
        raise RoutingAttemptConflict("routing_attempt_fallback_changed")
    if previous.cancellation_requested and current.state in {
        "classifying",
        "selected",
        "dispatching",
    }:
        raise RoutingAttemptConflict("routing_attempt_cancelled")


def require_routing_attempt_facts(events):
    """Fold one bounded local routing receipt before using its terminal state."""
    if not 1 <= len(events) <= 12:
        raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
    previous = None
    for event in events:
        if (
            event.event_type != ROUTING_ATTEMPT_EVENT
            or event.source != ROUTING_ATTEMPT_SOURCE
            or event.actor_id != "local.node.operator"
        ):
            raise RoutingAttemptConflict("routing_attempt_actor_invalid")
        current = routing_attempt_from_payload(dict(event.payload))
        if previous is None:
            if current.state != "reserved" or current.revision != 1:
                raise RoutingAttemptConflict("routing_attempt_lineage_invalid")
        else:
            validate_routing_transition(previous, current)
        previous = current
    return current
