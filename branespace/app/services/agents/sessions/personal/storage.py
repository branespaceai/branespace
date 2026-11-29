"""Retained personal execution composition and exact transaction participants.

The legacy allowance belongs to the host's admitted selection. A partial test
provider cannot grant it, and omission of a provider does not imply SQLite.
"""

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field, replace

from branespace.app.runtime.storage.selection import (
    FULL_CORE_PROFILE,
    SelectedCoreStorage,
    close_selected_storage,
    select_cancellation_writer,
    select_core_storage,
)
from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
)
from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.branes import BraneCommands
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    atomic_write_command,
)

SELECTED_SINGLE_MOVE_PROFILES = (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
)
SELECTED_FUNCTION_TOOL_PROFILES = (
    FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES = (
    *SELECTED_FUNCTION_TOOL_PROFILES,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
)
SELECTED_TURN_VIEW_PROFILES = (*SELECTED_SINGLE_MOVE_PROFILES, *SELECTED_FUNCTION_TOOL_PROFILES)
RECORDED_PERSONAL_TURN_PROFILES = tuple(
    dict.fromkeys(
        (
            *AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            *AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
        )
    )
)


@dataclass(frozen=True, slots=True)
class PersonalExecutionStorage:
    provider: ConversationStorageProvider
    _legacy_allowed: bool = False
    statistics: object | None = None
    _owned_storage: SelectedCoreStorage | None = field(default=None, repr=False, compare=False)
    expected_history: CoreHistoryAdmission | None = field(default=None, kw_only=True)

    def close(self):
        if self._owned_storage is not None:
            self._owned_storage.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if self._owned_storage is not None:
            close_selected_storage(self._owned_storage, error=error)

    @property
    def allowed_profiles(self):
        return (
            RECORDED_PERSONAL_TURN_PROFILES
            if self._legacy_allowed
            else SELECTED_SINGLE_MOVE_PROFILES
        )

    @property
    def view_profiles(self):
        # Read/cancel admission never lets the background single-Move owner
        # claim a turn belonging to the foreground function-tool owner.
        return (
            RECORDED_PERSONAL_TURN_PROFILES if self._legacy_allowed else SELECTED_TURN_VIEW_PROFILES
        )

    def require_legacy(self):
        if not self._legacy_allowed:
            raise AgentSessionUnavailable(
                "The selected storage composition does not support this personal intake profile."
            )


def select_personal_execution_storage(home, storage_provider=None):
    if storage_provider is not None:
        return PersonalExecutionStorage(storage_provider)
    selected = select_core_storage(home)
    try:
        return replace(personal_execution_storage_from_selection(selected), _owned_storage=selected)
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise


def personal_execution_storage_from_selection(selected: SelectedCoreStorage):
    """Borrow all facets and profile admission from the caller's selected owner."""
    if type(selected) is not SelectedCoreStorage:
        raise CoreStorageUnavailable("Selected personal execution storage is unavailable.")
    legacy = selected.binding.profile == FULL_CORE_PROFILE
    provider = selected.conversation_storage()
    with provider.session(readonly=True) as session, session.read_snapshot():
        history = session.require_observed_history(session.admitted_history)
    return PersonalExecutionStorage(
        provider, legacy, selected.native_statistics_repository(), expected_history=history
    )


@dataclass(slots=True)
class QueuedAnswerInput:
    """The scheduler supplies only a locator. The answer writer fills in its actual receipt."""

    locator: tuple[str, int] | None
    settled: PendingInput | None = None

    def selected_input_id(self):
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnValidationError,
            validate_uuid,
        )

        if type(self.locator) is tuple and len(self.locator) == 2 and type(self.locator[1]) is int:
            try:
                return validate_uuid("input_id", self.locator[0])
            except AgentSessionTurnValidationError:
                pass
        return None


class PersonalTurnAccess:
    """Bind existing turn-phase method shapes to an exact personal authority.

    The native participant still checks the canonical local binding, owner,
    profile and scope on every operation; this only supplies explicit arguments.
    """

    def __init__(self, store, principal_scope, allowed_profiles, scope):
        self._store = store
        self.queued_answer = None
        self._arguments = {
            "principal_scope": principal_scope,
            "allowed_profiles": allowed_profiles,
            "scope": scope,
        }

    def get(self, turn_id):
        return self._store.get(turn_id, **self._arguments)

    def inspect_local(self, turn_id):
        if getattr(type(self._store), "inspect_local", None) is None:
            return NotImplemented
        return self._store.inspect_local(turn_id, **self._arguments)

    def get_many(self, turn_ids, *, conversation_id):
        return tuple(
            record
            for offset in range(0, len(turn_ids), 101)
            for record in self._store.get_many(
                turn_ids[offset : offset + 101],
                conversation_id=conversation_id,
                **self._arguments,
            )
        )

    def require(self, turn_id):
        return self._store.require_personal_turn(turn_id, **self._arguments)

    def next_queued(self):
        return self._store.next_queued(**self._arguments)

    def queued_for_claim(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalTurnStore

        select = getattr(type(self._store), "queued_for_claim", None)
        if (
            not callable(select)
            or select is PersonalTurnStore.queued_for_claim
            or "next_queued" in getattr(self._store, "__dict__", {})
        ):
            candidate = self.next_queued()
            return candidate, candidate is not None
        return select(self._store, **self._arguments)

    def list_running(self, *, limit=100):
        return self._store.list_running(limit=limit, **self._arguments)

    def first_appearance_attachment_versions(self, record):
        return self._store.first_appearance_attachment_versions(record, **self._arguments)

    def insert_queued(self, record, *, attachment_relation_ids=()):
        return self._store.insert_queued(
            record, attachment_relation_ids=attachment_relation_ids, **self._arguments
        )

    def append_queued_acceptance(self, *, scope, events, fields, values):
        self._require_writer(scope)
        append = getattr(type(self._store), "append_queued_acceptance", None)
        if not callable(append):
            return NotImplemented
        return append(self._store, events, fields, values, **self._arguments)

    def append_transition(self, *, scope, events, previous, fields, timestamp, reason=None):
        self._require_writer(scope)
        write = getattr(type(self._store), "append_transition", None)
        if write is None:
            return NotImplemented
        return write(
            self._store, events, previous, fields, timestamp, reason=reason, **self._arguments
        )

    def publish_reserved_queued_turn(
        self, *, scope, registry, content_store, events, message, fields, **transition
    ):
        self._require_writer(scope)
        publish = getattr(type(self._store), "publish_reserved_queued_turn", None)
        if publish is None or publish is not getattr(
            self._store.publish_turn_message, "__func__", None
        ):
            return NotImplemented
        return publish(
            self._store,
            registry,
            content_store,
            events,
            message,
            fields,
            **transition,
            **self._arguments,
        )

    def publish_turn_message(
        self, *, scope, registry, content_store, events, message, fields, **transition
    ):
        self._require_writer(scope)
        publish = getattr(type(self._store), "publish_turn_message", None)
        if publish is None:
            return NotImplemented
        queued = self.queued_answer
        answer = getattr(type(self._store), "publish_queued_turn_answer", None)
        if queued is not None and answer is publish and transition.get("previous") is not None:
            result = answer(
                self._store,
                registry,
                content_store,
                events,
                message,
                fields,
                queued_answer_input=queued.locator,
                discover_queued_answer=queued.locator is None,
                **transition,
                **self._arguments,
            )
            if type(result) is tuple:
                turn, item = result
                if (
                    type(item) is not PendingInput
                    or item.mode != "queue"
                    or item.state != "completed"
                    or queued.locator is not None
                    and (item.input_id, item.revision - 1) != queued.locator
                    or (item.session_id, item.turn_id) != (turn.conversation_id, turn.turn_id)
                ):
                    raise ConversationStorageError("Queue settlement differs from its answer.")
                queued.settled = item
                return turn
            return result
        return publish(
            self._store,
            registry,
            content_store,
            events,
            message,
            fields,
            **transition,
            **self._arguments,
        )

    def publish_constructed_turn_message(self, **publication):
        method = getattr(type(self._store), "publish_constructed_turn_message", None)
        if method is None or method is not getattr(
            self._store.publish_turn_message, "__func__", None
        ):
            return NotImplemented
        return self.publish_turn_message(**publication)

    def mark_running(self, **kwargs):
        return self._store.mark_running(**kwargs, **self._arguments)

    def mark_cancellation_requested(self, **kwargs):
        return self._store.mark_cancellation_requested(**kwargs, **self._arguments)

    def _require_writer(self, scope):
        if scope is not None and scope is not self._arguments["scope"]:
            raise ConversationStorageError("Turn settlement belongs to another writer.")

    def mark_cancelled(self, *, scope=None, **kwargs):
        self._require_writer(scope)
        return self._store.mark_cancelled(**kwargs, **self._arguments)

    def mark_terminal(self, *, scope=None, **kwargs):
        self._require_writer(scope)
        return self._store.mark_terminal(**kwargs, **self._arguments)

    def history_before(self, **kwargs):
        return self._store.history_before(**kwargs, **self._arguments)

    def complete_history_before(self, **kwargs):
        read = getattr(type(self._store), "complete_history_before", None)
        return NotImplemented if read is None else read(self._store, **kwargs, **self._arguments)

    def list_for_conversation(self, **kwargs):
        return self._store.list_for_conversation(**kwargs, **self._arguments)


@dataclass(frozen=True, slots=True)
class PersonalTurnSession:
    session: object
    scope: object
    principal_scope: object
    turns: PersonalTurnAccess
    registry: BraneCommands


@contextmanager
def personal_turn_session(
    execution,
    *,
    readonly=False,
    profiles=None,
    wait_for_locks=True,
    admitted_writer=True,
    cancellation=False,
    atomic=False,
    observations=None,
    reservation_time=None,
    private_read=None,
    worker_read=False,
):
    from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
        require_personal_scope,
    )

    committed = False
    try:
        with ExitStack() as stack:
            # Keep bounded FIFO transport admission even for background polls.
            # Only database writer exclusion may defer before the body: skipping
            # the transport queue can starve pending work under sustained reads.
            admitted_read = readonly and execution.expected_history is not None
            admitted_write = (
                not readonly
                and not cancellation
                and admitted_writer
                and execution.expected_history is not None
            )
            if admitted_read or admitted_write:
                owner = stack.enter_context(
                    execution.provider.phase_session(
                        readonly=readonly,
                        expected_history=execution.expected_history,
                        wait_for_locks=True,
                    )
                )
                if (
                    worker_read
                    and (worker := getattr(type(owner), "select_worker_candidates", None))
                    is not None
                ):
                    worker(owner)
                select = getattr(type(owner), "select_private_conversation", None)
                if select is not None and private_read is not None:
                    select(owner, private_read)
                from branespace.app.services.agents.tools.preparation.observations import (
                    PreparationObservations,
                )

                if (
                    wait_for_locks
                    and type(observations) is PreparationObservations
                    and observations.provider is execution.provider
                    and observations.history == execution.expected_history
                ):
                    if reservation_time is None:
                        boundary = observations.admission(owner, writer=not readonly)
                    else:
                        boundary = observations.admission(
                            owner, writer=not readonly, reservation_time=reservation_time
                        )
                elif reservation_time is not None and admitted_write and wait_for_locks:
                    from branespace.app.runtime.storage.selection import preparation_admission

                    boundary = preparation_admission(
                        execution.provider,
                        owner,
                        writer=True,
                        runtime_hint=None,
                        reservation_time=reservation_time,
                    )
                else:
                    boundary = (
                        owner.admitted_read()
                        if readonly
                        else owner.admitted_transaction(defer_unstarted=not wait_for_locks)
                    )
            else:
                session = stack.enter_context(execution.provider.session(readonly=readonly))
                if cancellation:
                    select_cancellation_writer(session)
                boundary = (
                    session.read_snapshot()
                    if readonly
                    else session.transaction()
                    if wait_for_locks
                    else session.admission_transaction()
                )
            with boundary as acquired:
                if admitted_read:
                    session, _ = acquired
                    scope = None
                elif admitted_write:
                    session, scope, _ = acquired
                else:
                    scope = acquired
                principal_scope = require_personal_scope(session)
                turns = PersonalTurnAccess(
                    session.personal_turns,
                    principal_scope,
                    execution.allowed_profiles if profiles is None else profiles,
                    None if readonly else scope,
                )
                with (
                    atomic_write_command(session.transactions, scope)
                    if atomic and not readonly
                    else nullcontext()
                ):
                    yield PersonalTurnSession(
                        session,
                        scope,
                        principal_scope,
                        turns,
                        session.brane_commands,
                    )
            committed = not readonly
        if admitted_read or admitted_write:
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise ConversationStorageError("Personal read cleanup is unconfirmed.")
    except TransactionOutcomeUnknownError:
        raise
    except Exception:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Personal turn acknowledgement is unavailable."
            ) from None
        raise


@contextmanager
def personal_operation(message):
    try:
        yield
    except TransactionCommittedCleanupError as exc:
        raise AgentSessionOutcomeUnknown(
            message + " Committed result cleanup is unconfirmed."
        ) from exc
    except TransactionOutcomeUnknownError:
        raise AgentSessionOutcomeUnknown(message + " Outcome is unknown.") from None
    except AgentSessionError:
        raise
    except (
        ConversationStorageError,
        RoutingAttemptConflict,
        CoreStorageUnavailable,
        ResourceAuthorityError,
        MessageGraphWriteError,
        ValueError,
        *_SESSION_OPERATION_ERRORS,
    ):
        raise AgentSessionUnavailable(message) from None
