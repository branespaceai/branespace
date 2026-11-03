"""Local user assessment commands composed over canonical Core persistence."""

from contextlib import contextmanager
from pathlib import Path

from branespace.app.services.relevance.sources.storage import (
    RelevanceSourceStorage,
    relevance_source_storage,
    require_relevance_storage_provider,
)
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_SOURCE as TOOL_RESULT_AUTHORITY,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_AUTHORITY_ID
from branespace.kernel.domain.substrate.feedback import FeedbackCommand
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.feedback import FeedbackUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.feedback import FeedbackConflict, FeedbackService


class LocalFeedbackCommands:
    def __init__(self, app_home: Path, *, storage_provider, expected_history=None) -> None:
        self._home = app_home
        self._provider = require_relevance_storage_provider(storage_provider)
        self._history = expected_history
        with self._storage(readonly=True) as owner:
            self._history = owner.history

    @contextmanager
    def _storage(self, *, readonly=False):
        try:
            if readonly and self._history is not None:
                with (
                    self._provider.phase_session(
                        readonly=True, expected_history=self._history
                    ) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    yield RelevanceSourceStorage(
                        session=session, expected_history=self._history, existing_snapshot=True
                    )
                cleanup = getattr(session, "_fact_cleanup_receipt", None)
                if cleanup is not None and cleanup.confirmed is not True:
                    raise FeedbackUnavailable("Personal feedback read cleanup is unconfirmed.")
                return
            with relevance_source_storage(
                provider=self._provider,
                readonly=readonly,
                expected_history=self._history,
            ) as owner:
                yield owner
        except (
            CoreStorageUnavailable,
            ConversationStorageError,
            TransactionError,
        ):
            raise FeedbackUnavailable("Personal feedback is unavailable.") from None

    @staticmethod
    def _require_context(owner, command):
        if command.actor_id != "local.node.operator":
            raise ValueError("feedback actor is not the local operator")
        if owner.session is not None:
            if command.context.authority_id != MESSAGE_SOURCE_AUTHORITY_ID:
                raise ValueError("personal feedback context authority is unavailable")
            owner.require_owned_conversation(command.context.brane_id)

    def inspect(self, command: FeedbackCommand) -> dict:
        with self._storage(readonly=True) as owner, owner.snapshot():
            self._require_context(owner, command)
            current = owner.feedback.get(command.assessment_id)
        return {"assessment": None if current is None else current.payload()}

    def record(self, command: FeedbackCommand) -> dict:
        with self._storage() as owner:
            store = owner.feedback
            with owner.transaction() as scope:
                self._require_context(owner, command)
                # An exact retry returns its original receipt even if a later
                # vote or conversation mutation has superseded that observation.
                receipt = store.receipt(command.command_id)
                if receipt is None and command.context.authority_id == MESSAGE_SOURCE_AUTHORITY_ID:
                    messages = owner.messages
                    count, revision = messages.focus_revision(command.context.brane_id)
                    if count == 0 or command.context.version_id != (
                        f"{command.context.brane_id}@messages:{revision}"
                    ):
                        raise FeedbackConflict("feedback context changed; refresh its particles")
                    if command.target.authority_id == MESSAGE_SOURCE_AUTHORITY_ID:
                        target = messages.get(command.target.brane_id)
                        if (
                            target is None
                            or not target.eligible
                            or target.conversation_id == command.context.brane_id
                            or target.message_id != command.target.version_id
                        ):
                            raise FeedbackConflict("feedback target is no longer eligible")
                        owner.require_owned_conversation(target.conversation_id)
                if receipt is None and command.target.authority_id == TOOL_RESULT_AUTHORITY:
                    results = owner.session.plugin_view_results.read(
                        principal_scope=owner.principal,
                        conversation_id=command.context.brane_id,
                        result_id=command.target.brane_id,
                    )
                    if (
                        command.context.authority_id != MESSAGE_SOURCE_AUTHORITY_ID
                        or len(results) != 1
                        or command.target.version_id != command.target.brane_id
                    ):
                        raise FeedbackConflict("feedback result is not in this conversation")
                assessment = FeedbackService(
                    store,
                    owner.events,
                    owner.branes,
                    owner.transactions,
                ).record(command, scope=scope)
                return {"assessment": assessment.payload()}
