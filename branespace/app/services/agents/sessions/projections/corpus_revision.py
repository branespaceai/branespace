from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_EVENT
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
from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_EVENT
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_ENABLED_EVENT_TYPE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.substrate.feedback import FEEDBACK_SET_EVENT_TYPE
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    TOOL_PROPOSAL_REJECTED_EVENT,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionError

# Disposable presentation invalidation. Provider interpretation remains in
# plugins; this cursor contains no transcript, identities, or assessment values.
AGENT_SESSION_CORPUS_REVISION_EVENT_TYPES = (
    INPUT_EVENT,
    PLUGIN_VIEW_RESULT_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    TOOL_PROPOSAL_REJECTED_EVENT,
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
    *, app_home: Path, storage_provider=None, expected_history=None
) -> tuple[int, int]:
    """Read overall and non-feedback invalidation watermarks coherently."""
    try:
        with ExitStack() as resources:
            provider = resources.enter_context(
                conversation_storage_scope(app_home, storage_provider)
            )
            if expected_history is None:
                session = resources.enter_context(provider.session(readonly=True))
                resources.enter_context(session.read_snapshot())
            else:
                owner = resources.enter_context(
                    provider.phase_session(readonly=True, expected_history=expected_history)
                )
                session, _ = resources.enter_context(owner.admitted_read())
            session.history.require_current(session.admitted_history)
            session.ownership.require_private_scope(require_personal_scope(session))
            result = agent_session_corpus_revision_details(session.conversations)
        if expected_history is not None:
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is not None and cleanup.confirmed is not True:
                raise ConversationStorageError("Corpus revision read cleanup is unconfirmed.")
        return result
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


class AgentSessionCorpusRevisionWait:
    """Request-local committed-change hint; never a disclosure or authority cache.

    Capture the selected owner's pulse before reading the watermark. Local
    commits and the shared reconciliation advance it without request-local
    storage polling. A changed hint still requires an authorized watermark read.
    """

    def __init__(self, provider):
        self._changes = provider.local_changes if hasattr(type(provider), "local_changes") else None
        self._closed = False
        if self._changes is not None:
            self._cursor = self._changes.sequence
            self._reader = None
            return
        try:
            self._reader = provider.preparation_reader()
        except (
            OSError,
            CoreStorageUnavailable,
            ConversationStorageError,
            ProfilePreparationChangesUnavailable,
            TransactionError,
            ValueError,
        ) as exc:
            raise AgentSessionUnavailable("Agent session corpus revision is unavailable.") from exc
        self._cursor = None
        self._closed = False
        self._cursor = self._observe()

    def _observe(self):
        try:
            if self._closed:
                raise ValueError("Corpus revision wait is closed.")
            # Supplying a preparation cursor asks that owner to reject runtime
            # lifecycle changes. Here those changes must wake the fresh reader;
            # each independent pulse still checks the provider's captured pins.
            observation = self._reader.observe_current()
            cursor = getattr(observation, "cursor", None)
            if type(cursor) is not ProfilePreparationChangeCursor:
                raise ValueError("Corpus revision observation is invalid.")
            if self._cursor is not None and (
                (cursor.store_id, cursor.history_id)
                != (self._cursor.store_id, self._cursor.history_id)
                or cursor.sequence < self._cursor.sequence
                or cursor.sequence == self._cursor.sequence
                and cursor != self._cursor
            ):
                raise ValueError("Corpus revision observation changed history.")
            return cursor
        except (
            OSError,
            CoreStorageUnavailable,
            ConversationStorageError,
            ProfilePreparationChangesUnavailable,
            TransactionError,
            ValueError,
        ) as exc:
            self.close()
            raise AgentSessionUnavailable("Agent session corpus revision is unavailable.") from exc

    def changed(self) -> bool:
        if self._closed:
            raise AgentSessionUnavailable("Agent session corpus revision is unavailable.")
        cursor = self._observe() if self._changes is None else self._changes.sequence
        changed = cursor != self._cursor
        self._cursor = cursor
        return changed

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._reader is not None:
                self._reader.close()
