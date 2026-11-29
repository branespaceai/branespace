"""Launch composition from the mounted generation's captured Core provider."""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from threading import get_ident
from types import FunctionType
from uuid import uuid4

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.runtime.storage.selection import select_cancellation_writer, selected_tool_phase
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.json_values import detached_value
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ToolReadbackPhase,
)
from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.catalog_operations import PublicSavedBindingFacts
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolInvocationCurrentnessFacts,
    FunctionToolInvocationCurrentnessRequest,
    FunctionToolMoveCurrentnessRequest,
    ModelMoveReceiptFacts,
    ModelMoveReceiptRequest,
    PublicCatalogCompositionUnsupported,
)
from branespace.kernel.ports.tools.model_start import (
    FunctionToolModelStartCommand,
    FunctionToolModelStartResult,
)
from branespace.kernel.ports.tools.native_start import (
    FunctionToolNativeStartCommand,
    FunctionToolNativeStartResult,
)

_UNSET_SCOPE = object()


class ToolDispatchStorageBusy(RuntimeError):
    """The selected marker writer refused admission and released its lease cleanly."""


class RunStoragePhase:
    """One explicit coherent callback, never an authority transferable by a seal."""

    __slots__ = (
        "_owner",
        "_session",
        "_scope",
        "_adapter",
        "_active",
        "_rollback_proven",
        "operation",
    )

    def __init__(self, owner, session, scope, operation, *, adapter: ToolReadbackPhase | None):
        self._owner, self._session, self._scope = owner, session, scope
        self._adapter = adapter
        self._active, self.operation = True, operation
        self._rollback_proven = False

    def _require_active(self):
        if (
            not self._active
            or self._owner._phase is not self
            or self._owner._thread != get_ident()
            or self._owner._closing
        ):
            raise TransactionScopeError(
                "Run storage phase is inactive or belongs to another thread."
            )

    @property
    def owner(self):
        self._require_active()
        return self._owner

    @property
    def session(self):
        self._require_active()
        return self._session

    @property
    def scope(self):
        self._require_active()
        return self._scope

    def supports_stable_reads(self):
        self._require_active()
        return self._adapter is not None and self._adapter.supports_stable_reads(
            self._session, self._scope
        )

    def require(self, *, scope=_UNSET_SCOPE):
        """Check local custody; operation boundaries own storage admission."""
        self._require_active()
        if scope is not _UNSET_SCOPE and scope is not self._scope:
            raise TransactionScopeError("Run storage scope belongs to another callback.")

        if self._scope is None:
            self._session.require_coherent_read()
        else:
            self._session.require_participant_lifetime(self._scope)

    def _validate(self):
        self.require()
        if self._scope is not None:
            self._session.require_participants(self._scope)
        self._session.history.require_current(self._owner.history, scope=self._scope)

    def require_rolled_back(self):
        """Read a completed native rollback proof without touching a retired handle."""
        if self._owner._thread != get_ident() or self._active:
            raise TransactionScopeError("Run rollback receipt is unavailable on this thread.")
        if not self._rollback_proven:
            raise TransactionOutcomeUnknownError("Run callback has no confirmed rollback.")


class RunStorage:
    """Logical Run owner; selected provider/pins survive, physical sessions do not.

    Every caller explicitly passes the yielded phase through its database
    operation. This owner deliberately exposes no repositories, native handle,
    implicit joining, or transaction-manager interface.
    """

    __slots__ = (
        "_provider",
        "_history",
        "_thread",
        "_phase",
        "_observing",
        "_closing",
        "_closed",
        "_prompt_observations",
    )

    def __init__(self, provider, history):
        if type(history) is not CoreHistoryAdmission or not all(
            callable(getattr(provider, name, None)) for name in ("session", "phase_session")
        ):
            raise TypeError("Run storage requires its selected provider and captured history.")
        self._provider, self._history = provider, history
        self._thread, self._phase = get_ident(), None
        self._observing = False
        self._closing = self._closed = False
        self._prompt_observations = None

    @contextmanager
    def observe_prompt(self, observations):
        """Lend one explicit prompt owner to its fresh Run storage sessions."""
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        self._require_available("prompt_observation")
        if (
            type(observations) is not PreparationObservations
            or observations.provider is not self._provider
            or observations.history != self._history
            or self._prompt_observations is not None
        ):
            raise TransactionScopeError("Run prompt observation belongs to another owner.")
        observations.require_open()
        self._prompt_observations = observations
        try:
            yield
        finally:
            self._prompt_observations = None

    def _observed_session(self, session):
        observed = self._prompt_observations
        return nullcontext() if observed is None else observed.bind_session(session)

    def _admission(self, owner, *, writer=False):
        if self._prompt_observations is not None:
            return self._prompt_observations.admission(owner, writer=writer)
        return owner.admitted_transaction() if writer else owner.admitted_read()

    def _decoded_events(self):
        observed = self._prompt_observations
        return nullcontext() if observed is None else observed.decode_events()

    def _discard_prompt_observations(self):
        if self._prompt_observations is not None:
            self._prompt_observations.discard_prompt_facts()

    @property
    def provider(self):
        return self._provider

    @property
    def history(self):
        return self._history

    def require_phase(self, phase, *, scope=_UNSET_SCOPE):
        if type(phase) is not RunStoragePhase or phase._owner is not self:
            raise TransactionScopeError("Run storage phase belongs to another owner.")
        phase.require(scope=scope)

    def _require_available(self, operation):
        if (
            self._closing
            or self._closed
            or self._thread != get_ident()
            or self._phase is not None
            or self._observing
            or type(operation) is not str
            or not operation
            or len(operation) > 80
        ):
            raise TransactionScopeError("Run storage callback is unavailable or already active.")

    def public_catalog_composition_supported(self):
        from branespace.app.runtime.storage.selection import (
            public_catalog_composition_supported,
        )

        return public_catalog_composition_supported(self._provider)

    def committed_tool_receipt(self, identity, *, approval):
        """Independently confirm an ordinary tool receipt in a fresh statement."""
        from branespace.app.runtime.storage.managed_history import has_native_phase_reader

        if (
            type(self) is not RunStorage
            or not has_native_phase_reader(self._provider)
            or any(
                getattr(method := getattr(self, name), "__func__", None) is not original
                or getattr(method, "__self__", None) is not self
                for name, original in _TOOL_RECEIPT_READERS
            )
        ):
            return NotImplemented
        self._require_available("tool_committed_receipt")
        self._observing = True
        try:
            with plugin_runtime_callback_gate(), self._decoded_events():
                result = self._provider.read_committed_tool_receipt(
                    self._history, identity, approval=approval
                )
        except BaseException:
            self._discard_prompt_observations()
            raise
        finally:
            self._observing = False
        self._require_available("tool_committed_receipt")
        return result

    def currentness_facts(self, request):
        """One closed acquisition; no fake phase or participant escapes cleanup."""
        self._require_available("model_currentness_facts")
        if (
            type(request)
            not in (FunctionToolCurrentnessRequest, FunctionToolMoveCurrentnessRequest)
            or request.history != self._history
        ):
            raise TransactionScopeError("Run observation differs from its captured history.")
        self._observing = True
        try:
            with plugin_runtime_callback_gate():
                facts = self._provider.function_tool_currentness_facts(request)
            catalogs = (
                request.public_catalogs if type(request) is FunctionToolCurrentnessRequest else ()
            )
            if (
                type(facts) is not FunctionToolCurrentnessFacts
                or type(facts.request) is not type(request)
                or facts.request != request
                or facts.request.acquisition_id != request.acquisition_id
                or facts.history != self._history
                or type(facts.public_catalogs) is not tuple
                or len(facts.public_catalogs) != len(catalogs)
                or any(
                    type(value) is not PublicSavedBindingFacts
                    or value.readiness_revision != selector.readiness_revision
                    for selector, value in zip(catalogs, facts.public_catalogs, strict=True)
                )
                or (
                    facts.context is not None
                    if request.context is None
                    else type(facts.context) is not ContextCurrentnessFacts
                    or facts.context.request != request.context
                    or facts.context.authority.request != request.context.authority
                )
            ):
                raise TransactionScopeError("Run observation differs from its exact request.")
        finally:
            self._observing = False
        self._require_available("model_currentness_facts")
        return facts

    def start_model_move(self, command, *, phase):
        """Apply fixed writes inside the caller's already admitted writer."""
        self.require_phase(phase)
        if type(command) is not FunctionToolModelStartCommand or command.history != self._history:
            raise TransactionScopeError("Model start differs from its captured history.")
        result = phase.session.apply_function_tool_model_start(command, scope=phase.scope)
        if type(result) is not FunctionToolModelStartResult or result.command is not command:
            raise TransactionScopeError("Provisional model start returned different facts.")
        return result

    def model_start_writer(self):
        """Current claim checks and fixed writes share one serialized owner."""
        return self.write("model_move_start_command")

    def inspect_model_move_receipt(self, request, *, phase):
        """Provisional facts belong to this writer, never an independent readback."""
        self.require_phase(phase)
        if type(request) is not ModelMoveReceiptRequest or request.history != self._history:
            raise TransactionScopeError("Model receipt differs from its selected Run history.")
        facts = phase.session.inspect_model_move_receipt(request, scope=phase.scope)
        self.require_phase(phase)
        if (
            type(facts) is not ModelMoveReceiptFacts
            or facts.request != request
            or tuple((kind, target) for kind, target, _ in facts.relations) != request.targets
        ):
            raise TransactionScopeError("Model receipt differs from its exact selectors.")
        return facts

    def native_intent_writer(self):
        return self.write("move.intent")

    def start_native_move(self, command, *, phase):
        self.require_phase(phase)
        if type(command) is not FunctionToolNativeStartCommand or command.history != self._history:
            raise TransactionScopeError("Native intent differs from its captured history.")
        result = phase.session.apply_function_tool_native_start(command, scope=phase.scope)
        if type(result) is not FunctionToolNativeStartResult or result.command is not command:
            raise TransactionScopeError("Provisional native intent returned different facts.")
        return result

    def terminal_commit_writer(self):
        return self.write("run_terminal_commit")

    @contextmanager
    def write(self, operation, *, tool_inputs=None):
        """One admitted writer owns every Run command and its raw facts."""
        self._require_available(operation)
        committed, completed, phase, session = False, False, None, None
        refusal = adapter = None
        try:
            with (
                plugin_runtime_callback_gate(),
                self._decoded_events(),
                self._provider.phase_session(expected_history=self._history) as owner,
            ):
                try:
                    adapter = selected_tool_phase(owner)
                    if operation in (
                        "cancellation.revoke",
                        "cancellation.close",
                        "cancellation.invalidate_file_review",
                    ):
                        select_cancellation_writer(owner)
                    if tool_inputs is not None and adapter is not None:
                        adapter.select_tool_readback(**tool_inputs)
                    with self._admission(owner, writer=True) as (session, scope, history):
                        if history != self._history:
                            raise TransactionScopeError("Run writer changed its history.")
                        phase = self._phase = RunStoragePhase(
                            self, session, scope, operation, adapter=adapter
                        )
                        try:
                            phase._validate()
                            with self._observed_session(session):
                                yield phase
                            phase._validate()
                        finally:
                            phase._active = False
                    committed = True
                except BaseException as error:
                    if (
                        operation == "tool_dispatch_marker"
                        and phase is None
                        and adapter is not None
                        and adapter.writer_admission_refused(error)
                    ):
                        refusal = error
                    if phase is not None:
                        try:
                            session.transactions.require_rolled_back(phase._scope)
                        except BaseException:
                            pass
                        else:
                            phase._rollback_proven = True
                    if refusal is None:
                        raise
            if refusal is None:
                cleanup = getattr(session, "_fact_cleanup_receipt", None)
                if cleanup is None or cleanup.confirmed is not True:
                    raise TransactionCommittedCleanupError("Committed Run cleanup is unconfirmed.")
                completed = True
            elif not adapter.closed_cleanup_confirmed:
                raise TransactionOutcomeUnknownError("Tool dispatch writer cleanup is unconfirmed.")
        except TransactionCommittedCleanupError:
            raise
        except BaseException as error:
            if refusal is not None:
                if isinstance(error, TransactionOutcomeUnknownError):
                    raise
                raise TransactionOutcomeUnknownError(
                    "Tool dispatch writer cleanup is unconfirmed."
                ) from error
            if committed:
                raise TransactionCommittedCleanupError(
                    "Committed Run cleanup is unconfirmed."
                ) from error
            raise
        finally:
            if not completed:
                self._discard_prompt_observations()
            self._phase = None
        if refusal is not None:
            raise ToolDispatchStorageBusy("Tool dispatch writer admission was busy.") from refusal

    @contextmanager
    def read(self, operation):
        self._require_available(operation)
        completed = False
        try:
            with (
                plugin_runtime_callback_gate(),
                self._decoded_events(),
                self._provider.phase_session(
                    readonly=True, expected_history=self._history
                ) as owner,
                self._admission(owner) as (session, _),
            ):
                phase = self._phase = RunStoragePhase(
                    self,
                    session,
                    None,
                    operation,
                    adapter=selected_tool_phase(owner),
                )
                try:
                    phase._validate()
                    with self._observed_session(session):
                        yield phase
                    phase._validate()
                finally:
                    phase._active = False
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise TransactionScopeError("Run read cleanup is unconfirmed.")
            completed = True
        finally:
            if not completed:
                self._discard_prompt_observations()
            self._phase = None

    def close(self):
        if self._thread != get_ident():
            raise TransactionScopeError("Run storage belongs to another thread.")
        self._closing = True
        if self._phase is not None or self._observing:
            raise TransactionScopeError("Run storage still has an active callback.")
        self._closed = True

    def __repr__(self):
        return "<private logical Run storage>"

    @contextmanager
    def _tool_revalidation_readback(self, invocation_id=None, grants=(), *, catalog=None):
        """Keep writer exclusion and all callbacks, while forbidding every write."""
        operation = "tool_revalidation"
        self._require_available(operation)
        phase = session = None
        completed = False
        try:
            with (
                plugin_runtime_callback_gate(),
                self._decoded_events(),
                self._provider.phase_session(expected_history=self._history) as owner,
            ):
                try:
                    adapter = selected_tool_phase(owner)
                    if invocation_id is None or adapter is None:
                        admission = owner.admitted_readback_transaction()
                    else:
                        hints = {}
                        if self._prompt_observations is not None:
                            runtime, profile = self._prompt_observations.preparation_cursors
                            hints = dict(runtime_hint=runtime, profile_hint=profile)
                        admission = adapter.admitted_readback_transaction(
                            invocation_id=invocation_id,
                            grants=grants,
                            catalog=catalog,
                            **hints,
                        )
                    with admission as (session, scope, history):
                        if history != self._history:
                            raise TransactionScopeError("Tool readback changed its history.")
                        phase = self._phase = RunStoragePhase(
                            self, session, scope, operation, adapter=adapter
                        )
                        try:
                            phase._validate()
                            with self._observed_session(session):
                                yield phase
                            phase._validate()
                        finally:
                            phase._active = False
                except BaseException:
                    if phase is not None:
                        try:
                            session.transactions.require_rolled_back(phase._scope)
                        except BaseException:
                            pass
                        else:
                            phase._rollback_proven = True
                    raise
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise TransactionScopeError("Tool readback cleanup is unconfirmed.")
            completed = True
        finally:
            if not completed:
                self._discard_prompt_observations()
            self._phase = None


@dataclass(frozen=True)
class FunctionToolExecutionStorage:
    provider: ConversationStorageProvider
    storage: RunStorage
    history: CoreHistoryAdmission


def open_function_tool_execution_storage(resources, prepared):
    from branespace.app.services.agents.runs.function_tools.preparation.initial_observation import (
        initial_prompt_observations,
    )
    from branespace.app.services.agents.sessions.personal.storage import (
        SELECTED_FUNCTION_TOOL_PROFILES,
    )
    from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider

    profile = prepared.profile
    provider = runtime_storage_provider(profile.home, profile.agent.generation)
    history = prepared.computer._storage_history
    admitted = (
        profile.record.document.execution_profile in SELECTED_FUNCTION_TOOL_PROFILES
        and all(
            tool.binding.payload["authentication_class"]
            in {"none", "static_bearer", "oauth_bearer"}
            for tool in profile.remote_tools
        )
        and history is not None
    )
    if not admitted:
        raise ValueError("function_tool_execution_storage_unavailable")
    storage = RunStorage(provider, history)
    resources.callback(storage.close)
    observed = initial_prompt_observations(profile, prepared.conversation_source)
    if observed is not None:
        resources.enter_context(storage.observe_prompt(observed))
    # Construction grants no access. The first real phase owns fresh admission;
    # an empty preliminary snapshot proves nothing about that later operation.
    return FunctionToolExecutionStorage(provider, storage, history)


_PUBLIC_CURRENTNESS_DISPATCH = tuple(
    (name, value)
    for name, value in vars(RunStorage).items()
    if type(value) in (FunctionType, staticmethod, classmethod, property)
)

_TOOL_RECEIPT_READERS = tuple(
    (name, getattr(RunStorage, name))
    for name in (
        "read",
        "_admission",
        "_observed_session",
        "require_phase",
        "_require_available",
        "_decoded_events",
    )
)


class _SelectedMoveObservation:
    """Read the selected run and its tool configuration for one model move."""

    __slots__ = ()

    def _acquire_configuration_facts(self, profile, runtime, observation, request):
        try:
            facts = self.storage.currentness_facts(request)
        except TransactionAdmissionBusy:
            # This acquisition returned no facts. Other Runs must still prove
            # the Profile in their own fresh read before releasing a result.
            profile._configuration.lease.discard_unstarted_observation(observation)
            raise
        except PublicCatalogCompositionUnsupported:
            if not getattr(request, "public_catalogs", ()):
                profile._configuration.lease.fail_observation(observation)
                raise
            return NotImplemented
        except BaseException:
            profile._configuration.lease.fail_observation(observation)
            raise
        profile._reconcile_configuration_observation(observation, facts.profile_changes)
        runtime.require_current()
        if (
            facts.runtime_changes.cursor != facts.profile_changes.cursor
            or facts.runtime_changes.cursor.sequence < runtime.cursor.sequence
        ):
            raise ValueError("function_tool_runtime_observation_changed")
        return facts

    def observe_move_currentness(
        self,
        live,
        *,
        role,
        move_id,
        callback_ordinal,
        delivery=False,
        expected_moves=None,
    ):
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
            SequentialMoveRole,
        )

        """Own current facts at the effect or delivery's exact callback tail."""
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolSessionUnavailable,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolAdmissionError,
        )
        from branespace.app.services.agents.tools.authority.admission_facts import (
            require_grant_facts,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _borrow_observed_runtime_sources,
        )

        profile, caller = live._profile, live._execution_facts.caller_plugin_id
        if expected_moves is not None and (
            not delivery
            or type(expected_moves) is not tuple
            or any(type(move) is not Move for move in expected_moves)
            or (expected_moves[-1].id if expected_moves else None, len(expected_moves))
            != (move_id, callback_ordinal)
        ):
            raise FunctionToolSessionUnavailable("function_tool_session_delivery_prefix_changed")
        active_plugins = {caller, live._binding.payload["model_provider_plugin_id"]}
        if {
            item.plugin_id for item in profile._manifests if item.plugin_id in active_plugins
        } != active_plugins:
            raise FunctionToolSessionUnavailable("function_tool_session_source_changed")
        authorities = tuple(
            ("model.infer", scope.schema_id, scope.digest, scope.payload_bytes)
            for scope in (live._execution_facts.model_scope, live._execution_facts.context_scope)
        ) + tuple(
            (
                capability,
                prepared.authority_scope.schema_id,
                prepared.authority_scope.digest,
                canonical_json_bytes(prepared.authority_scope.payload),
            )
            for name, capability in (
                ("image_generation", "image.generate"),
                ("web_search", "web.search"),
            )
            if (prepared := getattr(profile, name)) is not None
        )
        selectors = tuple(
            dict.fromkeys(
                ScopedPermissionGrant(caller, capability, RiskClass.HIGH, schema, digest)
                for capability, schema, digest, _ in authorities
            )
        )
        with _borrow_observed_runtime_sources(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            runtime=profile.agent.generation,
            include_source_inputs=False,
        ) as runtime:
            pure_delivery = delivery and self._remote_context is None
            for boundary in (1,) if pure_delivery else (0, 1):
                runtime.require_current()
                live._require_live_worker(allow_ready=False)
                memory_request = self._memory_request(live)
                observation = profile._capture_configuration_observation()
                try:
                    request = FunctionToolMoveCurrentnessRequest(
                        fresh_authority=True,
                        acquisition_id=str(uuid4()),
                        history=self.history,
                        job_id=live._job.id,
                        run_id=live._run.id,
                        delegation_id=live._delegation.delegation_id,
                        expected_profile=profile.record,
                        expected_turn=live._turn,
                        expected_principal=live._principal,
                        grants=tuple(
                            dict.fromkeys(
                                (
                                    *selectors,
                                    *(
                                        ()
                                        if memory_request is None
                                        else memory_request.scoped_grants
                                    ),
                                )
                            )
                        ),
                        profile_cursor=observation.cursor,
                        profile_dependencies=observation.dependency_keys,
                        runtime_cursor=self._runtime_cursor(runtime, memory_request),
                        move_id=move_id,
                        callback_ordinal=callback_ordinal,
                        move_type=(
                            role.move_type
                            if expected_moves is None
                            else expected_moves[-1].move_type
                            if expected_moves
                            else None
                        ),
                        move_states=(MoveState.COMPLETED, MoveState.FAILED)
                        if delivery
                        else (MoveState.RUNNING,),
                        settings_plugin_ids=()
                        if memory_request is None
                        else memory_request.settings_plugin_ids,
                    )
                except BaseException:
                    profile._configuration.lease.fail_observation(observation)
                    raise
                facts = self._acquire_configuration_facts(profile, runtime, observation, request)
                try:
                    rows = self.require_closed_facts(facts, request=request)
                    self._require_memory_facts(live, memory_request, facts)
                    live._require_parent_facts(facts.job, facts.run, facts.delegation)
                    if live._require_turn_claim_rows(rows) != live._turn:
                        raise ValueError("function_tool_session_turn_changed")
                    state = facts.moves[-1].state if facts.moves else None
                    if delivery and (
                        any(move.state is not MoveState.COMPLETED for move in facts.moves[:-1])
                        or state is MoveState.FAILED
                        and role is not SequentialMoveRole.MEMORY_RECALL
                    ):
                        raise ValueError("function_tool_session_delivery_prefix_changed")
                    if expected_moves is None:
                        live._require_model_move_facts(
                            facts.moves[-1],
                            facts.move_prefix,
                            move_id,
                            callback_ordinal,
                            state if delivery else MoveState.RUNNING,
                            role=role,
                        )
                    elif facts.moves != expected_moves:
                        raise ValueError("function_tool_session_delivery_prefix_changed")
                    for capability, schema, digest, payload in authorities:
                        require_grant_facts(
                            facts,
                            caller,
                            capability,
                            RiskClass.HIGH,
                            schema,
                            digest,
                            payload,
                        )
                except ValueError, FunctionToolAdmissionError:
                    raise FunctionToolSessionUnavailable(
                        "function_tool_session_binding_changed"
                    ) from None
                live._require_live_worker(allow_ready=False)
                if boundary == 0:
                    self._require_callbacks_with_runtime(
                        live, facts, (), runtime=runtime, resolve_computer=not delivery
                    )
                elif pure_delivery:
                    with runtime.namespace_observation(facts.runtime_changes) as observed:
                        self._require_participant_callbacks(
                            live,
                            facts.delegation,
                            (),
                            runtime_observation=observed,
                            resolve_computer=False,
                        )
            return facts


class _InvocationParentRows:
    def __init__(self, live, phase, *, include_memory=False):
        from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
            invocation_memory_selectors,
        )

        self.live, self.phase, self.storage, self.selected = (
            live,
            phase,
            live._storage,
            live._selected,
        )
        self.session, self.scope, self.transactions = (
            phase.session,
            phase.scope,
            phase.session.transactions,
        )
        self.history, self.thread, self.closed, self.reading = (
            self.storage.history,
            get_ident(),
            False,
            False,
        )
        self.revision, self.facts, self.reader = None, None, None
        self.turn, self.binding, self.profile = live._turn, live._binding, live._profile
        self.execution_profile = self.selected._execution_profile
        memory = live._memory.currentness if include_memory and live._memory is not None else None
        self.request = FunctionToolInvocationCurrentnessRequest(
            self.history,
            live._job.id,
            live._run.id,
            live._delegation.delegation_id,
            self.turn.turn_id,
            self.turn.conversation_id,
            self.turn.accepted_event_sequence,
            self.turn.execution_profile,
            memory_authority=invocation_memory_selectors(memory),
        )
        self.require_current()
        self.checkpoint = self.transactions.phase_checkpoint(self.scope)

    def require_current(self):
        if (
            self.closed
            or get_ident() != self.thread
            or self.live._storage is not self.storage
            or self.live._selected is not self.selected
            or self.live._turn is not self.turn
            or self.live._binding is not self.binding
            or self.live._profile is not self.profile
            or self.storage.history != self.history
            or self.selected.history != self.history
            or self.selected.storage is not self.storage
            or self.selected._execution_profile != self.execution_profile
            or self.phase.session is not self.session
            or self.phase.scope is not self.scope
            or self.session.transactions is not self.transactions
        ):
            raise TransactionScopeError("Invocation facts changed their original host owner.")
        self.storage.require_phase(self.phase, scope=self.scope)
        self.live._check()
        if (self.live._job.id, self.live._run.id, self.live._delegation.delegation_id) != (
            self.request.job_id,
            self.request.run_id,
            self.request.delegation_id,
        ):
            raise TransactionScopeError("Invocation facts changed their original selectors.")

    def require_native(self):
        from branespace.app.services.agents.tools.execution.model_claim_inputs import (
            current_claim_inputs,
        )

        claim = current_claim_inputs(self.phase)
        if claim is not None and claim.rows is self:
            return
        self.require_current()
        self.transactions.require_phase_unchanged(self.scope, self.checkpoint)

    def read(self):
        self.require_current()
        if self.reading:
            raise TransactionScopeError("Invocation facts cannot reenter their acquisition.")
        self.reading = True
        try:
            reader = self.session.read_function_tool_invocation_currentness
            if self.facts is None:
                facts = reader(self.request, scope=self.scope, checkpoint=self.checkpoint)
            else:
                if reader != self.reader:
                    raise TransactionScopeError(
                        "Invocation facts reader changed during its interval."
                    )
                self.require_native()
                self.session.require_participants(self.scope)
                facts = detached_value(self.facts)
            self.require_current()
            self.require_facts(facts)
            if self.revision is not None and facts.revision != self.revision:
                raise TransactionScopeError("Invocation facts changed their storage revision.")
            if self.revision is None:
                self.revision = replace(facts.revision, identity=replace(facts.revision.identity))
                self.facts, self.reader = detached_value(facts), reader
            return facts
        finally:
            self.reading = False

    def require_facts(self, facts):
        _require_private_invocation_facts(facts, self.request, self.execution_profile)
        if facts.turn.turn.attachments:
            raise ValueError("function_tool_invocation_facts_invalid")

    def close(self):
        self.closed, self.revision, self.facts, self.reader = True, None, None, None


def _require_private_invocation_facts(facts, request, execution_profile):
    if (
        type(facts) is not FunctionToolInvocationCurrentnessFacts
        or facts.request != request
        or facts.history != request.history
        or facts.identity is None
        or facts.turn is None
        or facts.private_turn != facts.turn.turn
        or facts.conversation_ownership is None
    ):
        raise ValueError("function_tool_invocation_facts_invalid")
    facts.__post_init__()
    ownership, identity, turn = facts.conversation_ownership, facts.identity, facts.turn.turn
    if turn.execution_profile != execution_profile:
        raise ValueError("function_tool_invocation_profile_changed")
    if (
        turn.turn_id,
        turn.conversation_id,
        turn.accepted_event_sequence,
        turn.execution_profile,
    ) != (
        request.turn_id,
        request.conversation_id,
        request.accepted_event_sequence,
        request.execution_profile,
    ):
        raise ValueError("function_tool_invocation_turn_changed")
    if (ownership.resource_id, ownership.principal_id, ownership.private_space_id) != (
        turn.conversation_id,
        identity.principal_id,
        identity.private_space_id,
    ):
        raise ValueError("function_tool_invocation_private_scope_changed")
