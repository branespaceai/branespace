"""Local user assessment commands composed over canonical Core persistence."""

from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.extensions.views.results import (
    SOURCE as TOOL_RESULT_AUTHORITY,
)
from branespace.data_layer.sqlite.extensions.views.results import (
    SQLitePluginViewResultStore,
)
from branespace.data_layer.sqlite.feedback.store import SQLiteFeedbackStore
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    SQLiteMessageRelevanceSource,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.feedback import FeedbackCommand
from branespace.kernel.services.feedback import FeedbackConflict, FeedbackService


class LocalFeedbackCommands:
    def __init__(self, app_home: Path) -> None:
        self._sessions = SQLiteDatabaseSessionFactory(database_path(app_home))

    def inspect(self, command: FeedbackCommand) -> dict:
        with self._sessions.readonly() as connection:
            current = SQLiteFeedbackStore(connection).get(command.assessment_id)
        return {"assessment": None if current is None else current.payload()}

    def record(self, command: FeedbackCommand) -> dict:
        if command.actor_id != "local.node.operator":
            raise ValueError("feedback actor is not the local operator")
        with self._sessions.existing() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteFeedbackStore(connection)
            with transactions.transaction() as scope:
                # An exact retry returns its original receipt even if a later
                # vote or conversation mutation has superseded that observation.
                receipt = store.receipt(command.command_id)
                if receipt is None and command.context.authority_id == MESSAGE_SOURCE_AUTHORITY_ID:
                    messages = SQLiteMessageRelevanceSource(connection)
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
                if receipt is None and command.target.authority_id == TOOL_RESULT_AUTHORITY:
                    results = SQLitePluginViewResultStore(connection, transactions).read(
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
                    SQLiteEventStore(connection),
                    SQLiteBraneStore(connection),
                    transactions,
                ).record(command, scope=scope)
                return {"assessment": assessment.payload()}
