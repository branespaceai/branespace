"""Closed image-generation and Web-search callbacks for one sequential Run."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from threading import RLock, get_ident
from typing import Any, Protocol

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveCallbackResult,
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
    SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
    sequential_native_tool_intent_payload,
    sequential_native_tool_relation_participants,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    ImageGenerationResponse,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WebSearchResponse,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

from .custody import (
    SequentialImageDraftCustody,
    SequentialNativeToolEffectCustody,
)
from .preparation import (
    PreparedSequentialNativeTool,
)

_KNOWN_FAILURE_STATES = frozenset(
    {
        "authority_denied",
        "cancelled",
        "binding_changed",
        "unavailable",
        "request_invalid",
        "provider_failed",
        "response_invalid",
    }
)
_CALLBACK_FAILURE_REASONS = frozenset(
    {
        "authority_denied",
        "binding_changed",
        "cancelled",
        "outcome_unknown",
        "provider_failed",
        "response_invalid",
        "unavailable",
    }
)


class SequentialNativeToolCallbackUnavailable(RuntimeError):
    def __init__(self, reason_code: str) -> None:
        projected = "unavailable" if reason_code == "request_invalid" else reason_code
        self.reason_code = projected if projected in _CALLBACK_FAILURE_REASONS else "unavailable"
        super().__init__("sequential native-tool callback is unavailable.")


def _require_ledger_ownership(storage, ledger, ledger_for_phase):
    if storage is None:
        if ledger is None or ledger_for_phase is not None:
            raise TypeError("Legacy native-tool callback requires its explicit ledger.")
    elif type(storage) is not RunStorage or ledger is not None or not callable(ledger_for_phase):
        raise TypeError("Native-tool callback requires its logical storage and phase ledger.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialNativeToolCallbackIdentity:
    invocation_id: str
    job_id: str
    run_id: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    delegation_id: str
    delegation_scope_digest: str
    delegation_revision_at_admission: int
    worker_generation_id: str
    execution_profile: str
    command_origin: str
    role: SequentialMoveRole

    def __post_init__(self) -> None:
        if (
            self.role
            not in {
                SequentialMoveRole.IMAGE_GENERATION,
                SequentialMoveRole.WEB_SEARCH,
            }
            or type(self.delegation_revision_at_admission) is not int
            or self.delegation_revision_at_admission < 1
        ):
            raise ValueError("sequential native-tool callback identity is invalid.")
        for value in (
            self.invocation_id,
            self.job_id,
            self.run_id,
            self.agent_provider_id,
            self.agent_provider_plugin_id,
            self.binding_digest,
            self.authority_scope_schema_id,
            self.authority_scope_digest,
            self.delegation_id,
            self.delegation_scope_digest,
            self.worker_generation_id,
            self.execution_profile,
            self.command_origin,
        ):
            if type(value) is not str or not value or value != value.strip():
                raise ValueError("sequential native-tool callback identity is invalid.")


class SequentialNativeToolFactLedger(Protocol):
    def require_active(self, scope: TransactionScope) -> None: ...

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event: ...

    def get_event(self, event_id: str) -> Event | None: ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int,
        move_id: str | None = None,
        invocation_id: str | None = None,
        capability_name: str | None = None,
    ) -> tuple[Event, ...]: ...

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation: ...

    def get_relation(self, relation_id: str) -> Relation | None: ...


class SequentialNativeToolMoveLifecycle(Protocol):
    def invoke_image_generation[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: object,
        execute_effect: object,
    ) -> SequentialMoveCallbackResult[ValueT]: ...

    def invoke_web_search[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: object,
        execute_effect: object,
    ) -> SequentialMoveCallbackResult[ValueT]: ...


class SequentialNativeToolSessionCustody(Protocol):
    def require_callback_delegation_revision(
        self,
        *,
        run_id: str,
        delegation_id: str,
        delegation_scope_digest: str,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase=None,
    ) -> int: ...

    def native_tool_effect_currentness(
        self,
        *,
        role: SequentialMoveRole,
        run_id: str,
        move_id: str,
        callback_ordinal: int,
        binding_digest: str,
        worker_generation_id: str,
    ) -> str | None: ...


@dataclass(frozen=True, slots=True, repr=False)
class KnownNativeToolEffect:
    move_id: str
    callback_ordinal: int
    invocation_state: str
    response: ImageGenerationResponse | WebSearchResponse | None = field(repr=False)
    provider_failure_code: str | None = None


class SequentialNativeToolMoveFacts:
    """One callback-affine native-tool T1/effect/T2 implementation."""

    __slots__ = (
        "_captured_intent",
        "_captured_terminal",
        "_custody",
        "_display_name",
        "_identity",
        "_ledger",
        "_ledger_for_phase",
        "_prompt_or_query",
        "_session",
        "_storage",
    )

    def __init__(
        self,
        *,
        identity: SequentialNativeToolCallbackIdentity,
        session: SequentialNativeToolSessionCustody,
        ledger: SequentialNativeToolFactLedger | None = None,
        storage: RunStorage | None = None,
        ledger_for_phase=None,
        custody: SequentialNativeToolEffectCustody,
        prompt_or_query: str,
        display_name: str | None,
    ) -> None:
        _require_ledger_ownership(storage, ledger, ledger_for_phase)
        self._storage, self._ledger_for_phase = storage, ledger_for_phase
        self._identity = identity
        self._session = session
        self._ledger = ledger
        self._custody = custody
        self._prompt_or_query = prompt_or_query
        self._display_name = display_name
        self._captured_intent: Event | None = None
        self._captured_terminal: tuple[Event, Relation | None] | None = None

    def _phase_ledger(self, storage_phase, *, scope=None):
        if self._storage is None:
            if storage_phase is not None:
                raise ValueError("Legacy native-tool facts cannot receive a Run storage phase.")
            return self._ledger
        if scope is None:
            self._storage.require_phase(storage_phase)
        else:
            self._storage.require_phase(storage_phase, scope=scope)
        return self._ledger_for_phase(storage_phase)

    def append_image_generation_intent_in_current_transaction(self, **values: Any):
        return self._append_intent(role=SequentialMoveRole.IMAGE_GENERATION, **values)

    def append_web_search_intent_in_current_transaction(self, **values: Any):
        return self._append_intent(role=SequentialMoveRole.WEB_SEARCH, **values)

    def require_image_generation_intent_readback(self, **values: Any) -> None:
        self._require_intent(role=SequentialMoveRole.IMAGE_GENERATION, **values)

    def require_web_search_intent_readback(self, **values: Any) -> None:
        self._require_intent(role=SequentialMoveRole.WEB_SEARCH, **values)

    def append_image_generation_terminal_in_current_transaction(self, **values: Any):
        return self._append_terminal(role=SequentialMoveRole.IMAGE_GENERATION, **values)

    def append_web_search_terminal_in_current_transaction(self, **values: Any):
        return self._append_terminal(role=SequentialMoveRole.WEB_SEARCH, **values)

    def require_image_generation_terminal_readback(self, **values: Any) -> None:
        self._require_terminal(role=SequentialMoveRole.IMAGE_GENERATION, **values)

    def require_web_search_terminal_readback(self, **values: Any) -> None:
        self._require_terminal(role=SequentialMoveRole.WEB_SEARCH, **values)

    def prepare_start_command(self, *, history, job, run, prefix, actor_id, move_metadata):
        from branespace.kernel.ports.tools.native_start import FunctionToolNativeStartCommand

        return FunctionToolNativeStartCommand(
            history=history, job=job, run=run, prefix=prefix, actor_id=actor_id,
            move_metadata=move_metadata,
            intent_fields=_native_tool_intent_fields(self._identity, self._custody.prepared),
        )

    def accept_started_intent(self, result, *, role, callback_ordinal):
        self._require_running_move(result.move, role=role, callback_ordinal=callback_ordinal)
        if result.intent.payload != native_tool_intent_payload(
            self._identity, prepared=self._custody.prepared, move=result.move,
        ):
            raise SequentialMoveOutcomeUnknown("native-tool T1 result is uncertain.")
        self._captured_intent = result.intent
        return SequentialMoveIntentEvidence(role=role, intent_event_id=result.intent.id)

    def _append_intent(
        self,
        *,
        role: SequentialMoveRole,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
        storage_phase=None,
    ) -> SequentialMoveIntentEvidence:
        ledger = self._phase_ledger(storage_phase, scope=scope)
        ledger.require_active(scope)
        self._require_running_move(move, role=role, callback_ordinal=callback_ordinal)
        intent = ledger.append(
            event_type=SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
            actor_id=self._identity.agent_provider_plugin_id,
            source=SEQUENTIAL_NATIVE_TOOL_EVENT_SOURCE,
            payload=native_tool_intent_payload(
                self._identity,
                prepared=self._custody.prepared,
                move=move,
            ),
        )
        self._captured_intent = intent
        return SequentialMoveIntentEvidence(role=role, intent_event_id=intent.id)

    def _require_intent(
        self,
        *,
        role: SequentialMoveRole,
        move: Move,
        evidence: SequentialMoveIntentEvidence,
        storage_phase=None,
    ) -> None:
        ledger = self._phase_ledger(storage_phase)
        intent = self._captured_intent
        matching = ledger.list_events_by_type(
            event_types=(SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,), limit=2, move_id=move.id
        )
        if (
            type(intent) is not Event
            or evidence.role is not role
            or evidence.intent_event_id != intent.id
            or evidence.supporting_event_ids
            or ledger.get_event(intent.id) != intent
            or matching != (intent,)
            or intent.payload
            != native_tool_intent_payload(
                self._identity,
                prepared=self._custody.prepared,
                move=move,
            )
        ):
            raise SequentialMoveOutcomeUnknown("native-tool T1 readback is uncertain.")

    def execute_effect(
        self,
        *,
        move: Move,
        intent: SequentialMoveIntentEvidence,
    ) -> SequentialMoveEffect[KnownNativeToolEffect]:
        if self._captured_intent is None or intent.intent_event_id != self._captured_intent.id:
            raise SequentialMoveOutcomeUnknown("native-tool effect custody is uncertain.")
        state = self._effect_currentness(move)
        if state == "outcome_unknown":
            raise SequentialMoveOutcomeUnknown("native-tool currentness is uncertain.")
        if state is not None:
            return self._known_effect(move=move, state=state, response=None)

        def revalidate() -> str | None:
            current = self._effect_currentness(move)
            if current in {"authority_denied", "binding_changed"}:
                return "authority_denied"
            return current

        prepared = self._custody.prepared
        common = {
            "app_home": self._custody.app_home,
            "plugin_source_roots": self._custody.plugin_source_roots,
            "mounted_runtime": self._custody.mounted_runtime,
            "prepared": prepared,
            "invocation_id": move.id,
            "bound_agent_provider_plugin_id": self._identity.agent_provider_plugin_id,
            "caller_plugin_id": self._identity.agent_provider_plugin_id,
            "command_origin": self._identity.command_origin,
            "vault": self._custody.vault,
            "pre_provider_revalidation": revalidate,
        }
        if self._custody.remote is not None:
            common["remote"] = self._custody.remote
        if self._identity.role is SequentialMoveRole.IMAGE_GENERATION:
            drafts = self._custody.image_drafts
            if (
                self._display_name is None
                or drafts is None
                or not drafts.reserve(self._display_name)
            ):
                return self._known_effect(move=move, state="request_invalid", response=None)
            result = bound_invocations.invoke_bound_image_generation(
                **common,
                prompt=self._prompt_or_query,
                display_name=self._display_name,
            )
            response = result.response
            if result.invocation_state == "succeeded" and response is not None:
                try:
                    drafts.retain_reserved(response)
                except Exception:
                    return self._known_effect(
                        move=move,
                        state="response_invalid",
                        response=None,
                    )
            return self._known_effect(
                move=move,
                state=result.invocation_state,
                response=response,
                provider_failure_code=result.provider_failure_code,
            )
        result = bound_invocations.invoke_bound_web_search(
            **common,
            query=self._prompt_or_query,
        )
        return self._known_effect(
            move=move,
            state=result.invocation_state,
            response=result.response,
            provider_failure_code=result.provider_failure_code,
        )

    def _effect_currentness(self, move: Move) -> str | None:
        try:
            state = self._session.native_tool_effect_currentness(
                role=self._identity.role,
                run_id=self._identity.run_id,
                move_id=move.id,
                callback_ordinal=move.sequence,
                binding_digest=self._identity.binding_digest,
                worker_generation_id=self._identity.worker_generation_id,
            )
        except Exception:
            return "outcome_unknown"
        if state is None or state in _KNOWN_FAILURE_STATES | {"outcome_unknown"}:
            return state
        return "unavailable"

    def _known_effect(
        self,
        *,
        move: Move,
        state: str,
        response: ImageGenerationResponse | WebSearchResponse | None,
        provider_failure_code: str | None = None,
    ) -> SequentialMoveEffect[KnownNativeToolEffect]:
        if state == "outcome_unknown":
            raise SequentialMoveOutcomeUnknown("native-tool provider outcome is uncertain.")
        if state != "succeeded" and state not in _KNOWN_FAILURE_STATES:
            state = "unavailable"
        return SequentialMoveEffect(
            terminal_state=(MoveState.COMPLETED if state == "succeeded" else MoveState.FAILED),
            value=KnownNativeToolEffect(
                move_id=move.id,
                callback_ordinal=move.sequence,
                invocation_state=state,
                response=response if state == "succeeded" else None,
                provider_failure_code=provider_failure_code,
            ),
        )

    def _append_terminal(
        self,
        *,
        role: SequentialMoveRole,
        scope: TransactionScope,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        storage_phase=None,
    ) -> SequentialMoveTerminalEvidence:
        ledger = self._phase_ledger(storage_phase, scope=scope)
        ledger.require_active(scope)
        known = effect.value
        if (
            type(known) is not KnownNativeToolEffect
            or known.move_id != move.id
            or known.callback_ordinal != move.sequence
            or type(self._captured_intent) is not Event
            or intent.intent_event_id != self._captured_intent.id
        ):
            raise ValueError("native-tool terminal effect is invalid.")
        trace = ledger.append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=self._identity.agent_provider_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=_trace_payload(
                identity=self._identity,
                prepared=self._custody.prepared,
                move=move,
                effect=known,
            ),
        )
        relation = None
        if effect.terminal_state is MoveState.COMPLETED:
            relation = ledger.create_relation_in_current_transaction(
                scope=scope,
                relation_type=SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE,
                participants=sequential_native_tool_relation_participants(
                    move_id=move.id,
                    intent_event_id=intent.intent_event_id,
                    trace_event_id=trace.id,
                ),
                actor_id=self._identity.agent_provider_plugin_id,
            )
        self._captured_terminal = (trace, relation)
        return SequentialMoveTerminalEvidence(
            role=role,
            terminal_event_ids=(trace.id,),
            relation_id=None if relation is None else relation.id,
        )

    def _require_terminal(
        self,
        *,
        role: SequentialMoveRole,
        move: Move,
        intent: SequentialMoveIntentEvidence,
        effect: SequentialMoveEffect[Any],
        terminal: SequentialMoveTerminalEvidence,
        storage_phase=None,
    ) -> None:
        ledger = self._phase_ledger(storage_phase)
        captured = self._captured_terminal
        if captured is None:
            raise SequentialMoveOutcomeUnknown("native-tool T2 readback is uncertain.")
        trace, relation = captured
        matching = ledger.list_events_by_type(
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
            limit=2,
            invocation_id=move.id,
            capability_name=self._custody.prepared.binding.payload["capability_name"],
        )
        expected_relation = None if relation is None else relation.id
        known = effect.value
        if (
            type(known) is not KnownNativeToolEffect
            or terminal.role is not role
            or terminal.terminal_event_ids != (trace.id,)
            or terminal.relation_id != expected_relation
            or ledger.get_event(trace.id) != trace
            or matching != (trace,)
            or parse_capability_invocation_trace_payload_union(trace.payload) != trace.payload
            or trace.payload
            != _trace_payload(
                identity=self._identity,
                prepared=self._custody.prepared,
                move=move,
                effect=known,
            )
        ):
            raise SequentialMoveOutcomeUnknown("native-tool T2 trace readback is uncertain.")
        if relation is not None and (
            ledger.get_relation(relation.id) != relation
            or relation.relation_type != SEQUENTIAL_NATIVE_TOOL_RELATION_TYPE
            or relation.participants
            != sequential_native_tool_relation_participants(
                move_id=move.id,
                intent_event_id=intent.intent_event_id,
                trace_event_id=trace.id,
            )
        ):
            raise SequentialMoveOutcomeUnknown("native-tool T2 relation readback is uncertain.")

    def _require_running_move(
        self,
        move: Move,
        *,
        role: SequentialMoveRole,
        callback_ordinal: int,
    ) -> None:
        if (
            role is not self._identity.role
            or type(move) is not Move
            or move.run_id != self._identity.run_id
            or move.sequence != callback_ordinal
            or move.move_type != role.move_type
            or move.state is not MoveState.RUNNING
            or move.payload
            != native_tool_move_metadata(
                self._identity,
                prepared=self._custody.prepared,
            )
        ):
            raise ValueError("running native-tool Move is invalid.")


class _SequentialNativeToolCallback:
    __slots__ = (
        "_custody",
        "_frozen",
        "_identity",
        "_in_flight",
        "_ledger",
        "_ledger_for_phase",
        "_lifecycle",
        "_lock",
        "_owner_thread_id",
        "_poisoned",
        "_session",
        "_storage",
        "_terminal_move",
    )

    def __init__(
        self,
        *,
        identity: SequentialNativeToolCallbackIdentity,
        session: SequentialNativeToolSessionCustody,
        ledger: SequentialNativeToolFactLedger | None = None,
        storage: RunStorage | None = None,
        ledger_for_phase=None,
        lifecycle: SequentialNativeToolMoveLifecycle,
        custody: SequentialNativeToolEffectCustody,
    ) -> None:
        _require_ledger_ownership(storage, ledger, ledger_for_phase)
        self._storage, self._ledger_for_phase = storage, ledger_for_phase
        expected_capability = {
            SequentialMoveRole.IMAGE_GENERATION: IMAGE_GENERATE_CAPABILITY_NAME,
            SequentialMoveRole.WEB_SEARCH: WEB_SEARCH_CAPABILITY_NAME,
        }[identity.role]
        if custody.prepared.binding.payload["capability_name"] != expected_capability:
            raise ValueError("sequential native-tool callback role is invalid.")
        self._identity = identity
        self._session = session
        self._ledger = ledger
        self._lifecycle = lifecycle
        self._custody = custody
        self._owner_thread_id = get_ident()
        self._frozen = False
        self._poisoned = False
        self._in_flight = False
        self._terminal_move: Move | None = None
        self._lock = RLock()

    @property
    def terminal_move(self) -> Move | None:
        with self._lock:
            self._require_thread()
            return self._terminal_move

    def _invoke(self, *, prompt_or_query: str, display_name: str | None) -> KnownNativeToolEffect:
        with self._lock:
            self._require_thread()
            if self._frozen or self._poisoned or self._in_flight:
                self._poisoned = True
                raise SequentialNativeToolCallbackUnavailable("unavailable")
            self._in_flight = True
        try:
            with (
                nullcontext(None) if self._storage is None
                else self._storage.read("native.callback.delegation")
            ) as phase:
                revision = self._session.require_callback_delegation_revision(
                    run_id=self._identity.run_id,
                    delegation_id=self._identity.delegation_id,
                    delegation_scope_digest=self._identity.delegation_scope_digest,
                    binding_digest=self._identity.binding_digest,
                    worker_generation_id=self._identity.worker_generation_id,
                    **({} if phase is None else {"storage_phase": phase}),
                )
            identity = replace(
                self._identity,
                delegation_revision_at_admission=revision,
            )
            facts = SequentialNativeToolMoveFacts(
                identity=identity,
                session=self._session,
                ledger=self._ledger,
                storage=self._storage,
                ledger_for_phase=self._ledger_for_phase,
                custody=self._custody,
                prompt_or_query=prompt_or_query,
                display_name=display_name,
            )
            invoke = (
                self._lifecycle.invoke_image_generation
                if identity.role is SequentialMoveRole.IMAGE_GENERATION
                else self._lifecycle.invoke_web_search
            )
            result = invoke(
                move_metadata=native_tool_move_metadata(
                    identity,
                    prepared=self._custody.prepared,
                ),
                facts=facts,
                execute_effect=facts.execute_effect,
            )
            if (
                type(result) is not SequentialMoveCallbackResult
                or type(result.value) is not KnownNativeToolEffect
            ):
                raise SequentialNativeToolCallbackUnavailable("unavailable")
            self._terminal_move = result.move
            if result.fatal:
                raise SequentialNativeToolCallbackUnavailable(result.value.invocation_state)
            return result.value
        except SequentialMoveOutcomeUnknown:
            self._poisoned = True
            raise
        except SequentialNativeToolCallbackUnavailable:
            self._poisoned = True
            raise
        except Exception:
            self._poisoned = True
            raise SequentialNativeToolCallbackUnavailable("unavailable") from None
        finally:
            self._in_flight = False

    def freeze(self) -> None:
        with self._lock:
            self._require_thread()
            if self._in_flight:
                raise SequentialNativeToolCallbackUnavailable("unavailable")
            self._frozen = True

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            self._poisoned = True
            raise SequentialNativeToolCallbackUnavailable("unavailable")


class SequentialImageGenerationCallback(_SequentialNativeToolCallback):
    def invoke(self, *, prompt: str, display_name: str) -> Mapping[str, Any]:
        effect = self._invoke(prompt_or_query=prompt, display_name=display_name)
        response = effect.response
        if type(response) is not ImageGenerationResponse:
            raise SequentialNativeToolCallbackUnavailable("response_invalid")
        image = response.payload["image"]
        return {
            "schema_id": "agent.run.sequential.image_generation_result.v1",
            "schema_version": 1,
            "artifact": {
                "display_name": image["display_name"],
                "media_type": image["media_type"],
                "size_bytes": image["size_bytes"],
                "sha256": image["sha256"],
            },
        }


class SequentialWebSearchCallback(_SequentialNativeToolCallback):
    def invoke(self, *, query: str) -> Mapping[str, Any]:
        effect = self._invoke(prompt_or_query=query, display_name=None)
        response = effect.response
        if type(response) is not WebSearchResponse:
            raise SequentialNativeToolCallbackUnavailable("response_invalid")
        return {
            "schema_id": "agent.run.sequential.web_search_result.v1",
            "schema_version": 1,
            "answer": response.answer,
            "sources": [
                {
                    "source_ordinal": ordinal,
                    "title": source["title"],
                    "url": source["url"],
                }
                for ordinal, source in enumerate(response.sources, start=1)
            ],
        }


def native_tool_move_metadata(
    identity: SequentialNativeToolCallbackIdentity,
    *,
    prepared: PreparedSequentialNativeTool,
) -> Mapping[str, Any]:
    binding = prepared.binding
    if identity.role is SequentialMoveRole.IMAGE_GENERATION:
        role_fields = {
            "image_generation_provider_id": binding.payload["provider_id"],
            "image_generation_provider_plugin_id": binding.payload["provider_plugin_id"],
            "image_generation_model_id": binding.payload["model_id"],
            "image_generation_authority_scope_digest": binding.payload["authority_scope_digest"],
        }
    else:
        role_fields = {
            "web_search_provider_id": binding.payload["provider_id"],
            "web_search_provider_plugin_id": binding.payload["provider_plugin_id"],
            "web_search_model_id": binding.payload["model_id"],
            "web_search_authority_scope_digest": binding.payload["authority_scope_digest"],
        }
    return AgentRunSequentialMoveMetadata(
        {
            "schema_id": "agent.run.sequential.move_metadata.v1",
            "schema_version": 1,
            "invocation_id": identity.invocation_id,
            "agent_provider_id": identity.agent_provider_id,
            "agent_provider_plugin_id": identity.agent_provider_plugin_id,
            "execution_profile": identity.execution_profile,
            "binding_digest": identity.binding_digest,
            "authority_scope_schema_id": identity.authority_scope_schema_id,
            "authority_scope_digest": identity.authority_scope_digest,
            "delegation_id": identity.delegation_id,
            "delegation_scope_digest": identity.delegation_scope_digest,
            "delegation_revision_at_admission": identity.delegation_revision_at_admission,
            "move_role": identity.role.value,
            "role_binding_digest": binding.digest,
            **role_fields,
            "payload_persisted": False,
            "response_data_persisted": False,
        }
    ).payload


def native_tool_intent_payload(
    identity: SequentialNativeToolCallbackIdentity,
    *,
    prepared: PreparedSequentialNativeTool,
    move: Move,
) -> Mapping[str, Any]:
    return sequential_native_tool_intent_payload({
        **_native_tool_intent_fields(identity, prepared), "move_id": move.id,
    })


def _native_tool_intent_fields(identity, prepared):
    binding = prepared.binding
    return {
        "schema_id": "agent.run.sequential.native_tool_intent.v1",
        "schema_version": 1,
        "invocation_id": identity.invocation_id,
        "job_id": identity.job_id,
        "run_id": identity.run_id,
        "move_role": identity.role.value,
        "capability_name": binding.payload["capability_name"],
        "agent_provider_id": identity.agent_provider_id,
        "agent_provider_plugin_id": identity.agent_provider_plugin_id,
        "provider_id": binding.payload["provider_id"],
        "provider_plugin_id": binding.payload["provider_plugin_id"],
        "model_id": binding.payload["model_id"],
        "execution_profile": identity.execution_profile,
        "binding_digest": identity.binding_digest,
        "role_binding_digest": binding.digest,
        "authority_scope_schema_id": binding.payload["authority_scope_schema_id"],
        "authority_scope_digest": binding.payload["authority_scope_digest"],
        "payload_persisted": False,
        "response_data_persisted": False,
    }

def _trace_payload(
    *,
    identity: SequentialNativeToolCallbackIdentity,
    prepared: PreparedSequentialNativeTool,
    move: Move,
    effect: KnownNativeToolEffect,
) -> Mapping[str, Any]:
    state = {
        "authority_denied": "admission_denied",
        "binding_changed": "admission_denied",
        "cancelled": "unavailable",
        "request_invalid": "unavailable",
    }.get(effect.invocation_state, effect.invocation_state)
    if state == "outcome_unknown":
        raise ValueError("unknown native-tool outcomes are not traceable here.")
    provider_failure = (
        provider_failure_code_or_default(effect.provider_failure_code)
        if state == "provider_failed"
        else None
    )
    binding = prepared.binding.payload
    return capability_invocation_trace_payload(
        invocation_id=move.id,
        command_name="capability.invoke",
        command_origin=identity.command_origin,
        caller_plugin_id=identity.agent_provider_plugin_id,
        capability_name=binding["capability_name"],
        requested_provider_id=binding["provider_id"],
        selected_provider_id=binding["provider_id"],
        selected_provider_plugin_id=binding["provider_plugin_id"],
        selected_capability_name=binding["capability_name"],
        selected_risk_class="high",
        invocation_state=state,
        invocation_reason=f"Bound native-tool invocation {effect.invocation_state}.",
        provider_error_type=(
            CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE if provider_failure else None
        ),
        provider_error_reason=provider_failure,
        response_error=(
            "bound native-tool response invalid" if state == "response_invalid" else None
        ),
    )


__all__ = (
    "SequentialImageDraftCustody",
    "SequentialImageGenerationCallback",
    "SequentialNativeToolCallbackIdentity",
    "SequentialNativeToolCallbackUnavailable",
    "SequentialNativeToolEffectCustody",
    "SequentialNativeToolFactLedger",
    "SequentialWebSearchCallback",
    "native_tool_move_metadata",
)
