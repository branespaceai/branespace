from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from threading import RLock, get_ident
from typing import Protocol
from uuid import UUID

from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_observation_claim_payload,
    validate_agent_run_sequential_observation_terminal_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import freeze_json_like

SEQUENTIAL_AGENT_EXECUTION_PROFILE = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
SEQUENTIAL_AGENT_EVENT_SOURCE = "kernel.agent.runtime"
SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE = "kernel.agent.run.sequential.observation_claimed"
SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE = (
    "kernel.agent.run.sequential.observation_terminal_recorded"
)
SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID = "agent.run.sequential.observation_claim.v1"
SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID = "agent.run.sequential.observation_terminal.v1"

_KNOWN_AGENT_TERMINALS = frozenset({"completed", "failed", "cancelled"})
_OBSERVATION_LANE_TERMINALS = frozenset({"succeeded", "failed", "outcome_unknown"})
_WRITE_STATES = frozenset({"confirmed", "unavailable", "outcome_unknown"})
_OBSERVATION_UNAVAILABLE_REASON = "sequential Memory observation unavailable."


class SequentialMemoryObservationUnavailable(RuntimeError):
    """Raised when the process-local Observe lane is no longer usable."""


@dataclass(frozen=True, slots=True)
class SequentialMemoryObservationIdentity:
    """Content-free identity copied from one exact sequential Run binding."""

    invocation_id: str
    job_id: str
    run_id: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    binding_digest: str
    authority_scope_digest: str
    memory_observe_provider_id: str
    memory_plugin_id: str
    memory_observe_manifest_digest: str
    memory_observe_runtime_artifact_revision: str
    memory_observe_binding_digest: str
    memory_observe_authority_scope_digest: str
    memory_scope_digest: str
    execution_profile: str = SEQUENTIAL_AGENT_EXECUTION_PROFILE

    def __post_init__(self) -> None:
        for field_name in ("invocation_id", "job_id", "run_id"):
            _require_uuid(field_name, getattr(self, field_name))
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "memory_observe_provider_id",
            "memory_plugin_id",
        ):
            _require_identity(field_name, getattr(self, field_name))
        for field_name in (
            "binding_digest",
            "authority_scope_digest",
            "memory_observe_binding_digest",
            "memory_observe_manifest_digest",
            "memory_observe_runtime_artifact_revision",
            "memory_observe_authority_scope_digest",
            "memory_scope_digest",
        ):
            _require_digest(field_name, getattr(self, field_name))
        if self.execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
            raise ValueError("execution_profile is not a supported sequential profile.")


@dataclass(frozen=True, slots=True)
class SequentialMemoryObserveEffectResult:
    """Content-free ADR-121 terminal evidence returned by the transferred owner."""

    lane_state: str
    memory_intent_event_id: str | None
    memory_outcome_event_id: str | None

    def __post_init__(self) -> None:
        if self.lane_state not in _OBSERVATION_LANE_TERMINALS:
            raise ValueError("lane_state is invalid.")
        _require_optional_uuid("memory_intent_event_id", self.memory_intent_event_id)
        _require_optional_uuid("memory_outcome_event_id", self.memory_outcome_event_id)
        intent_present = self.memory_intent_event_id is not None
        outcome_present = self.memory_outcome_event_id is not None
        if outcome_present and not intent_present:
            raise ValueError("a Memory outcome cannot exist without its intent.")
        if self.lane_state == "succeeded" and not (intent_present and outcome_present):
            raise ValueError("successful observation requires its exact Memory fact pair.")
        if self.lane_state == "failed" and intent_present != outcome_present:
            raise ValueError("failed observation requires both Memory facts or neither.")


@dataclass(frozen=True, slots=True)
class SequentialMemoryObserveEffectDraft:
    """Content-free result awaiting the caller's atomic Memory/Observe settlement."""

    invocation_state: str
    memory_intent: Event
    memory_outcome_payload: Mapping | None

    def __post_init__(self):
        if (
            type(self.memory_intent) is not Event
            or self.memory_intent.event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
            or self.invocation_state
            not in {
                "succeeded",
                "outcome_unknown",
                "authority_denied",
                "unavailable",
                "provider_failed",
                "response_invalid",
                "request_invalid",
            }
        ):
            raise ValueError("Invalid observation outcome draft.")
        if self.memory_outcome_payload is not None:
            object.__setattr__(
                self,
                "memory_outcome_payload",
                freeze_json_like(
                    parse_memory_operation_outcome_payload(self.memory_outcome_payload),
                ),
            )

    def resolve(self, outcome_event_id: str | None) -> SequentialMemoryObserveEffectResult:
        if (outcome_event_id is None) != (self.memory_outcome_payload is None):
            raise ValueError("Observation outcome receipt differs from its draft.")
        return SequentialMemoryObserveEffectResult(
            lane_state=_observe_lane_state(
                invocation_state=self.invocation_state,
                intent=self.memory_intent,
                outcome=outcome_event_id,
            ),
            memory_intent_event_id=self.memory_intent.id,
            memory_outcome_event_id=outcome_event_id,
        )


@dataclass(frozen=True, slots=True)
class SequentialMemoryObservationWrite:
    """Exact acknowledged write result from the lifecycle-owned ledger seam."""

    state: str
    event: Event | None = None

    def __post_init__(self) -> None:
        if self.state not in _WRITE_STATES:
            raise ValueError("observation write state is invalid.")
        if (self.state == "confirmed") != (type(self.event) is Event):
            raise ValueError("only a confirmed observation write has an event.")


@dataclass(frozen=True, slots=True)
class SequentialMemoryObservationResult:
    """One terminal Observe-lane result that never replaces the agent outcome."""

    agent_terminal_state: str
    observation_lane_state: str | None
    coordination_state: str
    claim_event_id: str | None = None
    terminal_event_id: str | None = None

    def __post_init__(self) -> None:
        if self.agent_terminal_state not in _KNOWN_AGENT_TERMINALS | {"outcome_unknown"}:
            raise ValueError("agent_terminal_state is invalid.")
        if self.observation_lane_state not in (
            None,
            "disabled",
            "not_recorded",
            "succeeded",
            "failed",
            "outcome_unknown",
        ):
            raise ValueError("observation_lane_state is invalid.")
        if self.coordination_state not in {
            "disabled",
            "recorded",
            "unavailable",
            "outcome_unknown",
            "skipped_unknown_agent_outcome",
        }:
            raise ValueError("coordination_state is invalid.")
        _require_optional_uuid("claim_event_id", self.claim_event_id)
        _require_optional_uuid("terminal_event_id", self.terminal_event_id)
        if self.coordination_state == "recorded":
            if (
                self.observation_lane_state not in _OBSERVATION_LANE_TERMINALS
                or self.claim_event_id is None
                or self.terminal_event_id is None
            ):
                raise ValueError("recorded observation result is incomplete.")
        elif self.terminal_event_id is not None:
            raise ValueError("an unrecorded result cannot expose a terminal event.")


class _SequentialMemoryObservationClaimRevalidator:
    """Local claim-affinity custody; actual Memory use owns current authorization."""

    __slots__ = (
        "_agent_terminal_state",
        "_claim_event",
        "_identity",
        "_ledger",
        "_lock",
        "_owner_thread_id",
        "_state",
    )

    def __init__(
        self,
        *,
        ledger: SequentialMemoryObservationLedger,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
    ) -> None:
        self._ledger = ledger
        self._identity = identity
        self._agent_terminal_state = agent_terminal_state
        self._claim_event = claim_event
        self._owner_thread_id = get_ident()
        self._state = "ready"
        self._lock = RLock()

    def _claim_for_exact_effect(
        self,
        *,
        claim_event: Event,
        invocation_id: str,
        actor_id: str,
        memory_observe_provider_id: str,
        memory_observe_binding_digest: str,
    ) -> _SequentialMemoryObservationClaimRevalidator:
        return self._require_exact_claim(
            expected_state="ready",
            claim=True,
            claim_event=claim_event,
            invocation_id=invocation_id,
            actor_id=actor_id,
            memory_observe_provider_id=memory_observe_provider_id,
            memory_observe_binding_digest=memory_observe_binding_digest,
        )

    def _require_exact_effect(
        self,
        *,
        claim_event: Event,
        invocation_id: str,
        actor_id: str,
        memory_observe_provider_id: str,
        memory_observe_binding_digest: str,
    ) -> _SequentialMemoryObservationClaimRevalidator:
        return self._require_exact_claim(
            expected_state="claimed",
            claim=False,
            claim_event=claim_event,
            invocation_id=invocation_id,
            actor_id=actor_id,
            memory_observe_provider_id=memory_observe_provider_id,
            memory_observe_binding_digest=memory_observe_binding_digest,
        )

    def _require_exact_claim(
        self,
        *,
        expected_state: str,
        claim: bool,
        claim_event: Event,
        invocation_id: str,
        actor_id: str,
        memory_observe_provider_id: str,
        memory_observe_binding_digest: str,
    ) -> _SequentialMemoryObservationClaimRevalidator:
        try:
            parsed = validate_agent_run_sequential_observation_claim_payload(claim_event.payload)
            expected_payload = _observation_claim_payload(
                self._identity,
                recorded_at=parsed["recorded_at"],
            )
        except Exception:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON) from None
        with self._lock:
            if (
                self._state != expected_state
                or get_ident() != self._owner_thread_id
                or claim_event is not self._claim_event
                or claim_event.event_type != SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE
                or claim_event.source != SEQUENTIAL_AGENT_EVENT_SOURCE
                or claim_event.actor_id != actor_id
                or claim_event.payload != expected_payload
                or parsed["invocation_id"] != invocation_id
                or parsed["parent_operation_id"] != invocation_id
                or parsed["agent_provider_plugin_id"] != actor_id
                or parsed["memory_observe_provider_id"] != memory_observe_provider_id
                or parsed["memory_observe_binding_digest"] != memory_observe_binding_digest
            ):
                self._state = "revoked"
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
            if claim:
                self._state = "claimed"
        return self

    def __call__(self) -> str | None:
        with self._lock:
            if self._state != "claimed" or get_ident() != self._owner_thread_id:
                return "unavailable"
        try:
            state = self._ledger.revalidate_claim_for_effect(
                identity=self._identity,
                agent_terminal_state=self._agent_terminal_state,
                claim_event=self._claim_event,
            )
        except Exception:
            return "unavailable"
        return state if state in {None, "authority_denied", "unavailable"} else "unavailable"

    def _revoke(self) -> None:
        with self._lock:
            self._state = "revoked"


class SequentialBoundMemoryObserveOwner(Protocol):
    """The exact transferred ADR-121 Observe owner; never reconstructed from ids."""

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        parent_operation_id: str,
        causal_exclusion_id: str,
        claim_event: Event,
        revalidate: _SequentialMemoryObservationClaimRevalidator,
    ) -> SequentialMemoryObserveEffectResult | SequentialMemoryObserveEffectDraft: ...

    def revoke(self) -> None: ...


class SequentialMemoryObservationLedger(Protocol):
    """Narrow durable claim/terminal port implemented by the lifecycle owner."""

    def append_claim_and_readback(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        payload: object,
    ) -> SequentialMemoryObservationWrite: ...

    def revalidate_claim_for_effect(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
    ) -> str | None:
        """Check the issuer's live acknowledged claim without acquiring storage."""
        ...

    def append_terminal_and_readback(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
        effect: SequentialMemoryObserveEffectResult | SequentialMemoryObserveEffectDraft,
        recorded_at: str,
    ) -> SequentialMemoryObservationWrite: ...


class SequentialMemoryObservation:
    """Coordinates one no-retry, post-terminal ADR-121 Observe attempt."""

    __slots__ = (
        "_clock",
        "_consumed",
        "_identity",
        "_ledger",
        "_lock",
        "_memory_mode",
        "_original_input",
        "_owner",
        "_owner_thread_id",
    )

    def __init__(
        self,
        *,
        memory_mode: str,
        identity: SequentialMemoryObservationIdentity | None,
        original_input: tuple[str, ...],
        owner: SequentialBoundMemoryObserveOwner | None,
        ledger: SequentialMemoryObservationLedger | None,
        clock: Callable[[], str],
    ) -> None:
        if memory_mode not in {"disabled", "bound"}:
            raise ValueError("memory_mode must be disabled or bound.")
        _require_original_input(original_input)
        if not callable(clock):
            raise TypeError("clock must be callable.")
        if memory_mode == "disabled":
            if identity is not None or owner is not None or ledger is not None:
                raise ValueError("disabled Memory cannot retain observation coordination.")
        elif (
            type(identity) is not SequentialMemoryObservationIdentity
            or owner is None
            or ledger is None
        ):
            raise ValueError("bound Memory requires exact observation coordination.")
        self._memory_mode = memory_mode
        self._identity = identity
        self._original_input = original_input
        self._owner = owner
        self._ledger = ledger
        self._clock = clock
        self._owner_thread_id = get_ident()
        self._consumed = False
        self._lock = RLock()

    def observe_known_terminal(
        self,
        *,
        agent_terminal_state: str,
    ) -> SequentialMemoryObservationResult:
        """Attempt Observe once after a strictly proven completed/failed/cancelled Run."""

        if agent_terminal_state not in _KNOWN_AGENT_TERMINALS:
            raise ValueError("Observe requires a known terminal agent outcome.")
        self._claim_local_once()
        if self._memory_mode == "disabled":
            return SequentialMemoryObservationResult(
                agent_terminal_state=agent_terminal_state,
                observation_lane_state="disabled",
                coordination_state="disabled",
            )

        identity, owner, ledger = self._bound_parts()
        try:
            claim_payload = _observation_claim_payload(identity, recorded_at=self._now())
        except Exception:
            self._revoke_owner_no_raise()
            return _unrecorded_observation_result(
                agent_terminal_state,
                coordination_state="unavailable",
            )
        try:
            claim_write = ledger.append_claim_and_readback(
                identity=identity,
                agent_terminal_state=agent_terminal_state,
                payload=claim_payload,
            )
        except Exception:
            self._revoke_owner_no_raise()
            return _unrecorded_observation_result(
                agent_terminal_state,
                coordination_state="outcome_unknown",
            )
        claim_event = _confirmed_event(
            claim_write,
            event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
            actor_id=identity.agent_provider_plugin_id,
            payload=claim_payload,
        )
        if claim_event is None:
            self._revoke_owner_no_raise()
            return _unrecorded_observation_result(
                agent_terminal_state,
                coordination_state=(
                    "unavailable" if claim_write.state == "unavailable" else "outcome_unknown"
                ),
            )

        revalidate = _SequentialMemoryObservationClaimRevalidator(
            ledger=ledger,
            identity=identity,
            agent_terminal_state=agent_terminal_state,
            claim_event=claim_event,
        )
        revalidate._claim_for_exact_effect(
            claim_event=claim_event,
            invocation_id=identity.invocation_id,
            actor_id=identity.agent_provider_plugin_id,
            memory_observe_provider_id=identity.memory_observe_provider_id,
            memory_observe_binding_digest=identity.memory_observe_binding_digest,
        )

        try:
            effect = owner.invoke_once(
                original_input=self._original_input,
                parent_operation_id=identity.invocation_id,
                causal_exclusion_id=identity.invocation_id,
                claim_event=claim_event,
                revalidate=revalidate,
            )
            if type(effect) not in (
                SequentialMemoryObserveEffectResult,
                SequentialMemoryObserveEffectDraft,
            ):
                raise ValueError("Observe owner returned an invalid result.")
        except Exception:
            effect = SequentialMemoryObserveEffectResult(
                lane_state="outcome_unknown",
                memory_intent_event_id=None,
                memory_outcome_event_id=None,
            )
        finally:
            revalidate._revoke()

        terminal_payload: object | None = None
        try:
            recorded_at = self._now()
            terminal_write = ledger.append_terminal_and_readback(
                identity=identity,
                agent_terminal_state=agent_terminal_state,
                claim_event=claim_event,
                effect=effect,
                recorded_at=recorded_at,
            )
            if type(effect) is SequentialMemoryObserveEffectDraft:
                if terminal_write.state != "confirmed":
                    raise ValueError("Observation settlement has no acknowledged receipt.")
                effect = effect.resolve(terminal_write.event.payload["memory_outcome_event_id"])
            terminal_payload = _observation_terminal_payload(
                identity,
                claim_event_id=claim_event.id,
                effect=effect,
                recorded_at=recorded_at,
            )
        except Exception:
            terminal_write = SequentialMemoryObservationWrite(state="outcome_unknown")
        finally:
            self._revoke_owner_no_raise()

        if terminal_payload is None:
            return SequentialMemoryObservationResult(
                agent_terminal_state=agent_terminal_state,
                observation_lane_state="outcome_unknown",
                coordination_state="outcome_unknown",
                claim_event_id=claim_event.id,
            )
        terminal_event = _confirmed_event(
            terminal_write,
            event_type=SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
            actor_id=identity.agent_provider_plugin_id,
            payload=terminal_payload,
        )
        if terminal_event is None:
            return SequentialMemoryObservationResult(
                agent_terminal_state=agent_terminal_state,
                observation_lane_state="outcome_unknown",
                coordination_state="outcome_unknown",
                claim_event_id=claim_event.id,
            )
        return SequentialMemoryObservationResult(
            agent_terminal_state=agent_terminal_state,
            observation_lane_state=effect.lane_state,
            coordination_state="recorded",
            claim_event_id=claim_event.id,
            terminal_event_id=terminal_event.id,
        )

    def discard_for_unknown_agent_outcome(self) -> SequentialMemoryObservationResult:
        """Revoke bound Observe custody without a claim when the agent outcome is unknown."""

        self._claim_local_once()
        self._revoke_owner_no_raise()
        return SequentialMemoryObservationResult(
            agent_terminal_state="outcome_unknown",
            observation_lane_state=None,
            coordination_state="skipped_unknown_agent_outcome",
        )

    def _claim_local_once(self) -> None:
        with self._lock:
            if self._consumed or get_ident() != self._owner_thread_id:
                self._consumed = True
                self._revoke_owner_no_raise()
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
            self._consumed = True

    def _bound_parts(
        self,
    ) -> tuple[
        SequentialMemoryObservationIdentity,
        SequentialBoundMemoryObserveOwner,
        SequentialMemoryObservationLedger,
    ]:
        if (
            type(self._identity) is not SequentialMemoryObservationIdentity
            or self._owner is None
            or self._ledger is None
        ):
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        return self._identity, self._owner, self._ledger

    def _now(self) -> str:
        try:
            value = self._clock()
            _require_timestamp(value)
            return value
        except Exception:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON) from None

    def _revoke_owner_no_raise(self) -> None:
        owner = self._owner
        self._owner = None
        if owner is not None:
            with suppress(BaseException):
                owner.revoke()


def _observation_claim_payload(
    identity: SequentialMemoryObservationIdentity,
    *,
    recorded_at: str,
) -> object:
    return validate_agent_run_sequential_observation_claim_payload(
        {
            "schema_id": SEQUENTIAL_OBSERVATION_CLAIM_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": identity.invocation_id,
            "job_id": identity.job_id,
            "run_id": identity.run_id,
            "agent_provider_id": identity.agent_provider_id,
            "agent_provider_plugin_id": identity.agent_provider_plugin_id,
            "execution_profile": identity.execution_profile,
            "binding_digest": identity.binding_digest,
            "authority_scope_digest": identity.authority_scope_digest,
            "memory_observe_provider_id": identity.memory_observe_provider_id,
            "memory_observe_binding_digest": identity.memory_observe_binding_digest,
            "memory_scope_digest": identity.memory_scope_digest,
            "parent_operation_id": identity.invocation_id,
            "payload_persisted": False,
            "response_data_persisted": False,
            "recorded_at": recorded_at,
        }
    )


def _observation_terminal_payload(
    identity: SequentialMemoryObservationIdentity,
    *,
    claim_event_id: str,
    effect: SequentialMemoryObserveEffectResult,
    recorded_at: str,
) -> object:
    return validate_agent_run_sequential_observation_terminal_payload(
        {
            "schema_id": SEQUENTIAL_OBSERVATION_TERMINAL_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": identity.invocation_id,
            "job_id": identity.job_id,
            "run_id": identity.run_id,
            "claim_event_id": claim_event_id,
            "agent_provider_id": identity.agent_provider_id,
            "agent_provider_plugin_id": identity.agent_provider_plugin_id,
            "execution_profile": identity.execution_profile,
            "binding_digest": identity.binding_digest,
            "authority_scope_digest": identity.authority_scope_digest,
            "memory_observe_provider_id": identity.memory_observe_provider_id,
            "memory_observe_binding_digest": identity.memory_observe_binding_digest,
            "memory_scope_digest": identity.memory_scope_digest,
            "observation_lane_state": effect.lane_state,
            "memory_intent_event_id": effect.memory_intent_event_id,
            "memory_outcome_event_id": effect.memory_outcome_event_id,
            "payload_persisted": False,
            "response_data_persisted": False,
            "recorded_at": recorded_at,
        }
    )


def _confirmed_event(
    write: SequentialMemoryObservationWrite,
    *,
    event_type: str,
    actor_id: str,
    payload: object,
) -> Event | None:
    if type(write) is not SequentialMemoryObservationWrite or write.state != "confirmed":
        return None
    event = write.event
    if (
        type(event) is not Event
        or event.event_type != event_type
        or event.source != SEQUENTIAL_AGENT_EVENT_SOURCE
        or event.actor_id != actor_id
        or event.payload != payload
    ):
        return None
    return event


def _unrecorded_observation_result(
    agent_terminal_state: str,
    *,
    coordination_state: str,
) -> SequentialMemoryObservationResult:
    return SequentialMemoryObservationResult(
        agent_terminal_state=agent_terminal_state,
        observation_lane_state=(
            "not_recorded" if coordination_state == "unavailable" else "outcome_unknown"
        ),
        coordination_state=coordination_state,
    )


def _require_original_input(value: tuple[str, ...]) -> None:
    if type(value) is not tuple or not value:
        raise ValueError("original_input must be a non-empty tuple.")
    for item in value:
        if type(item) is not str or not item:
            raise ValueError("original_input entries must be non-empty strings.")


def _require_identity(field_name: str, value: str) -> None:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be a non-empty unpadded string.")


def _require_digest(field_name: str, value: str) -> None:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError(f"{field_name} must be a canonical sha256 digest.")


def _require_uuid(field_name: str, value: str) -> None:
    try:
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    except TypeError, ValueError, AttributeError:
        raise ValueError(f"{field_name} must be a canonical UUID.") from None


def _require_optional_uuid(field_name: str, value: str | None) -> None:
    if value is not None:
        _require_uuid(field_name, value)


def _require_timestamp(value: str) -> None:
    if (
        type(value) is not str
        or len(value) != 20
        or value[4] != "-"
        or value[7] != "-"
        or value[10] != "T"
        or value[13] != ":"
        or value[16] != ":"
        or not value.endswith("Z")
    ):
        raise ValueError("timestamp must be an RFC-3339 UTC second value.")


def _observe_lane_state(
    *,
    invocation_state: str,
    intent: Event | None,
    outcome: Event | str | None,
) -> str:
    if invocation_state == "succeeded":
        return "succeeded" if intent is not None and outcome is not None else "outcome_unknown"
    if invocation_state == "outcome_unknown":
        return "outcome_unknown"
    if invocation_state in {"authority_denied", "unavailable"}:
        return "failed" if (intent is None) == (outcome is None) else "outcome_unknown"
    if invocation_state in {"provider_failed", "response_invalid", "request_invalid"}:
        return "failed" if intent is not None and outcome is not None else "outcome_unknown"
    return "outcome_unknown"
