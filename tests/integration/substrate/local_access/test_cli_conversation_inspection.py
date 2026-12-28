from __future__ import annotations

import os
import tempfile
import unittest
from json import loads
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import conversation_storage_scope
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    PostgreSQLSelectedCliFixture,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class SelectedConversationCliContract:
    def conversation_command(self, *arguments):
        code, output, error = self.run_cli(["conversations", *arguments, "--home", str(self.home)])
        self.assertEqual(code, 0, output + error)
        self.assertEqual(error, "")
        return loads(output)

    def selected_provider(self):
        return self.enterContext(conversation_storage_scope(self.home))

    def test_main_latest_older_and_context_preview_preserve_private_history(self):
        main = self.conversation_command(
            "main", "ensure", "--plugin-source-root", str(PROJECT_ROOT / "plugins")
        )
        self.assertEqual(main["state"], "created")
        self.assertEqual(
            self.conversation_command("main", "inspect")["conversation_id"], main["conversation_id"]
        )
        again = self.conversation_command(
            "main", "ensure", "--plugin-source-root", str(PROJECT_ROOT / "plugins")
        )
        self.assertEqual(again["state"], "found")
        for text in ("first", "second", "third"):
            self.conversation_command(
                "append-text-message",
                main["conversation_id"],
                "--plugin-source-root",
                str(PROJECT_ROOT / "plugins"),
                "--text",
                text,
            )
        latest = self.conversation_command("main", "window", "--limit", "2", "--include-content")
        self.assertTrue(latest["has_older"])
        self.assertEqual(
            [m["content_objects"][0]["text_blocks"][0] for m in latest["messages"]],
            ["second", "third"],
        )
        older = self.conversation_command(
            "main",
            "window",
            "--limit",
            "2",
            "--mode",
            "older-before",
            "--before-cursor",
            str(latest["oldest_cursor"]),
            "--include-content",
        )
        self.assertFalse(older["has_older"])
        self.assertEqual(older["messages"][0]["content_objects"][0]["text_blocks"], ["first"])
        preview = self.conversation_command(
            "context",
            "preview",
            main["conversation_id"],
            "--message-limit",
            "2",
            "--text-character-budget",
            "20",
        )
        self.assertEqual(preview["included_count"], 2)
        self.assertNotIn("second", str(preview))
        with self.selected_provider().session(readonly=True) as session, session.read_snapshot():
            identity = session.local_identity.read()
            from branespace.kernel.domain.governance.identity import PrincipalScope

            ownership = session.ownership.get_owned(
                main["conversation_id"],
                PrincipalScope(identity.principal_id, identity.private_space_id),
            )
            self.assertIsNotNone(ownership)

    def foreign_conversation(self):
        from datetime import UTC, datetime

        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
            record_message_graph_in_current_transaction,
        )
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_owned_conversation_in_transaction,
        )
        from branespace.kernel.domain.governance.identity import (
            PRINCIPAL_BRANE_TYPE,
            PRIVATE_SPACE_BRANE_TYPE,
            PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
            PrincipalScope,
        )
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        provider = self.selected_provider()
        with provider.session() as session, session.transaction() as scope:
            registry = registry_for(session)
            principal = registry.create_brane_in_current_transaction(
                scope=scope, brane_type=PRINCIPAL_BRANE_TYPE, actor_id=None
            )
            space = registry.create_brane_in_current_transaction(
                scope=scope, brane_type=PRIVATE_SPACE_BRANE_TYPE, actor_id=None
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                participants=(
                    RelationParticipant("owner", RelationTargetType.BRANE, principal.id, 1),
                    RelationParticipant("space", RelationTargetType.BRANE, space.id, 2),
                ),
                actor_id=None,
            )
            conversation, _ = create_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=PrincipalScope(principal.id, space.id),
                clock=lambda: datetime.now(UTC),
                authority_scope="synthetic-foreign-owner",
                idempotency_key="foreign-conversation",
                origin="managed.http",
                actor_id=principal.id,
            )
            obj = prepare_text_blocks_content(("foreign private content",))
            message = record_message_graph_in_current_transaction(
                registry=registry,
                scope=scope,
                conversation_id=conversation.conversation_id,
                content=obj,
                content_store=session.structured_content,
                actor_id=principal.id,
            )
        return principal.id, conversation.conversation_id, message

    def test_foreign_conversation_and_message_are_not_disclosed_or_modified(self):
        principal, conversation, message = self.foreign_conversation()
        self.assertEqual(self.conversation_command("list", "--limit", "1")["conversations"], [])
        self.assertFalse(self.conversation_command("inspect", conversation)["found"])
        self.assertFalse(
            self.conversation_command(
                "messages", "inspect", message.message_id, "--include-content"
            )["found"]
        )
        self.assertFalse(
            self.conversation_command("window", conversation, "--include-content")["found"]
        )
        self.assertFalse(
            self.conversation_command("context", "preview", conversation, "--reveal-selected-text")[
                "found"
            ]
        )
        code, output, error = self.run_cli(
            [
                "conversations",
                "append-text-message",
                conversation,
                "--home",
                str(self.home),
                "--plugin-source-root",
                str(PROJECT_ROOT / "plugins"),
                "--text",
                "must not be stored",
                "--actor-id",
                principal,
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertNotIn("foreign private content", error)
        local = self.conversation_command(
            "create-text-message",
            "--plugin-source-root",
            str(PROJECT_ROOT / "plugins"),
            "--text",
            "local text",
            "--actor-id",
            principal,
        )
        self.assertEqual(
            [
                c["conversation_id"]
                for c in self.conversation_command("list", "--limit", "1")["conversations"]
            ],
            [local["conversation_id"]],
        )
        with self.selected_provider().session(readonly=True) as session, session.read_snapshot():
            from branespace.kernel.domain.governance.identity import PrincipalScope

            identity = session.local_identity.read()
            owner = session.ownership.get_owned(
                local["conversation_id"],
                PrincipalScope(identity.principal_id, identity.private_space_id),
            )
            self.assertEqual(owner.principal_id, identity.principal_id)
            self.assertNotEqual(owner.principal_id, principal)

    def interrupted_creation(self, *, unknown):
        from contextlib import contextmanager

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        provider = self.selected_provider()
        attempts = []
        with provider.session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()

        class InterruptedProvider:
            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    original = session.transaction

                    @contextmanager
                    def interrupted_transaction():
                        attempts.append(True)
                        with original() as scope:
                            yield scope
                            if not unknown:
                                raise ConversationStorageError("private fixture diagnostic")
                        raise TransactionCommitOutcomeUnknownError("private fixture diagnostic")

                    session.transaction = interrupted_transaction
                    yield session

        with patch(
            "branespace.app.cli.main.conversation_commands.conversation_storage",
            return_value=InterruptedProvider(),
        ):
            code, output, error = LocalCliTestCase.run_cli(
                self,
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(self.home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "private fault text",
                ],
            )
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertEqual(attempts, [True])
        self.assertNotIn("private", error)
        with provider.session(readonly=True) as session, session.read_snapshot():
            after = session.events.list_events()
        if not unknown:
            self.assertEqual(before, after)
            self.assertEqual(self.conversation_command("list")["conversations"], [])
        else:
            self.assertIn("unconfirmed", error)
            self.assertEqual(len(after) - len(before), 5)
            self.assertEqual(len(self.conversation_command("list")["conversations"]), 1)

    def test_failed_transaction_rolls_back_ownership_metadata_and_message(self):
        self.interrupted_creation(unknown=False)

    def test_committed_creation_with_lost_acknowledgement_is_not_retried(self):
        self.interrupted_creation(unknown=True)

    def test_concurrent_main_ensure_creates_one_owned_conversation(self):
        from concurrent.futures import ThreadPoolExecutor

        from branespace.app.services.agents.conversations.messages.main_conversation import (
            ensure_local_main_conversation,
        )

        def ensure(_):
            with conversation_storage_scope(self.home) as provider:
                return ensure_local_main_conversation(
                    home=self.home,
                    storage_provider=provider,
                    plugin_source_roots=(PROJECT_ROOT / "plugins",),
                    command_origin="local.cli",
                )

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(ensure, range(2)))
        self.assertEqual(sorted(r.state for r in results), ["created", "found"])
        self.assertEqual(len({r.conversation_id for r in results}), 1)

    def test_canonical_second_parent_does_not_disclose_another_conversations_message(self):
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        _, _, foreign = self.foreign_conversation()
        local = self.conversation_command(
            "create-text-message",
            "--plugin-source-root",
            str(PROJECT_ROOT / "plugins"),
            "--text",
            "local content",
        )
        with self.selected_provider().session() as session, session.transaction() as scope:
            registry_for(session).create_relation_in_current_transaction(
                scope=scope,
                relation_type="core.conversation.has_message",
                participants=(
                    RelationParticipant(
                        "conversation", RelationTargetType.BRANE, local["conversation_id"], 1
                    ),
                    RelationParticipant("message", RelationTargetType.BRANE, foreign.message_id, 2),
                ),
                actor_id=None,
            )
        for arguments in (
            ("inspect", local["conversation_id"]),
            ("window", local["conversation_id"], "--include-content"),
            ("messages", "inspect", foreign.message_id, "--include-content"),
        ):
            result = self.conversation_command(*arguments)
            self.assertNotIn("foreign private content", str(result))
            if arguments[0] != "messages":
                self.assertNotIn(foreign.message_id, str(result))
                self.assertNotIn(foreign.content_object_id, str(result))


class SQLiteSelectedConversationCliTests(SelectedConversationCliContract, LocalCliTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        code, output, error = self.run_cli(["init", "--home", str(self.home)])
        self.assertEqual(code, 0, output + error)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedConversationCliTests(
    SelectedConversationCliContract, PostgreSQLSelectedCliFixture, unittest.TestCase
):
    pass


if __name__ == "__main__":
    unittest.main()
