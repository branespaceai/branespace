"""Closed image-generation and Web-search callbacks for one sequential Run."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import RLock, get_ident
from typing import Any, Protocol

from branespace.app.services.agent_runs.sequential.native_tool_preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agent_sessions.operation_workspace import (
    AgentSessionOperationWorkspace,
    AgentSessionOperationWorkspaceError,
)
from branespace.app.services.agent_tools.bound_invocations import (
    invoke_bound_image_generation,
    invoke_bound_web_search,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_MAX_COUNT,
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
    AgentRunArtifactDraft,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.sequential_contracts import (
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.agents.sequential_native_tool_facts import (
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
from branespace.kernel.domain.tools.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    ImageGenerationResponse,
)
from branespace.kernel.domain.tools.web_search import (
    WEB_SEARCH_CAPABILITY_NAME,
    WebSearchResponse,
)
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.ports.transactions import TransactionScope

from .lifecycle_types import (
    SequentialMoveCallbackResult,
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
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


class SequentialImageDraftCustody:
    """Run-scoped image bytes claimable only after proven aggregate success."""

    __slots__ = (
        "_drafts",
        "_lock",
        "_output_workspace",
        "_reserved_names",
        "_state",
        "_workspace_required",
    )

    def __init__(
        self,
        *,
        output_workspace: AgentSessionOperationWorkspace | None = None,
        workspace_required: bool = False,
    ) -> None:
        if (
            output_workspace is not None
            and type(output_workspace) is not AgentSessionOperationWorkspace
        ) or type(workspace_required) is not bool:
            raise TypeError("generated image output workspace is invalid.")
        self._drafts: dict[str, AgentRunArtifactDraft] = {}
        self._reserved_names: set[str] = set()
        self._output_workspace = output_workspace
        self._workspace_required = workspace_required
        self._state = "open"
        self._lock = RLock()

    def reserve(self, display_name: str) -> bool:
        """Reserve one output name before a provider effect; duplicates fail closed."""

        with self._lock:
            workspace_budget = self._workspace_output_budget()
            workspace_names = None if workspace_budget is None else workspace_budget[0]
            workspace_bytes = None if workspace_budget is None else workspace_budget[1]
            retained_bytes = sum(len(draft.content) for draft in self._drafts.values())
            pending_reservations = len(self._reserved_names.difference(self._drafts))
            if (
                self._state != "open"
                or type(display_name) is not str
                or not display_name
                or workspace_names is None
                or workspace_bytes is None
                or display_name in workspace_names
                or display_name in self._reserved_names
                or len(workspace_names | self._reserved_names) >= AGENT_RUN_ARTIFACT_MAX_COUNT
                or workspace_bytes
                + retained_bytes
                + ((pending_reservations + 1) * IMAGE_GENERATE_MAX_CONTENT_BYTES)
                > AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES
            ):
                return False
            self._reserved_names.add(display_name)
            return True

    def _workspace_output_budget(self) -> tuple[set[str], int] | None:
        workspace = self._output_workspace
        if workspace is None:
            return None if self._workspace_required else (set(), 0)
        try:
            budget = workspace.inspect_output_budget()
        except AgentSessionOperationWorkspaceError:
            return None
        return set(budget.names), budget.aggregate_bytes

    def retain_reserved(self, response: ImageGenerationResponse) -> None:
        if type(response) is not ImageGenerationResponse:
            raise ValueError("generated image response is invalid.")
        with self._lock:
            name = response.display_name
            if self._state != "open" or name not in self._reserved_names or name in self._drafts:
                raise ValueError("generated image custody is not reserved.")
            draft = AgentRunArtifactDraft(
                position=len(self._drafts) + 1,
                display_name=name,
                media_type=response.media_type,
                content=response.content,
            )
            AgentRunNativeImageArtifactDrafts((*self._drafts.values(), draft))
            self._drafts[name] = draft

    def claim_after_success(self) -> AgentRunNativeImageArtifactDrafts:
        with self._lock:
            if self._state != "open":
                raise RuntimeError("generated image custody is already closed.")
            self._state = "claimed"
            return AgentRunNativeImageArtifactDrafts(tuple(self._drafts.values()))

    def discard(self) -> None:
        with self._lock:
            if self._state == "open":
                self._state = "discarded"
                self._drafts.clear()
                self._reserved_names.clear()


@dataclass(frozen=True, slots=True, repr=False)
class SequentialNativeToolEffectCustody:
    """Exact provider runtime and secret custody for one optional bound role."""

    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    prepared: PreparedSequentialNativeTool = field(repr=False)
    vault: SecretVault | None = field(default=None, repr=False, compare=False)
    image_drafts: SequentialImageDraftCustody | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        home = resolve_home(self.app_home)
        roots = _canonical_source_roots(self.plugin_source_roots)
        if (
            type(self.mounted_runtime) is not MountedPluginRuntime
            or type(self.prepared) is not PreparedSequentialNativeTool
        ):
            raise ValueError("sequential native-tool effect custody is invalid.")
        capability_name = self.prepared.binding.payload["capability_name"]
        if (
            capability_name == IMAGE_GENERATE_CAPABILITY_NAME
            and type(self.image_drafts) is not SequentialImageDraftCustody
        ) or (capability_name == WEB_SEARCH_CAPABILITY_NAME and self.image_drafts is not None):
            raise ValueError("sequential native-tool effect custody role is invalid.")
        object.__setattr__(self, "app_home", home)
        object.__setattr__(self, "plugin_source_roots", roots)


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

    def list_events_by_type(self, *, event_types: tuple[str, ...]) -> tuple[Event, ...]: ...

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
        "_prompt_or_query",
        "_session",
    )

    def __init__(
        self,
        *,
        identity: SequentialNativeToolCallbackIdentity,
        session: SequentialNativeToolSessionCustody,
        ledger: SequentialNativeToolFactLedger,
        custody: SequentialNativeToolEffectCustody,
        prompt_or_query: str,
        display_name: str | None,
    ) -> None:
        self._identity = identity
        self._session = session
        self._ledger = ledger
        self._custody = custody
        self._prompt_or_query = prompt_or_query
        self._display_name = display_name
        self._captured_intent: Event | None = None
        self._captured_terminal: tuple[Event, Relation | None] | None = None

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

    def _append_intent(
        self,
        *,
        role: SequentialMoveRole,
        scope: TransactionScope,
        move: Move,
        callback_ordinal: int,
    ) -> SequentialMoveIntentEvidence:
        self._ledger.require_active(scope)
        self._require_running_move(move, role=role, callback_ordinal=callback_ordinal)
        intent = self._ledger.append(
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
    ) -> None:
        intent = self._captured_intent
        matching = tuple(
            event
            for event in self._ledger.list_events_by_type(
                event_types=(SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,)
            )
            if event.payload.get("move_id") == move.id
        )
        if (
            type(intent) is not Event
            or evidence.role is not role
            or evidence.intent_event_id != intent.id
            or evidence.supporting_event_ids
            or self._ledger.get_event(intent.id) != intent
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
        if self._identity.role is SequentialMoveRole.IMAGE_GENERATION:
            drafts = self._custody.image_drafts
            if (
                self._display_name is None
                or drafts is None
                or not drafts.reserve(self._display_name)
            ):
                return self._known_effect(move=move, state="request_invalid", response=None)
            result = invoke_bound_image_generation(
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
        result = invoke_bound_web_search(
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
    ) -> SequentialMoveTerminalEvidence:
        self._ledger.require_active(scope)
        known = effect.value
        if (
            type(known) is not KnownNativeToolEffect
            or known.move_id != move.id
            or known.callback_ordinal != move.sequence
            or type(self._captured_intent) is not Event
            or intent.intent_event_id != self._captured_intent.id
        ):
            raise ValueError("native-tool terminal effect is invalid.")
        trace = self._ledger.append(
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
            relation = self._ledger.create_relation_in_current_transaction(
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
    ) -> None:
        captured = self._captured_terminal
        if captured is None:
            raise SequentialMoveOutcomeUnknown("native-tool T2 readback is uncertain.")
        trace, relation = captured
        matching = tuple(
            event
            for event in self._ledger.list_events_by_type(
                event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,)
            )
            if event.payload.get("invocation_id") == move.id
            and event.payload.get("capability_name")
            == self._custody.prepared.binding.payload["capability_name"]
        )
        expected_relation = None if relation is None else relation.id
        known = effect.value
        if (
            type(known) is not KnownNativeToolEffect
            or terminal.role is not role
            or terminal.terminal_event_ids != (trace.id,)
            or terminal.relation_id != expected_relation
            or self._ledger.get_event(trace.id) != trace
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
            self._ledger.get_relation(relation.id) != relation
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
        "_lifecycle",
        "_lock",
        "_owner_thread_id",
        "_poisoned",
        "_session",
        "_terminal_move",
    )

    def __init__(
        self,
        *,
        identity: SequentialNativeToolCallbackIdentity,
        session: SequentialNativeToolSessionCustody,
        ledger: SequentialNativeToolFactLedger,
        lifecycle: SequentialNativeToolMoveLifecycle,
        custody: SequentialNativeToolEffectCustody,
    ) -> None:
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
            revision = self._session.require_callback_delegation_revision(
                run_id=self._identity.run_id,
                delegation_id=self._identity.delegation_id,
                delegation_scope_digest=self._identity.delegation_scope_digest,
                binding_digest=self._identity.binding_digest,
                worker_generation_id=self._identity.worker_generation_id,
            )
            identity = replace(
                self._identity,
                delegation_revision_at_admission=revision,
            )
            facts = SequentialNativeToolMoveFacts(
                identity=identity,
                session=self._session,
                ledger=self._ledger,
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
    binding = prepared.binding
    return sequential_native_tool_intent_payload(
        {
            "schema_id": "agent.run.sequential.native_tool_intent.v1",
            "schema_version": 1,
            "invocation_id": identity.invocation_id,
            "job_id": identity.job_id,
            "run_id": identity.run_id,
            "move_id": move.id,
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
    )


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


def _canonical_source_roots(value: tuple[Path, ...]) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError("native-tool source roots are invalid.")
    roots = tuple(root.expanduser().resolve() for root in value)
    if len(roots) != len(set(roots)):
        raise ValueError("native-tool source roots are not unique.")
    return roots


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
