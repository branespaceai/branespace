"""Retained personal execution composition and exact transaction participants.

The legacy allowance belongs to the host's admitted selection. A partial test
provider cannot grant it, and omission of a provider does not imply SQLite.
"""

from contextlib import contextmanager
from dataclasses import dataclass

from branespace.app.runtime.storage.selection import (
    FULL_CORE_PROFILE,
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
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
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
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.branes.service import BraneRegistryService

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
_LEGACY_PERSONAL_PROFILES = tuple(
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

    @property
    def allowed_profiles(self):
        return _LEGACY_PERSONAL_PROFILES if self._legacy_allowed else SELECTED_SINGLE_MOVE_PROFILES

    @property
    def view_profiles(self):
        # Read/cancel admission never lets the background single-Move owner
        # claim a turn belonging to the foreground function-tool owner.
        return _LEGACY_PERSONAL_PROFILES if self._legacy_allowed else SELECTED_TURN_VIEW_PROFILES

    def require_legacy(self):
        if not self._legacy_allowed:
            raise AgentSessionUnavailable(
                "The selected storage composition does not support this personal intake profile."
            )


def select_personal_execution_storage(home, storage_provider=None):
    if storage_provider is not None:
        return PersonalExecutionStorage(storage_provider)
    selected = select_core_storage(home)
    legacy = selected.binding.profile == FULL_CORE_PROFILE
    return PersonalExecutionStorage(
        selected.conversation_storage(), legacy, selected.native_statistics_repository()
    )


class PersonalTurnAccess:
    """Bind existing turn-phase method shapes to an exact personal authority.

    The native participant still checks the canonical local binding, owner,
    profile and scope on every operation; this only supplies explicit arguments.
    """

    def __init__(self, store, principal_scope, allowed_profiles, scope):
        self._store = store
        self._arguments = {
            "principal_scope": principal_scope,
            "allowed_profiles": allowed_profiles,
            "scope": scope,
        }

    def get(self, turn_id):
        return self._store.get(turn_id, **self._arguments)

    def require(self, turn_id):
        return self._store.require_personal_turn(turn_id, **self._arguments)

    def next_queued(self):
        return self._store.next_queued(**self._arguments)

    def list_running(self, *, limit=100):
        return self._store.list_running(limit=limit, **self._arguments)

    def first_appearance_attachment_versions(self, record):
        return self._store.first_appearance_attachment_versions(record, **self._arguments)

    def insert_queued(self, record, *, attachment_relation_ids=()):
        return self._store.insert_queued(
            record, attachment_relation_ids=attachment_relation_ids, **self._arguments
        )

    def mark_running(self, **kwargs):
        return self._store.mark_running(**kwargs, **self._arguments)

    def mark_cancellation_requested(self, **kwargs):
        return self._store.mark_cancellation_requested(**kwargs, **self._arguments)

    def mark_cancelled(self, **kwargs):
        return self._store.mark_cancelled(**kwargs, **self._arguments)

    def mark_terminal(self, **kwargs):
        return self._store.mark_terminal(**kwargs, **self._arguments)

    def history_before(self, **kwargs):
        return self._store.history_before(**kwargs, **self._arguments)

    def list_for_conversation(self, **kwargs):
        return self._store.list_for_conversation(**kwargs, **self._arguments)


@dataclass(frozen=True, slots=True)
class PersonalTurnSession:
    session: object
    scope: object
    principal_scope: object
    turns: PersonalTurnAccess
    registry: BraneRegistryService


@contextmanager
def personal_turn_session(execution, *, readonly=False, profiles=None):
    from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
        require_personal_scope,
    )

    committed = False
    try:
        with execution.provider.session(readonly=readonly) as session:
            owner = session.read_snapshot() if readonly else session.transaction()
            with owner as scope:
                principal_scope = require_personal_scope(session)
                turns = PersonalTurnAccess(
                    session.personal_turns,
                    principal_scope,
                    execution.allowed_profiles if profiles is None else profiles,
                    None if readonly else scope,
                )
                yield PersonalTurnSession(
                    session,
                    scope,
                    principal_scope,
                    turns,
                    BraneRegistryService(
                        branes=session.branes,
                        relations=session.relations,
                        events=session.events,
                        transactions=session.transactions,
                    ),
                )
            committed = not readonly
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
