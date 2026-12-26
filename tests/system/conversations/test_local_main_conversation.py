from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing, suppress
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.conversations.messages.main_conversation as main_conversation_service
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.conversations import (
    CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
    ensure_local_main_conversation,
    inspect_local_main_conversation,
    read_local_main_conversation_latest_window,
    read_local_main_conversation_older_window,
)
from branespace.app.services.agents.conversations.messages.commands import append_text_message
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.service import BraneRegistryService
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)


class LocalMainConversationTests(unittest.TestCase):
    def test_concurrent_ensure_rechecks_missing_inside_write_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            original_inspect = main_conversation_service._inspect_local_main_conversation
            missing_barrier = threading.Barrier(2)
            results = []
            errors = []

            def delayed_missing_inspect(home: Path, session):
                result = original_inspect(home, session)
                if result.state == "missing":
                    with suppress(threading.BrokenBarrierError):
                        missing_barrier.wait(timeout=0.2)
                return result

            def ensure_main() -> None:
                try:
                    results.append(
                        ensure_local_main_conversation(
                            home=app_home,
                            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                            storage_provider=SQLiteConversationStorageProvider(
                                database_path(app_home)
                            ),
                        )
                    )
                except Exception as exc:  # pragma: no cover - reported by assertion
                    errors.append(exc)

            with patch.object(
                main_conversation_service,
                "_inspect_local_main_conversation",
                side_effect=delayed_missing_inspect,
            ):
                threads = [threading.Thread(target=ensure_main) for _ in range(2)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()

            inspected = inspect_local_main_conversation(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        states = [result.state for result in results]
        self.assertEqual(states.count("created"), 1)
        self.assertEqual(states.count("found"), 1)
        self.assertEqual(inspected.state, "found")
        self.assertEqual(inspected.designation_count, 1)

    def test_ensure_creates_local_main_once_and_reuses_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            first = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            second = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(first.state, "created")
        self.assertEqual(second.state, "found")
        self.assertIsNone(first.database_error)
        self.assertIsNone(second.database_error)
        self.assertIsNotNone(first.conversation_id)
        self.assertEqual(first.conversation_id, second.conversation_id)
        self.assertEqual(
            first.relation_type,
            CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
        )
        self.assertEqual(
            second.relation_type,
            CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
        )

    def test_ensure_requires_trusted_local_origin_and_initialized_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(RuntimeError, "not allowed"):
                ensure_local_main_conversation(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    command_origin="local_http",
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            self.assertFalse(app_home.exists())

            with self.assertRaisesRegex(RuntimeError, "could not be recorded"):
                ensure_local_main_conversation(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )
            self.assertFalse(app_home.exists())

    def test_inspect_reports_ambiguous_valid_designations_without_selecting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            create_manual_main_designation(app_home)
            create_manual_main_designation(app_home)

            result = inspect_local_main_conversation(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(result.state, "ambiguous_main_conversation")
        self.assertIsNone(result.conversation_id)
        self.assertEqual(result.designation_count, 2)

    def test_inspect_reports_missing_or_wrong_type_designation_without_repairing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                registry = brane_service(connection, transactions=transactions)
                with transactions.transaction() as scope:
                    message = registry.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type="core.message",
                        actor_id=None,
                    )
                    create_main_designation_relation(registry, scope, message.id)

            inspected = inspect_local_main_conversation(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            ensured = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(inspected.state, "designation_target_missing")
        self.assertIsNone(inspected.conversation_id)
        self.assertEqual(ensured.state, "designation_target_missing")
        self.assertIsNone(ensured.conversation_id)

    def test_inspect_reports_missing_scope_designation_without_repairing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                registry = brane_service(connection, transactions=transactions)
                with transactions.transaction() as scope:
                    conversation = registry.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type="core.conversation",
                        actor_id=None,
                    )
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
                        participants=(
                            RelationParticipant(
                                role="conversation",
                                target_type=RelationTargetType.BRANE,
                                target_id=conversation.id,
                                position=1,
                            ),
                            RelationParticipant(
                                role="not_scope",
                                target_type=RelationTargetType.OBJECT,
                                target_id="local-main-drift-marker",
                                position=2,
                            ),
                        ),
                        actor_id=None,
                    )

            inspected = inspect_local_main_conversation(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            ensured = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(inspected.state, "designation_invalid")
        self.assertIsNone(inspected.conversation_id)
        self.assertEqual(inspected.designation_count, 1)
        self.assertEqual(ensured.state, "designation_invalid")
        self.assertIsNone(ensured.conversation_id)
        self.assertEqual(ensured.designation_count, 1)

    def test_inspect_reports_duplicate_conversation_participants_without_repairing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                registry = brane_service(connection, transactions=transactions)
                with transactions.transaction() as scope:
                    conversation_a = registry.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type="core.conversation",
                        actor_id=None,
                    )
                    conversation_b = registry.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type="core.conversation",
                        actor_id=None,
                    )
                    registry.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type=CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
                        participants=(
                            RelationParticipant(
                                role="scope",
                                target_type=RelationTargetType.PLUGIN,
                                target_id="ai.branespace.core.conversations",
                                position=1,
                            ),
                            RelationParticipant(
                                role="conversation",
                                target_type=RelationTargetType.BRANE,
                                target_id=conversation_a.id,
                                position=2,
                            ),
                            RelationParticipant(
                                role="conversation",
                                target_type=RelationTargetType.BRANE,
                                target_id=conversation_b.id,
                                position=3,
                            ),
                        ),
                        actor_id=None,
                    )

            inspected = inspect_local_main_conversation(
                home=app_home,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            ensured = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(inspected.state, "designation_invalid")
        self.assertIsNone(inspected.conversation_id)
        self.assertEqual(inspected.designation_count, 1)
        self.assertEqual(ensured.state, "designation_invalid")
        self.assertIsNone(ensured.conversation_id)
        self.assertEqual(ensured.designation_count, 1)

    def test_latest_and_older_windows_return_bounded_main_messages_oldest_to_newest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            main = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            assert main.conversation_id is not None
            for message_number in range(5):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id=main.conversation_id,
                    text=f"message {message_number}",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            latest = read_local_main_conversation_latest_window(
                home=app_home,
                limit=2,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            older = read_local_main_conversation_older_window(
                home=app_home,
                before_cursor=latest.oldest_cursor,
                limit=2,
                include_content=True,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            metadata_only = read_local_main_conversation_latest_window(
                home=app_home,
                limit=1,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(
            [message.content_objects[0].text_blocks[0] for message in latest.messages],
            ["message 3", "message 4"],
        )
        self.assertEqual(
            [message.content_objects[0].text_blocks[0] for message in older.messages],
            ["message 1", "message 2"],
        )
        self.assertTrue(latest.has_older)
        self.assertTrue(older.has_older)
        self.assertIsNotNone(latest.oldest_cursor)
        self.assertIsNotNone(older.newest_cursor)
        self.assertLess(older.newest_cursor, latest.oldest_cursor)
        self.assertEqual(metadata_only.returned_count, 1)
        self.assertEqual(metadata_only.messages[0].content_object_count, 1)
        self.assertEqual(metadata_only.messages[0].content_objects[0].text_blocks, ())

    def test_latest_and_older_windows_are_bounded_for_long_main_conversation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            main = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            assert main.conversation_id is not None
            for message_number in range(150):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id=main.conversation_id,
                    text=f"long message {message_number}",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                )

            latest = read_local_main_conversation_latest_window(
                home=app_home,
                limit=5,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            older = read_local_main_conversation_older_window(
                home=app_home,
                before_cursor=latest.oldest_cursor,
                limit=5,
                include_content=False,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

        self.assertEqual(latest.returned_count, 5)
        self.assertEqual(len(latest.messages), 5)
        self.assertEqual(older.returned_count, 5)
        self.assertEqual(len(older.messages), 5)
        self.assertTrue(latest.has_older)
        self.assertTrue(older.has_older)
        self.assertIsNotNone(latest.oldest_cursor)
        self.assertIsNotNone(older.newest_cursor)
        self.assertLess(older.newest_cursor, latest.oldest_cursor)
        for message in (*latest.messages, *older.messages):
            self.assertEqual(message.content_object_count, 1)
            for content_object in message.content_objects:
                self.assertEqual(content_object.text_blocks, ())


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def brane_service(
    connection,
    *,
    transactions: SQLiteUnitOfWork,
) -> BraneRegistryService:
    return BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=SQLiteEventStore(connection),
        transactions=transactions,
    )


def create_manual_main_designation(app_home: Path) -> None:
    from branespace.app.services.agents.conversations.messages.storage import (
        create_owned_conversation,
        registry_for,
    )

    provider = SQLiteConversationStorageProvider(database_path(app_home))
    with provider.session() as session, session.transaction() as scope:
        conversation = create_owned_conversation(session, scope, actor_id=None)
        create_main_designation_relation(registry_for(session), scope, conversation.id)


def create_main_designation_relation(
    registry: BraneRegistryService,
    scope: TransactionScope,
    conversation_id: str,
) -> None:
    registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="scope",
                target_type=RelationTargetType.PLUGIN,
                target_id="ai.branespace.core.conversations",
                position=1,
            ),
            RelationParticipant(
                role="conversation",
                target_type=RelationTargetType.BRANE,
                target_id=conversation_id,
                position=2,
            ),
        ),
        actor_id=None,
    )


if __name__ == "__main__":
    unittest.main()
