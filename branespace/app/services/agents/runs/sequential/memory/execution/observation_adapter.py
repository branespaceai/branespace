"""ADR-121 post-terminal Observe custody and its selected Core persistence."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import RLock, get_ident
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.memory.operation_authority import invocation_events
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_plan_records,
    _MemoryOperationAuthorityInspectionState,
    _snapshot_expectations,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryObserveProfileCoordination,
)
from branespace.app.services.memory.operation_invocations.fanout_validation import (
    _validate_profile_structural_inputs,
    _validated_observe_invocation_result,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _invoke_memory_observe_profile_participant,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    validate_agent_run_sequential_observation_claim_payload,
    validate_agent_run_sequential_observation_terminal_payload,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.domain.memory.memory_operations import MEMORY_OBSERVE_CAPABILITY_NAME
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationEventStore
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .observation import (
    SEQUENTIAL_AGENT_EVENT_SOURCE,
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
    SequentialMemoryObservationIdentity,
    SequentialMemoryObservationUnavailable,
    SequentialMemoryObservationWrite,
    SequentialMemoryObserveEffectDraft,
    SequentialMemoryObserveEffectResult,
    _observation_claim_payload,
    _observation_terminal_payload,
    _SequentialMemoryObservationClaimRevalidator,
)

__all__ = (
    "SequentialADR121MemoryObserveOwner",
    "SequentialMemoryObservationLedger",
)

_OBSERVATION_UNAVAILABLE_REASON = "sequential Memory observation unavailable."
_MEMORY_FACT_TYPES = (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)


class SequentialADR121MemoryObserveOwner:
    """Consume one exact prepared ADR-121 Observe lane after the durable claim."""

    __slots__ = (
        "_app_home",
        "_command_origin",
        "_envelope",
        "_identity",
        "_intent_draft",
        "_intent",
        "_intent_event",
        "_lock",
        "_mounted_runtime",
        "_original_input",
        "_owner_thread_id",
        "_pair_currentness",
        "_plugin_source_roots",
        "_prepared_owner",
        "_state",
        "_vault",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        prepared_owner: object,
        command_origin: str,
        vault: object | None,
        original_input: tuple[str, ...],
        identity: SequentialMemoryObservationIdentity,
        pair_currentness: SequentialADR121MemoryPairCurrentness | None = None,
        presealed_envelope: _SealedMemoryObserveEnvelope | None = None,
    ) -> None:
        if (
            not isinstance(app_home, Path)
            or type(plugin_source_roots) is not tuple
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(identity) is not SequentialMemoryObservationIdentity
            or (
                presealed_envelope is not None
                and type(presealed_envelope) is not _SealedMemoryObserveEnvelope
            )
            or (
                pair_currentness is not None
                and type(pair_currentness) is not SequentialADR121MemoryPairCurrentness
            )
        ):
            raise TypeError(_OBSERVATION_UNAVAILABLE_REASON)
        if presealed_envelope is None:
            envelope = _seal_memory_observe_envelope(
                text_inputs=original_input,
                causal_exclusion_id=identity.invocation_id,
            )
        else:
            envelope = presealed_envelope
            if (
                envelope.request.text_inputs != original_input
                or envelope.causal_exclusion_id != identity.invocation_id
            ):
                raise TypeError(_OBSERVATION_UNAVAILABLE_REASON)
        self._app_home = app_home
        self._plugin_source_roots = plugin_source_roots
        self._mounted_runtime = mounted_runtime
        self._prepared_owner = prepared_owner
        self._command_origin = command_origin
        self._vault = vault
        self._identity = identity
        self._intent_draft = self._intent = self._intent_event = None
        self._pair_currentness = pair_currentness
        self._original_input = original_input
        self._envelope = envelope
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "ready"
        if pair_currentness is not None:
            pair_currentness._bind_observe_owner(
                wrapper=self,
                prepared_owner=prepared_owner,
            )

    @property
    def identity(self) -> SequentialMemoryObservationIdentity:
        if get_ident() != self._owner_thread_id:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        return self._identity

    def prepare_intent(self, session, scope):
        """Inspect content-free inputs and current authority inside the claim writer."""
        self._require_ready()
        if self._intent_draft is not None:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        with observe_runtime_publications(
            self._prepared_owner._runtime_publications(),
            storage_session=session, transaction_scope=scope,
        ) as observed:
            _, _, plan, lanes, identities = _validate_profile_structural_inputs(
                app_home=self._app_home, plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime, prepared_owner=self._prepared_owner,
                command_origin=self._command_origin, revalidate_outer_flow=lambda: None,
                runtime_observation=observed, preparing_intent=True,
            )
            if len(plan.participants) != 1 or len(lanes) != 1 or len(identities) != 1:
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
            participant, operation_id = identities[0]
            snapshot = self._prepared_owner._participant_snapshot(participant)
            metadata = participant if snapshot is None else snapshot._materialize()
            self._require_participant_identity(metadata)
            raw_plan, _ = self._prepared_owner._metadata_snapshot()
            expectations = _snapshot_expectations(self._prepared_owner._plan_snapshot(), raw_plan)
            records = session.scoped_permissions.get_current_set_with_event_revisions(
                grants=tuple(grant for grant, _ in expectations),
            )
            if _inspect_memory_plan_records(
                expectations, tuple(record for record, _ in records),
            ) is not _MemoryOperationAuthorityInspectionState.READY:
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
            draft = invocation_events._prepare_memory_operation_intent_draft(
                app_home=self._app_home, operation_id=operation_id,
                parent_operation_id=self._identity.invocation_id,
                participant=participant, participant_snapshot=snapshot,
            )
            self._intent_draft = draft
            actor, payload = invocation_events._memory_operation_intent_draft_values(draft)
            return actor, payload, metadata

    def accept_intent(self, event, *, history, provider=None):
        """Receive the exact receipt only after the caller's claim commits cleanly."""
        self._require_ready()
        if self._intent is not None or self._intent_draft is None:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        publication = self._mounted_runtime.loading_result._publication_metadata
        if (publication is None or publication.history != history
                or provider is not None and publication.storage_provider is not provider):
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        self._intent = invocation_events._prove_memory_operation_intent_draft(
            draft=self._intent_draft, intent_event=event,
            storage_provider=publication.storage_provider, storage_history=history,
        )
        self._intent_event = event

    def _require_participant_identity(self, metadata):
        if (metadata.binding.caller_plugin_id != self._identity.agent_provider_plugin_id
                or metadata.provider.provider_id != self._identity.memory_observe_provider_id
                or metadata.binding.digest != self._identity.memory_observe_binding_digest
                or metadata.binding.payload["memory_scope_digest"] != self._identity.memory_scope_digest
                or not _resolve_memory_observe_execution_profile(participant=metadata).persistence_admitted):
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        parent_operation_id: str,
        causal_exclusion_id: str,
        claim_event: Event,
        revalidate: _SequentialMemoryObservationClaimRevalidator,
    ) -> SequentialMemoryObserveEffectDraft:
        self._require_ready()
        if self._intent is None:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        with self._lock:
            self._state = "invoked"
        if (
            original_input != self._original_input
            or parent_operation_id != self._envelope.causal_exclusion_id
            or causal_exclusion_id != self._envelope.causal_exclusion_id
            or type(claim_event) is not Event
            or type(revalidate) is not _SequentialMemoryObservationClaimRevalidator
        ):
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        exact_revalidate = revalidate._require_exact_effect(
            claim_event=claim_event,
            invocation_id=self._identity.invocation_id,
            actor_id=self._identity.agent_provider_plugin_id,
            memory_observe_provider_id=self._identity.memory_observe_provider_id,
            memory_observe_binding_digest=self._identity.memory_observe_binding_digest,
        )
        if self._pair_currentness is not None:
            self._pair_currentness._claim_observe_owner(
                wrapper=self,
                prepared_owner=self._prepared_owner,
            )
        else:
            self._prepared_owner._claim_for_fanout()
        app_home, source_roots, plan, lanes, identities = _validate_profile_structural_inputs(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            prepared_owner=self._prepared_owner,
            command_origin=self._command_origin,
            revalidate_outer_flow=exact_revalidate,
        )
        if len(plan.participants) != 1 or len(lanes) != 1 or len(identities) != 1:
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        participant, operation_id = identities[0]
        participant_snapshot = self._prepared_owner._participant_snapshot(participant)
        metadata = (
            participant if participant_snapshot is None else participant_snapshot._materialize()
        )
        if (
            type(participant) is not PreparedMemoryObserveParticipant
            or participant
            is not (
                plan.participants[0]
                if participant_snapshot is None
                else participant_snapshot.participant_token
            )
        ):
            raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        self._require_participant_identity(metadata)
        if self._pair_currentness is not None:
            self._pair_currentness._begin_observe_invocation(
                wrapper=self,
                prepared_owner=self._prepared_owner,
            )
        invocation = _invoke_memory_observe_profile_participant(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=self._mounted_runtime,
            prepared_owner=self._prepared_owner,
            lane_custody=lanes[0],
            participant=participant,
            operation_id=operation_id,
            envelope=self._envelope,
            command_origin=self._command_origin,
            vault=self._vault,
            revalidate_outer_flow=exact_revalidate,
            proven_intent=self._intent,
        )
        invocation_state, _disposition = _validated_observe_invocation_result(invocation)
        result = SequentialMemoryObserveEffectDraft(
            invocation_state=invocation_state, memory_intent=self._intent_event,
            memory_outcome_payload=invocation_events._take_memory_operation_outcome_draft(self._intent),
        )
        if self._pair_currentness is not None:
            self._pair_currentness._mark_observe_terminal(
                wrapper=self,
                prepared_owner=self._prepared_owner,
            )
        with self._lock:
            self._state = "terminal"
        return result

    def revoke(self) -> None:
        with self._lock:
            self._state = "revoked"
            owner = self._prepared_owner
            pair_currentness = self._pair_currentness
        if pair_currentness is not None:
            with suppress(BaseException):
                pair_currentness._revoke_observe_owner(
                    wrapper=self,
                    prepared_owner=owner,
                )
        else:
            with suppress(BaseException):
                owner._revoke()

    def _revoke_for_sequential_response_construction_cleanup(
        self,
        *,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
        pair_currentness: SequentialADR121MemoryPairCurrentness,
        require_owner_thread: bool = True,
    ) -> None:
        """Prove selected-v2 Observe retirement without v1's suppressed API."""

        with self._lock:
            if (
                (require_owner_thread and get_ident() != self._owner_thread_id)
                or self._prepared_owner is not prepared_owner
                or self._pair_currentness is not pair_currentness
            ):
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
        pair_currentness._revoke_observe_owner_for_response_construction(
            wrapper=self,
            prepared_owner=prepared_owner,
        )
        with self._lock:
            if (
                self._prepared_owner is not prepared_owner
                or self._pair_currentness is not pair_currentness
            ):
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)
            self._state = "revoked"
            self._prepared_owner = None
            self._pair_currentness = None
            self._envelope = None
            self._intent_draft = self._intent = self._intent_event = None
            self._identity = None
            self._original_input = ()
            self._vault = None

    def _require_ready(self) -> None:
        with self._lock:
            if get_ident() != self._owner_thread_id or self._state != "ready":
                raise SequentialMemoryObservationUnavailable(_OBSERVATION_UNAVAILABLE_REASON)


class SequentialMemoryObservationLedger:
    """Terminal-Run facts in explicit phases, or the retained legacy session."""

    __slots__ = ("_storage", "_history", "_participants", "_claim", "_state", "_thread",
                 "_owner", "_memory_intent", "_memory_participant")

    def __init__(self, *, storage, expected_history, owner=None):
        if type(expected_history) is not CoreHistoryAdmission:
            raise TypeError("observation ledger requires captured Core history.")
        if owner is not None and type(owner) is not SequentialADR121MemoryObserveOwner:
            raise TypeError("Observation requires its exact transferred Memory owner.")
        self._storage, self._history = storage, expected_history
        self._owner, self._memory_intent = owner, None
        self._memory_participant = None
        self._claim, self._state, self._thread = None, "ready", get_ident()
        if type(storage) is RunStorage:
            if storage.history != expected_history:
                raise ValueError("observation ledger history changed.")
            self._participants = None
            return
        self._participants = (
            storage.transactions,
            storage.history,
            storage.runtime,
            storage.events,
        )
        with self._snapshot("memory_observation_prepare"):
            pass

    def _require_storage(self, scope=None):
        storage = self._storage
        current = (storage.transactions, storage.history, storage.runtime, storage.events)
        if any(a is not b for a, b in zip(current, self._participants, strict=True)):
            raise ValueError("observation ledger participants changed.")
        if scope is not None:
            storage.require_participants(scope)
        storage.history.require_current(self._history, scope=scope)

    @contextmanager
    def _transaction(self, operation):
        if type(self._storage) is RunStorage:
            with self._storage.write(operation) as phase:
                yield phase, phase.scope, phase.session
            return
        with runtime_currentness_transaction(self._storage) as scope:
            self._require_storage(scope)
            yield None, scope, self._storage
            self._require_storage(scope)

    @contextmanager
    def _snapshot(self, operation):
        if type(self._storage) is RunStorage:
            with self._storage.read(operation) as phase:
                yield phase.session
            return
        with self._storage.read_snapshot():
            self._require_storage()
            yield self._storage
            self._require_storage()

    def append_claim_and_readback(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        payload: object,
    ) -> SequentialMemoryObservationWrite:
        if get_ident() != self._thread or self._state != "ready":
            return SequentialMemoryObservationWrite(state="unavailable")
        self._state = "retired"
        try:
            exact_payload = validate_agent_run_sequential_observation_claim_payload(payload)
            if exact_payload != _observation_claim_payload(
                identity, recorded_at=exact_payload["recorded_at"],
            ):
                raise ValueError("Observation claim differs from its live identity.")
        except Exception:
            return SequentialMemoryObservationWrite(state="unavailable")
        written: Event | None = None
        phase = None
        scope: TransactionScope | None = None
        try:
            with self._transaction("memory_observation_claim") as (phase, scope, session):
                checkpoint = session.transactions.phase_checkpoint(scope)
                self._require_terminal(session, identity, agent_terminal_state)
                claims, terminals = self._observation_facts(session, identity)
                if claims or terminals:
                    raise ValueError
                if self._owner is not None:
                    if self._owner.identity is not identity:
                        raise ValueError("Observation owner differs from its claim.")
                    actor, intent_payload, participant = self._owner.prepare_intent(session, scope)
                    invocation_events._require_operation_id_unused(
                        session.events, operation_id=intent_payload["operation_id"],
                    )
                session.transactions.require_phase_unchanged(scope, checkpoint)
                written = session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                    actor_id=identity.agent_provider_plugin_id,
                    source=SEQUENTIAL_AGENT_EVENT_SOURCE,
                    payload=exact_payload,
                )
                checkpoint = session.transactions.phase_checkpoint(scope)
                _require_exact_observation_event(
                    session.events.get_event(written.id),
                    written,
                    event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                    actor_id=identity.agent_provider_plugin_id,
                    payload=exact_payload,
                )
                session.transactions.require_phase_unchanged(scope, checkpoint)
                if self._owner is not None:
                    intent = invocation_events._append_memory_fact_in_transaction(
                        session, scope, event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        actor_id=actor, payload=intent_payload,
                    )
        except TransactionOutcomeUnknownError:
            return SequentialMemoryObservationWrite(state="outcome_unknown")
        except Exception:
            return self._rollback_write(phase, scope)
        if self._owner is not None:
            try:
                self._owner.accept_intent(
                    intent, history=self._history,
                    provider=self._storage.provider if type(self._storage) is RunStorage else None,
                )
            except Exception:
                return SequentialMemoryObservationWrite(state="outcome_unknown")
            self._memory_intent = intent
            self._memory_participant = participant
        self._claim = (identity, agent_terminal_state, written, self._storage, self._history)
        self._state = "claimed"
        return SequentialMemoryObservationWrite(state="confirmed", event=written)

    def revalidate_claim_for_effect(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
    ) -> str | None:
        """Check local custody of this writer's receipt; Memory owns current authority."""
        try:
            if get_ident() != self._thread or self._state != "claimed":
                return "unavailable"
            known_identity, terminal, event, storage, history = self._claim
            if (identity is not known_identity or terminal != agent_terminal_state
                    or claim_event is not event or storage is not self._storage
                    or history != self._history):
                return "unavailable"
            if type(storage) is RunStorage:
                storage._require_available("memory_observation_custody")
                if storage.history != history:
                    return "unavailable"
            elif any(current is not captured for current, captured in zip(
                (storage.transactions, storage.history, storage.runtime, storage.events),
                self._participants, strict=True,
            )):
                return "unavailable"
            return None
        except Exception:
            return "unavailable"

    def append_terminal_and_readback(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
        effect: SequentialMemoryObserveEffectResult | SequentialMemoryObserveEffectDraft,
        recorded_at: str,
    ) -> SequentialMemoryObservationWrite:
        if self.revalidate_claim_for_effect(
            identity=identity, agent_terminal_state=agent_terminal_state, claim_event=claim_event,
        ) is not None:
            return SequentialMemoryObservationWrite(state="unavailable")
        self._state, self._claim = "retired", None
        try:
            if type(effect) is SequentialMemoryObserveEffectDraft:
                if self._memory_intent is None or effect.memory_intent is not self._memory_intent:
                    raise ValueError("Observation outcome differs from its acknowledged intent.")
                if effect.memory_outcome_payload is not None:
                    invocation_events._require_matching_identity(
                        intent_payload=self._memory_intent.payload,
                        outcome_payload=effect.memory_outcome_payload,
                    )
            elif type(effect) is not SequentialMemoryObserveEffectResult:
                raise ValueError("Invalid observation effect result.")
        except Exception:
            return SequentialMemoryObservationWrite(state="unavailable")
        written: Event | None = None
        phase = None
        scope: TransactionScope | None = None
        try:
            with self._transaction("memory_observation_terminal") as (phase, scope, session):
                checkpoint = session.transactions.phase_checkpoint(scope)
                if self._memory_intent is not None:
                    intent, outcome = _operation_fact_pair(
                        session.events, operation_id=self._memory_intent.payload["operation_id"],
                        participant=self._memory_participant, parent_operation_id=identity.invocation_id,
                    )
                    if intent != self._memory_intent or outcome is not None:
                        raise ValueError("Observation settlement has conflicting Memory facts.")
                self._require_terminal(session, identity, agent_terminal_state)
                claims, terminals = self._observation_facts(session, identity)
                if claims != (claim_event,) or terminals:
                    raise ValueError
                session.transactions.require_phase_unchanged(scope, checkpoint)
                if type(effect) is SequentialMemoryObserveEffectDraft:
                    outcome = None
                    if effect.memory_outcome_payload is not None:
                        outcome = invocation_events._append_memory_fact_in_transaction(
                            session, scope, event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                            actor_id=identity.agent_provider_plugin_id,
                            payload=effect.memory_outcome_payload, preceding=self._memory_intent,
                        )
                    effect = effect.resolve(None if outcome is None else outcome.id)
                checkpoint = session.transactions.phase_checkpoint(scope)
                _require_effect_memory_facts(session.events, identity=identity, effect=effect)
                exact_payload = _observation_terminal_payload(
                    identity, claim_event_id=claim_event.id, effect=effect, recorded_at=recorded_at,
                )
                session.transactions.require_phase_unchanged(scope, checkpoint)
                written = session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
                    actor_id=identity.agent_provider_plugin_id,
                    source=SEQUENTIAL_AGENT_EVENT_SOURCE,
                    payload=exact_payload,
                )
                checkpoint = session.transactions.phase_checkpoint(scope)
                _require_exact_observation_event(
                    session.events.get_event(written.id),
                    written,
                    event_type=SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
                    actor_id=identity.agent_provider_plugin_id,
                    payload=exact_payload,
                )
                session.transactions.require_phase_unchanged(scope, checkpoint)
        except TransactionOutcomeUnknownError:
            return SequentialMemoryObservationWrite(state="outcome_unknown")
        except Exception:
            return self._rollback_write(phase, scope)
        return SequentialMemoryObservationWrite(state="confirmed", event=written)

    def _require_terminal(
        self,
        session,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
    ) -> None:
        run = session.runtime.get_run(identity.run_id)
        job = session.runtime.get_job(identity.job_id)
        expected_run = RunState(agent_terminal_state)
        expected_job = JobState(agent_terminal_state)
        if (
            run is None
            or job is None
            or run.job_id != identity.job_id
            or run.state is not expected_run
            or job.job_type != AGENT_RUN_JOB_TYPE
            or job.state is not expected_job
        ):
            raise ValueError

    def _observation_facts(
        self,
        session,
        identity: SequentialMemoryObservationIdentity,
    ) -> tuple[tuple[Event, ...], tuple[Event, ...]]:
        claims: list[Event] = []
        terminals: list[Event] = []
        facts = session.events.list_events_by_type(
            event_types=(
                SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
            ),
            run_id=identity.run_id,
            limit=3,
        )
        for fact in facts:
            if fact.event_type == SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE:
                parsed = validate_agent_run_sequential_observation_claim_payload(fact.payload)
                target = claims
            elif fact.event_type == SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE:
                parsed = validate_agent_run_sequential_observation_terminal_payload(fact.payload)
                target = terminals
            else:
                raise ValueError
            if (
                parsed["run_id"] != identity.run_id
                or fact.source != SEQUENTIAL_AGENT_EVENT_SOURCE
                or fact.actor_id != identity.agent_provider_plugin_id
            ):
                raise ValueError
            target.append(fact)
        return tuple(claims), tuple(terminals)

    def _rollback_write(
        self, phase, scope: TransactionScope | None
    ) -> SequentialMemoryObservationWrite:
        try:
            if type(self._storage) is RunStorage:
                if phase is None:
                    raise ValueError("Memory observation rollback proof is unavailable.")
                phase.require_rolled_back()
            else:
                self._storage.require_rolled_back(scope)
            return SequentialMemoryObservationWrite(state="unavailable")
        except Exception:
            return SequentialMemoryObservationWrite(state="outcome_unknown")


def _operation_fact_pair(
    events: object,
    *,
    operation_id: str,
    participant: PreparedMemoryObserveParticipant,
    parent_operation_id: str,
) -> tuple[Event | None, Event | None]:
    # Do not filter provider/parent coordinates: conflicting same-operation
    # facts must remain visible. Two facts plus one witness bound the read.
    facts = events.list_events_by_type(
        event_types=_MEMORY_FACT_TYPES, operation_id=operation_id, limit=3
    )
    intents: list[Event] = []
    outcomes: list[Event] = []
    for fact in facts:
        if fact.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
            parsed = parse_memory_operation_intent_payload(fact.payload)
            target = intents
        elif fact.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE:
            parsed = parse_memory_operation_outcome_payload(fact.payload)
            target = outcomes
        else:
            raise ValueError
        if parsed["operation_id"] != operation_id:
            raise ValueError
        if (
            fact.source != MEMORY_OPERATION_EVENT_SOURCE
            or fact.actor_id != participant.binding.caller_plugin_id
            or parsed["parent_operation_id"] != parent_operation_id
            or parsed["capability_name"] != MEMORY_OBSERVE_CAPABILITY_NAME
            or parsed["provider_ordinal"] != participant.selection.participant_ordinal
            or parsed["provider_required"] is not participant.selection.participant_required
            or parsed["selected_provider_id"] != participant.provider.provider_id
            or parsed["selected_provider_plugin_id"] != participant.provider.provider_plugin_id
            or parsed["activated_manifest_digest"]
            != participant.provider_activation.manifest_digest
            or parsed["runtime_artifact_revision"]
            != participant.provider_contract.runtime_artifact_revision
            or parsed["binding_digest"] != participant.binding.digest
            or parsed["authority_scope_digest"] != participant.authority_scope.digest
            or parsed["payload_persisted"] is not False
            or parsed["response_data_persisted"] is not False
        ):
            raise ValueError
        target.append(fact)
    if len(intents) > 1 or len(outcomes) > 1 or (outcomes and not intents):
        raise ValueError
    if (
        intents
        and outcomes
        and any(
            outcomes[0].payload[field_name] != intents[0].payload[field_name]
            for field_name in MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS
        )
    ):
        raise ValueError
    if intents and outcomes and intents[0].sequence >= outcomes[0].sequence:
        raise ValueError
    return (intents[0] if intents else None, outcomes[0] if outcomes else None)


def _require_effect_memory_facts(
    events: ConversationEventStore,
    *,
    identity: SequentialMemoryObservationIdentity,
    effect: SequentialMemoryObserveEffectResult,
) -> None:
    intent = (
        None
        if effect.memory_intent_event_id is None
        else events.get_event(effect.memory_intent_event_id)
    )
    outcome = (
        None
        if effect.memory_outcome_event_id is None
        else events.get_event(effect.memory_outcome_event_id)
    )
    if effect.memory_intent_event_id is not None:
        if type(intent) is not Event:
            raise ValueError
        parsed_intent = parse_memory_operation_intent_payload(intent.payload)
        if (
            intent.event_type != MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
            or intent.source != MEMORY_OPERATION_EVENT_SOURCE
            or intent.actor_id != identity.agent_provider_plugin_id
            or parsed_intent["parent_operation_id"] != identity.invocation_id
            or parsed_intent["capability_name"] != MEMORY_OBSERVE_CAPABILITY_NAME
            or parsed_intent["selected_provider_id"] != identity.memory_observe_provider_id
            or parsed_intent["selected_provider_plugin_id"] != identity.memory_plugin_id
            or parsed_intent["activated_manifest_digest"] != identity.memory_observe_manifest_digest
            or parsed_intent["runtime_artifact_revision"]
            != identity.memory_observe_runtime_artifact_revision
            or parsed_intent["binding_digest"] != identity.memory_observe_binding_digest
            or parsed_intent["authority_scope_digest"]
            != identity.memory_observe_authority_scope_digest
            or parsed_intent["payload_persisted"] is not False
            or parsed_intent["response_data_persisted"] is not False
        ):
            raise ValueError
    if effect.memory_outcome_event_id is not None:
        if type(outcome) is not Event or type(intent) is not Event:
            raise ValueError
        parsed_outcome = parse_memory_operation_outcome_payload(outcome.payload)
        if (
            outcome.event_type != MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
            or outcome.source != MEMORY_OPERATION_EVENT_SOURCE
            or outcome.actor_id != identity.agent_provider_plugin_id
            or intent.sequence >= outcome.sequence
            or any(
                outcome.payload[field_name] != intent.payload[field_name]
                for field_name in MEMORY_OPERATION_INTENT_PAYLOAD_FIELDS
            )
            or (effect.lane_state == "succeeded" and parsed_outcome["outcome_state"] != "success")
            or (effect.lane_state == "failed" and parsed_outcome["outcome_state"] != "failed")
            or (
                effect.lane_state == "outcome_unknown"
                and parsed_outcome["outcome_state"] != "outcome_unknown"
            )
        ):
            raise ValueError


def _require_exact_observation_event(
    actual: Event | None,
    expected: Event,
    *,
    event_type: str,
    actor_id: str,
    payload: Mapping[str, Any],
) -> None:
    if (
        actual != expected
        or actual is None
        or actual.event_type != event_type
        or actual.actor_id != actor_id
        or actual.source != SEQUENTIAL_AGENT_EVENT_SOURCE
        or actual.payload != payload
    ):
        raise ValueError
