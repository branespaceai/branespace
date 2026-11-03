"""Launch composition from the mounted generation's captured Core provider."""

from contextlib import contextmanager
from dataclasses import dataclass
from threading import get_ident

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
)
from branespace.kernel.ports.models.currentness import ContextCurrentnessFacts
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.currentness import (
    FunctionToolCurrentnessFacts,
    FunctionToolCurrentnessRequest,
    FunctionToolNativeCurrentnessRequest,
    ModelMoveReceiptFacts,
    ModelMoveReceiptRequest,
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


class RunStoragePhase:
    """One explicit coherent callback, never an authority transferable by a seal."""

    __slots__ = ("_owner", "_session", "_scope", "_active", "_rollback_proven", "operation")

    def __init__(self, owner, session, scope, operation):
        self._owner, self._session, self._scope = owner, session, scope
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

    def _require_admitted_writer(self):
        """Bind this wrapper locally; its native transaction owns admission."""
        self.require()
        if self._scope is None:
            raise TransactionScopeError("Run writer has no transaction scope.")
        if self._session.admitted_history != self._owner.history:
            raise CoreStorageUnavailable("Run writer differs from its captured history.")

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

    __slots__ = ("_provider", "_history", "_thread", "_phase", "_observing", "_closing", "_closed")

    def __init__(self, provider, history):
        if type(history) is not CoreHistoryAdmission or not all(
            callable(getattr(provider, name, None)) for name in ("session", "phase_session")
        ):
            raise TypeError("Run storage requires its selected provider and captured history.")
        self._provider, self._history = provider, history
        self._thread, self._phase = get_ident(), None
        self._observing = False
        self._closing = self._closed = False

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

    def currentness_facts(self, request):
        """One closed acquisition; no fake phase or participant escapes cleanup."""
        self._require_available("model_currentness_facts")
        if (
            type(request) not in (FunctionToolCurrentnessRequest, FunctionToolNativeCurrentnessRequest)
            or request.history != self._history
        ):
            raise TransactionScopeError("Run observation differs from its captured history.")
        self._observing = True
        try:
            with plugin_runtime_callback_gate():
                facts = self._provider.function_tool_currentness_facts(request)
            if (
                type(facts) is not FunctionToolCurrentnessFacts
                or type(facts.request) is not type(request)
                or facts.request != request
                or facts.request.acquisition_id != request.acquisition_id
                or facts.history != self._history
                or (
                    facts.context is not None if request.context is None else
                    type(facts.context) is not ContextCurrentnessFacts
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
        if (
            type(result) is not FunctionToolModelStartResult
            or result.command is not command
        ):
            raise TransactionScopeError("Provisional model start returned different facts.")
        return result

    def model_move_receipt(self, request):
        self._require_available("model_move_receipt")
        if type(request) is not ModelMoveReceiptRequest or request.history != self._history:
            raise TransactionScopeError("Model receipt differs from its selected Run history.")
        self._observing = True
        try:
            with plugin_runtime_callback_gate():
                facts = self._provider.model_move_receipt(request)
            if (type(facts) is not ModelMoveReceiptFacts or facts.request != request
                    or tuple((kind, target) for kind, target, _ in facts.relations) != request.targets):
                raise TransactionScopeError("Model receipt differs from its exact selectors.")
        finally:
            self._observing = False
        self._require_available("model_move_receipt")
        return facts

    def model_start_writer(self):
        """Current claim checks and fixed writes share one serialized owner."""
        return self._admitted_writer("model_move_start_command")

    def native_intent_writer(self):
        return self._admitted_writer("move.intent")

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

    def _admitted_terminal_commit_writer(self):
        return self._admitted_writer("run_terminal_commit")

    def terminal_readback_writer(self):
        """Retain the original writer exclusion until the candidate is proven."""
        return self.write("run_terminal_readback")

    def _admitted_terminal_readback_writer(self):
        return self._admitted_writer("run_terminal_readback")

    @contextmanager
    def _admitted_writer(self, operation):
        self._require_available(operation)
        committed, phase, session = False, None, None
        try:
            with (
                plugin_runtime_callback_gate(),
                self._provider.phase_session(expected_history=self._history) as owner,
            ):
                try:
                    boundary = (
                        owner.admitted_readback_transaction()
                        if operation == "run_terminal_readback"
                        else owner.admitted_transaction()
                    )
                    with boundary as (session, scope, history):
                        if history != self._history:
                            raise TransactionScopeError("Run writer changed its history.")
                        phase = self._phase = RunStoragePhase(self, session, scope, operation)
                        try:
                            phase._validate()
                            yield phase
                            phase._validate()
                        finally:
                            phase._active = False
                    committed = True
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
            if cleanup is None or cleanup.confirmed is not True:
                raise TransactionCommittedCleanupError("Committed Run cleanup is unconfirmed.")
        except TransactionCommittedCleanupError:
            raise
        except BaseException as error:
            if committed:
                raise TransactionCommittedCleanupError("Committed Run cleanup is unconfirmed.") from error
            raise
        finally:
            self._phase = None

    @contextmanager
    def read(self, operation):
        self._require_available(operation)
        try:
            with (
                plugin_runtime_callback_gate(),
                self._provider.phase_session(
                    readonly=True, expected_history=self._history
                ) as owner,
                owner.admitted_read() as (session, _),
            ):
                phase = self._phase = RunStoragePhase(self, session, None, operation)
                try:
                    phase._validate()
                    yield phase
                    phase._validate()
                finally:
                    phase._active = False
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise TransactionScopeError("Run read cleanup is unconfirmed.")
        finally:
            self._phase = None

    @contextmanager
    def write(self, operation):
        self._require_available(operation)
        committed, session, phase = False, None, None
        try:
            with (
                plugin_runtime_callback_gate(),
                self._provider.phase_session(expected_history=self._history) as owner,
            ):
                try:
                    with owner.transaction() as (session, scope):
                        phase = self._phase = RunStoragePhase(self, session, scope, operation)
                        try:
                            phase._require_admitted_writer()
                            yield phase
                            phase._require_admitted_writer()
                        finally:
                            phase._active = False
                    committed = True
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
                raise TransactionOutcomeUnknownError("Committed Run cleanup is unconfirmed.")
        except TransactionOutcomeUnknownError:
            raise
        except BaseException as error:
            if committed:
                raise TransactionOutcomeUnknownError("Committed Run owner is uncertain.") from error
            raise
        finally:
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
    def _tool_revalidation_readback(self):
        """Keep writer exclusion and all callbacks, while forbidding every write."""
        operation = "tool_revalidation"
        self._require_available(operation)
        phase = session = None
        try:
            with (
                plugin_runtime_callback_gate(),
                self._provider.phase_session(expected_history=self._history) as owner,
            ):
                try:
                    with owner.admitted_readback_transaction() as (session, scope, history):
                        if history != self._history:
                            raise TransactionScopeError("Tool readback changed its history.")
                        phase = self._phase = RunStoragePhase(self, session, scope, operation)
                        try:
                            phase._validate()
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
        finally:
            self._phase = None


@dataclass(frozen=True)
class FunctionToolExecutionStorage:
    provider: ConversationStorageProvider
    storage: RunStorage
    history: CoreHistoryAdmission


def open_function_tool_execution_storage(resources, prepared):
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
    # Construction grants no access. The first real phase owns fresh admission;
    # an empty preliminary snapshot proves nothing about that later operation.
    return FunctionToolExecutionStorage(provider, storage, history)
