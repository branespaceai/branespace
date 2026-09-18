from __future__ import annotations

import tempfile
import unittest
from json import loads
from pathlib import Path

from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_conversations_model_turn_reports_metadata_without_revealing_output_by_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "hello cli turn",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(
                set(payload),
                {
                    "app_home",
                    "command_name",
                    "command_origin",
                    "state",
                    "reason",
                    "conversation_id",
                    "user_message_id",
                    "user_content_object_id",
                    "model_invocation_id",
                    "selected_provider_id",
                    "selected_provider_plugin_id",
                    "selected_model_id",
                    "terminal_event_id",
                    "terminal_event_type",
                    "trace_state",
                    "trace_event_id",
                    "model_output_message_id",
                    "output_content_object_id",
                    "input_provenance_relation_id",
                    "output_provenance_relation_id",
                    "output_text_blocks",
                },
            )
            self.assertEqual(payload["state"], "succeeded")
            self.assertRegex(payload["user_message_id"], r"^[0-9a-f-]{36}$")
            self.assertRegex(payload["model_output_message_id"], r"^[0-9a-f-]{36}$")
            self.assertEqual(payload["output_text_blocks"], [])
            self.assertNotIn("hello cli turn", stdout)
            self.assertNotIn("scoped: hello cli turn", stdout)

    def test_conversations_model_turn_reveals_output_only_with_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "hello reveal",
                    "--reveal-output",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(payload["state"], "succeeded")
            self.assertEqual(payload["output_text_blocks"], ["scoped: hello reveal"])

    def test_conversations_context_model_turn_reports_metadata_without_context_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "cli prior context",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--message-limit",
                    "5",
                    "--text-character-budget",
                    "200",
                    "--text",
                    "cli current",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["command_name"], "kernel.conversations.context_model_turn")
        self.assertEqual(payload["state"], "succeeded")
        self.assertEqual(payload["context_included_count"], 1)
        self.assertEqual(len(payload["input_provenance_relation_ids"]), 2)
        self.assertEqual(payload["output_text_blocks"], [])
        self.assertNotIn("cli prior context", stdout)
        self.assertNotIn("cli current", stdout)
        self.assertNotIn("scoped:", stdout)

    def test_conversations_context_model_turn_reveals_output_only_with_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "visible only through output composition",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "reveal current",
                    "--reveal-output",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            payload["output_text_blocks"],
            ["scoped: visible only through output composition reveal current"],
        )

    def test_conversations_context_model_turn_empty_context_returns_nonzero_without_append(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "too large",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text-character-budget",
                    "1",
                    "--text",
                    "must not append",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["state"], "failed")
        self.assertEqual(
            payload["reason"],
            "context-bound conversation model turn selected no prior context.",
        )
        self.assertIsNone(payload["submitted_message_id"])
        self.assertNotIn("must not append", stdout)

    def test_conversations_provenance_message_reports_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli provenance",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            turn_code, turn_stdout, turn_stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "private cli provenance",
                ]
            )
            self.assertEqual(turn_code, 0, turn_stdout + turn_stderr)
            turn = loads(turn_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "message",
                    turn["user_message_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["message_id"], turn["user_message_id"])
        self.assertEqual(payload["relation_count"], 1)
        self.assertEqual(
            payload["relations"][0]["relation_type"],
            "core.message.used_as_model_invocation_input",
        )
        self.assertEqual(
            payload["relations"][0]["terminal_event"]["selected_provider_id"],
            SCOPED_MODEL_PROVIDER_ID,
        )
        self.assertNotIn("private cli provenance", stdout)
        self.assertNotIn("scoped: private cli provenance", stdout)

    def test_conversations_provenance_invocation_reports_linked_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli invocation",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            turn_code, turn_stdout, turn_stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "private cli invocation",
                ]
            )
            self.assertEqual(turn_code, 0, turn_stdout + turn_stderr)
            turn = loads(turn_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "invocation",
                    turn["terminal_event_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["terminal_event_id"], turn["terminal_event_id"])
        self.assertEqual(payload["relation_count"], 2)
        self.assertEqual(
            {relation["message_id"] for relation in payload["relations"]},
            {turn["user_message_id"], turn["model_output_message_id"]},
        )
        self.assertNotIn("private cli invocation", stdout)
        self.assertNotIn("scoped: private cli invocation", stdout)

    def test_conversations_model_turn_authority_denial_returns_nonzero_without_echoing_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "blocked secret text",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(payload["state"], "failed")
            self.assertIsNone(payload["user_message_id"])
            self.assertIsNone(payload["model_output_message_id"])
            self.assertNotIn("blocked secret text", stdout)
            self.assertNotIn("blocked secret text", stderr)


if __name__ == "__main__":
    unittest.main()
