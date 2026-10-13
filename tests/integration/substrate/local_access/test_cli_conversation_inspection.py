from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from json import loads
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.presenters.rendering_conversations import print_text_message_creation_result
from branespace.app.services.agents.conversations import TextMessageCreationResult
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import PostgreSQLTLSFixture
from tests.support.substrate.cli import (
    LocalCliTestCase,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_conversations_window_pages_without_content_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-text-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "second cli message",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "window",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--limit",
                    "1",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertTrue(payload["has_more"])
        self.assertNotIn("first cli message", stdout)
        self.assertNotIn("second cli message", stdout)

    def test_conversations_create_text_message_rejects_empty_text_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("message content is invalid.", stderr)
            self.assertNotIn("block text", stderr)
            self.assertFalse(app_home.exists())

    def test_conversations_create_text_message_parse_errors_do_not_echo_text(
        self,
    ) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--text",
                "do not echo this message",
                "--unexpected",
                "do not echo this argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do not echo this message", stderr)
        self.assertNotIn("do not echo this argument", stderr)

    def test_conversations_list_reports_metadata_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli list hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)

            code, stdout, stderr = self.run_cli(["conversations", "list", "--home", str(app_home)])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertEqual(payload["conversations"][0]["brane_type"], "core.conversation")
        self.assertNotIn("cli list hidden text", stdout)

    def test_conversations_list_limit_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "list",
                "--limit",
                "do-not-echo-limit",
            ]
        )

        self.assertEqual(stdout, "")
        self.assertNotIn("do-not-echo-limit", stderr)
        self.assertEqual(code, 1)
        self.assertIn("limit must be an integer.", stderr)

    def test_conversations_inspect_reports_message_link_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli inspect hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "inspect",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["messages"][0]["message_id"], created["message_id"])
        self.assertNotIn("cli inspect hidden text", stdout)

    def test_conversations_message_inspect_requires_explicit_content_reveal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli reveal text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            metadata_code, metadata_stdout, metadata_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                ]
            )
            reveal_code, reveal_stdout, reveal_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                    "--include-content",
                ]
            )

        self.assertEqual(metadata_code, 0, metadata_stdout + metadata_stderr)
        self.assertEqual(metadata_stderr, "")
        self.assertNotIn("cli reveal text", metadata_stdout)
        metadata = loads(metadata_stdout)
        self.assertEqual(metadata["content_objects"][0]["content_state"], "available")
        self.assertEqual(metadata["content_objects"][0]["text_blocks"], [])

        self.assertEqual(reveal_code, 0, reveal_stdout + reveal_stderr)
        self.assertEqual(reveal_stderr, "")
        reveal = loads(reveal_stdout)
        self.assertEqual(reveal["content_objects"][0]["content_state"], "valid")
        self.assertEqual(reveal["content_objects"][0]["text_blocks"], ["cli reveal text"])

    def test_conversations_message_inspect_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "messages",
                "inspect",
                "do-not-echo-message-id",
                "--include-content",
                "--unexpected",
                "do-not-echo-argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do-not-echo-message-id", stderr)
        self.assertNotIn("do-not-echo-argument", stderr)

    def test_conversations_print_text_message_creation_result_omits_text(self) -> None:
        result = TextMessageCreationResult(
            app_home=Path("/tmp/branespace-test-home"),
            command_name="kernel.conversations.create_text_message",
            command_origin="local.cli",
            content_schema_id="core.message.content.v1",
            conversation_id="11111111-1111-4111-8111-111111111111",
            message_id="22222222-2222-4222-8222-222222222222",
            content_object_id="a" * 64,
            content_size_bytes=91,
            conversation_message_relation_id="33333333-3333-4333-8333-333333333333",
            message_content_relation_id="44444444-4444-4444-8444-444444444444",
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            print_text_message_creation_result(result)

        output = stdout.getvalue()
        payload = loads(output)
        self.assertEqual(payload["content_schema_id"], "core.message.content.v1")
        self.assertEqual(payload["content_object_id"], "a" * 64)
        self.assertEqual(payload["app_home"], "/tmp/branespace-test-home")
        self.assertNotIn("text:", output)


class SelectedConversationCliContract:
    def conversation_command(self, *arguments):
        code, output, error = self.run_cli(["conversations", *arguments, "--home", str(self.home)])
        self.assertEqual(code, 0, output + error)
        self.assertEqual(error, "")
        return loads(output)

    def test_selected_text_creation_append_inspection_and_history(self):
        created = self.conversation_command(
            "create-text-message",
            "--plugin-source-root",
            str(PROJECT_ROOT / "plugins"),
            "--text",
            "private first text",
            "--actor-id",
            "attribution-is-not-ownership",
        )
        appended = self.conversation_command(
            "append-text-message",
            created["conversation_id"],
            "--plugin-source-root",
            str(PROJECT_ROOT / "plugins"),
            "--text",
            "private second text",
        )
        listed = self.conversation_command("list")
        self.assertEqual(
            [item["conversation_id"] for item in listed["conversations"]],
            [created["conversation_id"]],
        )
        inspected = self.conversation_command("inspect", created["conversation_id"])
        self.assertTrue(inspected["found"])
        self.assertEqual(inspected["message_count"], 2)
        first = self.conversation_command("window", created["conversation_id"], "--limit", "1")
        self.assertTrue(first["has_more"])
        self.assertNotIn("private first text", str(first))
        second = self.conversation_command(
            "window",
            created["conversation_id"],
            "--limit",
            "1",
            "--after-cursor",
            str(first["next_cursor"]),
            "--include-content",
        )
        self.assertFalse(second["has_more"])
        self.assertEqual(second["messages"][0]["message_id"], appended["message_id"])
        self.assertEqual(
            second["messages"][0]["content_objects"][0]["text_blocks"], ["private second text"]
        )
        message = self.conversation_command(
            "messages", "inspect", created["message_id"], "--include-content"
        )
        self.assertEqual(message["content_objects"][0]["text_blocks"], ["private first text"])

    def selected_provider(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        return select_core_storage(self.home).conversation_storage()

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
            _record_message_graph_in_current_transaction,
            store_text_blocks_content,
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
            obj = store_text_blocks_content(self.home, ("foreign private content",))
            message = _record_message_graph_in_current_transaction(
                registry=registry,
                scope=scope,
                conversation_id=conversation.conversation_id,
                content_object_id=obj.object_id.value,
                content_size_bytes=obj.size_bytes,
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
        from types import SimpleNamespace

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
            "branespace.app.cli.main.select_core_storage",
            return_value=SimpleNamespace(conversation_storage=lambda: InterruptedProvider()),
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
            return ensure_local_main_conversation(
                home=self.home,
                storage_provider=self.selected_provider(),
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

    def test_storage_window_rejects_invalid_bounds_and_keeps_exact_peer_groups(self):
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.ports.substrate.relations import RelationReadError

        provider = self.selected_provider()
        with provider.session() as session, session.transaction() as scope:
            relation = registry_for(session).create_relation_in_current_transaction(
                scope=scope,
                relation_type="fixture.multi-peer",
                participants=(
                    RelationParticipant("anchor", RelationTargetType.PLUGIN, "fixture.anchor", 1),
                    RelationParticipant("peer", RelationTargetType.PLUGIN, "fixture.first", 2),
                    RelationParticipant("peer", RelationTargetType.PLUGIN, "fixture.second", 3),
                ),
                actor_id=None,
            )
        with provider.session(readonly=True) as session, session.read_snapshot():
            options = dict(
                anchor_target_type="plugin",
                anchor_target_id="fixture.anchor",
                relation_type="fixture.multi-peer",
                limit=1,
            )
            entries = session.relations.read_adjacency_window(**options)
            self.assertEqual(len(entries), 2)
            self.assertEqual({e.relation_id for e in entries}, {relation.id})
            self.assertEqual(len({e.source_event_sequence for e in entries}), 1)
            self.assertEqual(
                session.relations.read_adjacency_window(
                    **options, before_sequence=entries[0].source_event_sequence
                ),
                (),
            )
            self.assertEqual(
                session.relations.read_adjacency_window(
                    **options, after_sequence=entries[0].source_event_sequence
                ),
                (),
            )
            for invalid in (
                {"limit": 0},
                {"limit": 102},
                {"limit": True},
                {"after_sequence": -1},
                {"before_sequence": 0},
                {"after_sequence": True},
                {"after_sequence": 1 << 63},
                {"after_sequence": 1, "before_sequence": 2},
            ):
                with self.subTest(invalid=invalid), self.assertRaises(RelationReadError):
                    session.relations.read_adjacency_window(**{**options, **invalid})

    def test_list_preserves_creation_order_and_scopes_before_limit(self):
        self.foreign_conversation()
        created = [
            self.conversation_command(
                "create-text-message",
                "--plugin-source-root",
                str(PROJECT_ROOT / "plugins"),
                "--text",
                text,
            )
            for text in ("first local", "second local")
        ]
        with self.selected_provider().session(readonly=True) as session, session.read_snapshot():
            branes = [session.branes.get_brane(item["conversation_id"]) for item in created]
        expected = [b.id for b in sorted(branes, key=lambda b: (b.created_at, b.id))]
        self.assertEqual(
            [c["conversation_id"] for c in self.conversation_command("list")["conversations"]],
            expected,
        )
        self.assertEqual(
            [
                c["conversation_id"]
                for c in self.conversation_command("list", "--limit", "1")["conversations"]
            ],
            expected[:1],
        )

    def test_main_designation_projection_cannot_replace_its_canonical_target(self):
        from contextlib import contextmanager
        from dataclasses import replace
        from types import SimpleNamespace

        main = self.conversation_command(
            "main", "ensure", "--plugin-source-root", str(PROJECT_ROOT / "plugins")
        )
        other = self.conversation_command(
            "create-text-message",
            "--plugin-source-root",
            str(PROJECT_ROOT / "plugins"),
            "--text",
            "unselected content",
        )
        provider = self.selected_provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()

        class ChangedProjection:
            @contextmanager
            def session(self, **options):
                with provider.session(**options) as session:
                    original = session.relations.read_results_by_types

                    def read_results(**arguments):
                        rows = original(**arguments)
                        return tuple(
                            replace(
                                row,
                                relation=replace(
                                    row.relation,
                                    participants=tuple(
                                        replace(p, target_id=other["conversation_id"])
                                        if p.role == "conversation"
                                        else p
                                        for p in row.relation.participants
                                    ),
                                ),
                            )
                            if row.relation_id == main["designation_relation_id"]
                            else row
                            for row in rows
                        )

                    session.relations.read_results_by_types = read_results
                    yield session

        with patch(
            "branespace.app.cli.main.select_core_storage",
            return_value=SimpleNamespace(conversation_storage=lambda: ChangedProjection()),
        ):
            code, output, error = LocalCliTestCase.run_cli(
                self, ["conversations", "main", "inspect", "--home", str(self.home)]
            )
        self.assertEqual(code, 0, output + error)
        result = loads(output)
        self.assertEqual(result["state"], "designation_invalid")
        self.assertIsNone(result["conversation_id"])
        self.assertNotIn(other["conversation_id"], output)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)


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
    SelectedConversationCliContract, PostgreSQLTLSFixture, unittest.TestCase
):
    def setUp(self):
        super().setUp()
        code, output, error = self.run_cli(
            [
                "init",
                "--home",
                str(self.home),
                "--storage-engine",
                "postgresql",
                "--destination",
                str(self.setup_file),
            ]
        )
        self.assertEqual(code, 0, output + error)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(
            patch.dict(os.environ, {"BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"]})
        )

    def run_cli(self, arguments):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", *arguments],
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        for name in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME"):
            if secret := self.env.get(name):
                self.assertNotIn(secret, result.stdout + result.stderr)
        return result.returncode, result.stdout, result.stderr


if __name__ == "__main__":
    unittest.main()
