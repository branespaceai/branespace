from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from threading import RLock, get_ident

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from branespace.app.services.memory.operation_authority.invocation_events import (
    _memory_operation_intent_draft_values,
    _prepare_memory_operation_intent_draft,
    _prove_memory_operation_intent_draft,
    _take_memory_operation_outcome_draft,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory.operation_invocations.fanout_validation import (
    _validate_profile_structural_inputs,
    _validated_recall_invocation_result,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_profile_participant,
)
from branespace.kernel.domain.substrate.events import Event

from .callback_contracts import (
    _RECALL_UNAVAILABLE_REASON,
    SequentialMemoryRecallEffectResult,
    SequentialMemoryRecallIntentDraft,
    SequentialMemoryRecallItem,
    SequentialMemoryRecallUnavailable,
    _require_original_input,
    _require_uuid,
)

__all__ = ("SequentialADR121MemoryRecallOwner",)


class SequentialADR121MemoryRecallOwner:
    """Adapt one exact prepared ADR-121 Recall lane to caller-owned Move facts."""

    __slots__ = (
        "_app_home",
        "_command_origin",
        "_intent_draft",
        "_intent_receipt",
        "_lane_custody",
        "_lock",
        "_mounted_runtime",
        "_operation_id",
        "_owner_thread_id",
        "_pair_currentness",
        "_participant",
        "_plugin_source_roots",
        "_prepared_owner",
        "_revalidate",
        "_revalidate_in_session",
        "_state",
        "_storage",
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
        storage: RunStorage | None = None,
        revalidate: Callable[[], str | None],
        pair_currentness: SequentialADR121MemoryPairCurrentness | None = None,
        revalidate_in_session=None,
    ) -> None:
        if (
            not isinstance(app_home, Path)
            or type(plugin_source_roots) is not tuple
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or (storage is not None and type(storage) is not RunStorage)
            or not callable(revalidate)
            or (
                pair_currentness is not None
                and type(pair_currentness) is not SequentialADR121MemoryPairCurrentness
            )
        ):
            raise TypeError("exact ADR-121 Recall custody is unavailable.")
        self._app_home = app_home
        self._plugin_source_roots = plugin_source_roots
        self._mounted_runtime = mounted_runtime
        self._prepared_owner = prepared_owner
        self._command_origin = command_origin
        self._vault = vault
        self._storage = storage
        self._revalidate = revalidate
        self._revalidate_in_session = revalidate_in_session
        self._pair_currentness = pair_currentness
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "ready"
        self._participant: PreparedMemoryRecallParticipant | None = None
        self._lane_custody: object | None = None
        self._operation_id: str | None = None
        self._intent_draft: object | None = None
        self._intent_receipt = None
        if pair_currentness is not None:
            pair_currentness._bind_recall_owner(
                wrapper=self,
                prepared_owner=prepared_owner,
            )

    @property
    def revalidate(self) -> Callable[[], str | None]:
        """Return the exact outer-flow revalidator on the owning thread."""

        if get_ident() != self._owner_thread_id:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        return self._revalidate

    def _bind_run_storage(self, storage: RunStorage) -> None:
        """Attach the executing Run's owner before the first intent is claimed."""
        self._require_state("ready")
        if (type(storage) is not RunStorage
                or self._storage is not None and self._storage is not storage):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        storage._require_available("memory.bind_storage")
        self._storage = storage

    def prepare_intent(
        self,
        *,
        parent_operation_id: str,
        storage_phase=None,
    ) -> SequentialMemoryRecallIntentDraft:
        self._require_state("ready")
        _require_uuid("parent_operation_id", parent_operation_id)
        try:
            if self._storage is not None:
                self._storage.require_phase(storage_phase)
                if storage_phase.scope is None:
                    raise ValueError
            elif storage_phase is not None:
                raise ValueError
            with observe_runtime_publications(
                self._prepared_owner._runtime_publications(),
                storage_session=None if storage_phase is None else storage_phase.session,
                transaction_scope=None if storage_phase is None else storage_phase.scope,
            ) as observed:
                if self._pair_currentness is not None:
                    self._pair_currentness._claim_recall_owner(
                        wrapper=self,
                        prepared_owner=self._prepared_owner,
                        runtime_observation=observed,
                    )
                else:
                    self._prepared_owner._claim_for_fanout(runtime_observation=observed)
                app_home, source_roots, plan, lanes, identities = _validate_profile_structural_inputs(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    mounted_runtime=self._mounted_runtime,
                    prepared_owner=self._prepared_owner,
                    command_origin=self._command_origin,
                    revalidate_outer_flow=self._revalidate,
                    runtime_observation=observed,
                )
                if len(plan.participants) != 1 or len(lanes) != 1 or len(identities) != 1:
                    raise ValueError
                participant, operation_id = identities[0]
                participant_snapshot = self._prepared_owner._participant_snapshot(participant)
                metadata = (
                    participant if participant_snapshot is None else participant_snapshot._materialize()
                )
                if (
                    type(participant) is not PreparedMemoryRecallParticipant
                    or participant
                    is not (
                        plan.participants[0]
                        if participant_snapshot is None
                        else participant_snapshot.participant_token
                    )
                    or metadata.selection.participant_required is not True
                ):
                    raise ValueError
                draft = _prepare_memory_operation_intent_draft(
                    app_home=app_home,
                    operation_id=operation_id,
                    parent_operation_id=parent_operation_id,
                    participant=participant,
                    participant_snapshot=participant_snapshot,
                )
                actor_id, payload = _memory_operation_intent_draft_values(draft)
                result = SequentialMemoryRecallIntentDraft(actor_id=actor_id, payload=payload)
                with self._lock:
                    if self._state != "ready":
                        raise ValueError
                    self._app_home = app_home
                    self._plugin_source_roots = source_roots
                    self._participant = participant
                    self._lane_custody = lanes[0]
                    self._operation_id = operation_id
                    self._intent_draft = draft
                    self._state = "intent_prepared"
                return result
        except Exception:
            self.revoke()
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON) from None

    def acknowledge_intent_commit(self, *, move_id: str, intent_event: Event) -> None:
        """Accept the claim owner's exact event after acknowledged commit and cleanup."""
        self._require_state("intent_prepared")
        _require_uuid("move_id", move_id)
        if self._storage is not None:
            self._storage._require_available("memory.intent.acknowledge")
        with self._lock:
            if self._intent_receipt is not None or self._intent_draft is None:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            proven = _prove_memory_operation_intent_draft(
                draft=self._intent_draft, intent_event=intent_event,
            )
            self._intent_receipt = (move_id, intent_event, proven)
            self._state = "intent_acknowledged"

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        move_id: str,
        intent_event_id: str,
        revalidate: Callable[[], str | None],
    ) -> SequentialMemoryRecallEffectResult:
        _require_original_input(original_input)
        _require_uuid("move_id", move_id)
        _require_uuid("intent_event_id", intent_event_id)
        self._require_state("intent_acknowledged")
        if revalidate is not self._revalidate:
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        with self._lock:
            self._state = "invoked"
            participant = self._participant
            lane_custody = self._lane_custody
            operation_id = self._operation_id
            draft = self._intent_draft
            receipt, self._intent_receipt = self._intent_receipt, None
        if (
            type(participant) is not PreparedMemoryRecallParticipant
            or lane_custody is None
            or operation_id is None
            or draft is None
            or receipt is None
            or receipt[0] != move_id
            or receipt[1].id != intent_event_id
        ):
            raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        proven_intent = receipt[2]
        if self._pair_currentness is not None:
            self._pair_currentness._begin_recall_invocation(
                wrapper=self,
                prepared_owner=self._prepared_owner,
            )
        invocation = _invoke_memory_recall_profile_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            prepared_owner=self._prepared_owner,
            lane_custody=lane_custody,
            participant=participant,
            operation_id=operation_id,
            text_inputs=original_input,
            parent_operation_id=receipt[1].payload["parent_operation_id"],
            command_origin=self._command_origin,
            vault=self._vault,
            revalidate_outer_flow=self._revalidate,
            proven_intent=proven_intent,
            revalidate_outer_in_session=self._revalidate_in_session,
        )
        outcome_payload = _take_memory_operation_outcome_draft(proven_intent)
        invocation_state, text_items = _validated_recall_invocation_result(invocation)
        if invocation_state == "outcome_unknown":
            raise RuntimeError("ADR-121 Recall outcome is unknown.")
        if self._pair_currentness is not None:
            self._pair_currentness._mark_recall_terminal(
                wrapper=self,
                prepared_owner=self._prepared_owner,
            )
        with self._lock:
            self._state = "terminal"
        if invocation_state == "succeeded":
            if outcome_payload is None:
                raise RuntimeError("ADR-121 Recall terminal fact is unavailable.")
            items = tuple(
                SequentialMemoryRecallItem(item_ordinal=index, text=text)
                for index, text in enumerate(text_items)
            )
            return SequentialMemoryRecallEffectResult(
                state="contributed" if items else "empty",
                items=items,
                outcome_payload=outcome_payload,
            )
        return SequentialMemoryRecallEffectResult(
            state="known_failure",
            items=(),
            outcome_payload=outcome_payload,
            failure_reason=_sequential_recall_failure_reason(invocation_state),
        )

    def revoke(self) -> None:
        with self._lock:
            self._state = "revoked"
            self._intent_receipt = None
            owner = self._prepared_owner
            pair_currentness = self._pair_currentness
        if pair_currentness is not None:
            with suppress(BaseException):
                pair_currentness._revoke_recall_owner(
                    wrapper=self,
                    prepared_owner=owner,
                )
        else:
            with suppress(BaseException):
                owner._revoke()

    def _revoke_for_sequential_response_construction_cleanup(
        self,
        *,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
        pair_currentness: SequentialADR121MemoryPairCurrentness,
        require_owner_thread: bool = True,
    ) -> None:
        """Prove selected-v2 Recall retirement without v1's suppressed API."""

        with self._lock:
            if (
                (require_owner_thread and get_ident() != self._owner_thread_id)
                or self._prepared_owner is not prepared_owner
                or self._pair_currentness is not pair_currentness
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
        pair_currentness._revoke_recall_owner_for_response_construction(
            wrapper=self,
            prepared_owner=prepared_owner,
        )
        with self._lock:
            if (
                self._prepared_owner is not prepared_owner
                or self._pair_currentness is not pair_currentness
            ):
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)
            self._state = "revoked"
            self._prepared_owner = None
            self._pair_currentness = None
            self._intent_receipt = None
            self._storage = None
            self._intent_draft = None
            self._lane_custody = None
            self._vault = None

    def retire_unused_for_host_freeze(self) -> None:
        """Retire still-ready Recall custody through the host's terminal freeze path."""

        with self._lock:
            if self._state != "ready":
                owner = self._prepared_owner
                pair_currentness = self._pair_currentness
                self._state = "revoked"
                retire_unused = False
            else:
                owner = self._prepared_owner
                pair_currentness = self._pair_currentness
                self._state = "revoked"
                retire_unused = True
        if pair_currentness is not None:
            with suppress(BaseException):
                if retire_unused:
                    pair_currentness._retire_unused_recall_owner(
                        wrapper=self,
                        prepared_owner=owner,
                    )
                else:
                    pair_currentness._revoke_recall_owner(
                        wrapper=self,
                        prepared_owner=owner,
                    )
        else:
            with suppress(BaseException):
                owner._revoke()

    def _require_state(self, expected: str) -> None:
        with self._lock:
            if get_ident() != self._owner_thread_id or self._state != expected:
                raise SequentialMemoryRecallUnavailable(_RECALL_UNAVAILABLE_REASON)


def _sequential_recall_failure_reason(invocation_state: str) -> str:
    if invocation_state in {"authority_denied", "reveal_denied"}:
        return "authority_denied"
    if invocation_state == "unavailable":
        return "unavailable"
    if invocation_state == "provider_failed":
        return "provider_failed"
    if invocation_state == "response_invalid":
        return "response_invalid"
    return "protocol_invalid"
