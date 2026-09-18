from __future__ import annotations

import io
import tempfile
import unittest
from json import loads
from pathlib import Path
from unittest.mock import patch

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_model_invocation_event,
)
from tests.support.conversations.relations import create_model_input_relation
from tests.support.substrate.cli import (
    LocalCliTestCase,
    append_cli_capability_trace_event,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_conversations_create_text_message_reports_graph_ids_without_echoing_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "hello cli graph",
                    "--actor-id",
                    "local-user",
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
                    "content_schema_id",
                    "conversation_id",
                    "message_id",
                    "content_object_id",
                    "content_size_bytes",
                    "conversation_message_relation_id",
                    "message_content_relation_id",
                },
            )
            self.assertEqual(payload["app_home"], str(resolve_home(app_home)))
            self.assertEqual(payload["command_name"], "kernel.conversations.create_text_message")
            self.assertEqual(payload["command_origin"], "local.cli")
            self.assertEqual(payload["content_schema_id"], "core.message.content.v1")
            self.assertRegex(payload["conversation_id"], r"^[0-9a-f-]{36}$")
            self.assertRegex(payload["message_id"], r"^[0-9a-f-]{36}$")
            self.assertRegex(payload["content_object_id"], r"^[0-9a-f]{64}$")
            self.assertGreater(payload["content_size_bytes"], 0)
            self.assertRegex(
                payload["conversation_message_relation_id"],
                r"^[0-9a-f-]{36}$",
            )
            self.assertRegex(payload["message_content_relation_id"], r"^[0-9a-f-]{36}$")
            self.assertNotIn("hello cli graph", stdout)

    def test_conversations_create_text_message_reads_stdin_when_text_is_omitted(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            with patch("sys.stdin", io.StringIO("hello stdin graph")):
                code, stdout, stderr = self.run_cli(
                    [
                        "conversations",
                        "create-text-message",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                    ]
                )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertEqual(
                loads(stdout)["command_name"], "kernel.conversations.create_text_message"
            )
            self.assertNotIn("hello stdin graph", stdout)

    def test_conversations_append_text_message_appends_to_existing_conversation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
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

            code, stdout, stderr = self.run_cli(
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

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(payload["command_name"], "kernel.conversations.append_text_message")
            self.assertEqual(payload["conversation_id"], created["conversation_id"])
            self.assertNotEqual(payload["message_id"], created["message_id"])
            self.assertNotIn("second cli message", stdout)

    def test_conversations_append_capability_result_message_reports_metadata_without_text(
        self,
    ) -> None:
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
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            trace_event = append_cli_capability_trace_event(app_home)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private cli result",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            payload["command_name"],
            "kernel.conversations.append_capability_result_message",
        )
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["trace_event_id"], trace_event.id)
        self.assertEqual(payload["trace_event_type"], CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
        self.assertEqual(payload["trace_invocation_id"], "cli-capability-invocation-1")
        self.assertEqual(payload["trace_invocation_state"], "succeeded")
        self.assertEqual(payload["trace_capability_name"], "fixture.search")
        self.assertIsNotNone(payload["message_id"])
        self.assertIsNotNone(payload["capability_result_provenance_relation_id"])
        self.assertNotIn("private cli result", stdout)

    def test_conversations_record_model_capability_request_reports_metadata_and_is_idempotent(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)

            first_code, first_stdout, first_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )

        self.assertEqual(first_code, 0, first_stdout + first_stderr)
        self.assertEqual(second_code, 0, second_stdout + second_stderr)
        first_payload = loads(first_stdout)
        second_payload = loads(second_stdout)
        self.assertEqual(
            first_payload["command_name"],
            "kernel.conversations.record_model_capability_request",
        )
        self.assertEqual(first_payload["state"], "created")
        self.assertEqual(second_payload["state"], "found")
        self.assertEqual(second_payload["relation_id"], first_payload["relation_id"])
        self.assertEqual(
            first_payload["relation_type"],
            "core.model_invocation.requested_capability_invocation",
        )
        self.assertEqual(first_payload["model_invocation_event_id"], model_event.id)
        self.assertEqual(first_payload["capability_invocation_trace_event_id"], trace_event.id)
        self.assertEqual(first_payload["model_invocation_id"], "model-invocation-1")
        self.assertEqual(first_payload["trace_invocation_id"], "capability-invocation-1")
        self.assertNotIn("private model output", first_stdout)
        self.assertNotIn("private capability result", first_stdout)
        self.assertEqual(first_stderr, "")
        self.assertEqual(second_stderr, "")

    def test_conversations_causality_inspects_model_capability_request_links(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            record_code, record_stdout, record_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )
            self.assertEqual(record_code, 0, record_stdout + record_stderr)
            recorded = loads(record_stdout)

            model_code, model_stdout, model_stderr = self.run_cli(
                [
                    "conversations",
                    "causality",
                    "model-request",
                    model_event.id,
                    "--home",
                    str(app_home),
                ]
            )
            capability_code, capability_stdout, capability_stderr = self.run_cli(
                [
                    "conversations",
                    "causality",
                    "capability-request",
                    trace_event.id,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(model_code, 0, model_stdout + model_stderr)
        self.assertEqual(capability_code, 0, capability_stdout + capability_stderr)
        self.assertEqual(model_stderr, "")
        self.assertEqual(capability_stderr, "")
        model_payload = loads(model_stdout)
        capability_payload = loads(capability_stdout)
        self.assertEqual(model_payload["database_error"], None)
        self.assertEqual(model_payload["model_invocation_event_id"], model_event.id)
        self.assertEqual(model_payload["model_invocation_event"]["terminal_state"], "completed")
        self.assertEqual(model_payload["relation_count"], 1)
        model_relation = model_payload["relations"][0]
        self.assertEqual(model_relation["relation_id"], recorded["relation_id"])
        self.assertEqual(
            model_relation["relation_type"],
            "core.model_invocation.requested_capability_invocation",
        )
        self.assertEqual(model_relation["model_invocation_event_id"], model_event.id)
        self.assertEqual(model_relation["capability_invocation_trace_event_id"], trace_event.id)
        self.assertEqual(model_relation["relation_error"], None)
        self.assertEqual(model_relation["trace_event"]["invocation_state"], "succeeded")
        self.assertEqual(capability_payload["database_error"], None)
        self.assertEqual(
            capability_payload["capability_invocation_trace_event_id"],
            trace_event.id,
        )
        self.assertEqual(capability_payload["trace_event"]["capability_name"], "fixture.search")
        self.assertEqual(capability_payload["relation_count"], 1)
        capability_relation = capability_payload["relations"][0]
        self.assertEqual(capability_relation["relation_id"], recorded["relation_id"])
        self.assertEqual(capability_relation["model_invocation_event_id"], model_event.id)
        self.assertEqual(
            capability_relation["capability_invocation_trace_event_id"],
            trace_event.id,
        )
        self.assertEqual(
            capability_relation["model_invocation_event"]["selected_model_id"],
            "deterministic.echo",
        )
        self.assertNotIn("private model output", model_stdout)
        self.assertNotIn("private capability result", model_stdout)
        self.assertNotIn("private model output", capability_stdout)
        self.assertNotIn("private capability result", capability_stdout)

    def test_conversations_turn_step_inspect_reports_existing_chain_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            record_code, record_stdout, record_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )
            self.assertEqual(record_code, 0, record_stdout + record_stderr)
            recorded = loads(record_stdout)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "seed",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            result_code, result_stdout, result_stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private capability result",
                ]
            )
            self.assertEqual(result_code, 0, result_stdout + result_stderr)
            result_message = loads(result_stdout)
            follow_up_event = append_model_invocation_event(
                app_home,
                terminal_state="completed",
            )
            input_relation_id = create_model_input_relation(
                app_home,
                message_id=result_message["message_id"],
                terminal_event_id=follow_up_event.id,
            )

            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                [
                    "conversations",
                    "turn-step",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                    "--capability-result-message-id",
                    result_message["message_id"],
                    "--follow-up-model-invocation-event-id",
                    follow_up_event.id,
                ]
            )

        self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
        self.assertEqual(inspect_stderr, "")
        payload = loads(inspect_stdout)
        self.assertEqual(payload["database_error"], None)
        self.assertEqual(payload["model_invocation_event_id"], model_event.id)
        self.assertEqual(payload["capability_invocation_trace_event_id"], trace_event.id)
        self.assertEqual(payload["causality_relation_count"], 1)
        self.assertEqual(payload["causality_relations"][0]["relation_id"], recorded["relation_id"])
        self.assertEqual(payload["causality_diagnostic"], None)
        self.assertEqual(payload["capability_result_message_ids"], [result_message["message_id"]])
        self.assertEqual(payload["capability_result_message_selected"], True)
        self.assertEqual(payload["capability_result_message_diagnostic"], None)
        self.assertEqual(payload["follow_up_model_invocation_event_id"], follow_up_event.id)
        self.assertEqual(payload["follow_up_input_relation_ids"], [input_relation_id])
        self.assertEqual(payload["follow_up_input_message_ids"], [result_message["message_id"]])
        self.assertEqual(
            payload["follow_up_result_input_message_ids"],
            [result_message["message_id"]],
        )
        self.assertEqual(payload["follow_up_diagnostic"], None)
        self.assertNotIn("private capability result", inspect_stdout)

    def test_conversations_provenance_capability_result_message_reports_metadata_only(
        self,
    ) -> None:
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
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            trace_event = append_cli_capability_trace_event(app_home)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private cli provenance result",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)
            appended = loads(append_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "capability-result-message",
                    appended["message_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["message_id"], appended["message_id"])
        self.assertEqual(payload["relation_count"], 1)
        self.assertEqual(
            payload["relations"][0]["relation_type"],
            "core.message.generated_by_capability_invocation",
        )
        self.assertEqual(payload["relations"][0]["trace_event_id"], trace_event.id)
        self.assertEqual(
            payload["relations"][0]["trace_event"]["invocation_id"],
            "cli-capability-invocation-1",
        )
        self.assertEqual(
            payload["relations"][0]["trace_event"]["selected_provider_plugin_id"],
            "ai.branespace.fixture.search",
        )
        self.assertNotIn("private cli provenance result", stdout)

    def test_conversations_provenance_capability_invocation_reports_linked_messages(
        self,
    ) -> None:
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
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            trace_event = append_cli_capability_trace_event(app_home)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private linked cli result",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)
            appended = loads(append_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "capability-invocation",
                    trace_event.id,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["trace_event_id"], trace_event.id)
        self.assertEqual(payload["trace_event"]["invocation_state"], "succeeded")
        self.assertEqual(payload["relation_count"], 1)
        self.assertEqual(payload["relations"][0]["message_id"], appended["message_id"])
        self.assertEqual(payload["relations"][0]["trace_event_id"], trace_event.id)
        self.assertNotIn("private linked cli result", stdout)


if __name__ == "__main__":
    unittest.main()
