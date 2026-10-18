from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.personal.storage import (
    select_personal_execution_storage,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.feedback import FEEDBACK_SET_EVENT_TYPE
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionError

# Disposable presentation invalidation. Provider interpretation remains in
# plugins; this cursor contains no transcript, identities, or assessment values.
AGENT_SESSION_CORPUS_REVISION_EVENT_TYPES = (
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
)
SPATIAL_SEMANTIC_PROVIDER_REVISION_EVENT_TYPES = (
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    # A failed activation is the canonical deactivation fact in the current
    # lifecycle projection and therefore changes provider availability.
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
)


def read_agent_session_corpus_revision(*, app_home: Path, storage_provider=None) -> int:
    return read_agent_session_corpus_revision_details(
        app_home=app_home, storage_provider=storage_provider
    )[0]


def read_agent_session_corpus_revision_details(
    *, app_home: Path, storage_provider=None
) -> tuple[int, int]:
    """Read overall and non-feedback invalidation watermarks coherently."""
    try:
        provider = select_personal_execution_storage(app_home, storage_provider).provider
        with provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(session.admitted_history)
            session.ownership.require_private_scope(require_personal_scope(session))
            return agent_session_corpus_revision_details(session.conversations)
    except (
        EventReadError,
        OSError,
        CoreStorageUnavailable,
        ConversationStorageError,
        TransactionError,
        ResourceAuthorityError,
    ) as exc:
        raise AgentSessionUnavailable("Agent session corpus revision is unavailable.") from exc


def agent_session_corpus_revision_details(conversations) -> tuple[int, int]:
    """Use the caller's captured metadata participant and snapshot."""
    return conversations.corpus_revision_watermarks(
        event_types=(
            *AGENT_SESSION_CORPUS_REVISION_EVENT_TYPES,
            *SPATIAL_SEMANTIC_PROVIDER_REVISION_EVENT_TYPES,
        ),
        feedback_event_type=FEEDBACK_SET_EVENT_TYPE,
        projection_job_type="relevance.projection.host_local.v1",
    )
