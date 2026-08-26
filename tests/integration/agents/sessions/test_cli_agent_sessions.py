from __future__ import annotations

import re
import tempfile
from json import loads
from pathlib import Path

from tests.integration.agents.sessions.test_agent_sessions import (
    CORE_PLUGIN_SOURCE_ROOT,
    configured_service,
)
from tests.support.substrate.cli import LocalCliTestCase


class CliDurableAgentSessionTests(LocalCliTestCase):
    def test_rename_archive_restore_cancel_and_watch_use_the_durable_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            common = [
                "--home",
                str(service.app_home),
                "--plugin-source-root",
                str(CORE_PLUGIN_SOURCE_ROOT),
            ]
            _, created, _ = self.run_cli(
                [
                    "agent-sessions",
                    "create",
                    *common,
                    "--idempotency-key",
                    "cli-lifecycle-create",
                ]
            )
            session_id = _required_value(created, "session_id")
            _, submitted, _ = self.run_cli(
                [
                    "agent-sessions",
                    "submit",
                    session_id,
                    *common,
                    "--preset-id",
                    preset_id,
                    "--preset-revision",
                    preset_revision,
                    "--goal-text",
                    "Queue then cancel.",
                    "--idempotency-key",
                    "cli-lifecycle-submit",
                ]
            )
            turn_id = _required_value(submitted, "turn_id")
            rename = self.run_cli(
                [
                    "agent-sessions",
                    "rename",
                    session_id,
                    "CLI durable session",
                    *common,
                    "--idempotency-key",
                    "cli-lifecycle-rename",
                ]
            )
            cancel = self.run_cli(
                [
                    "agent-sessions",
                    "cancel",
                    session_id,
                    turn_id,
                    *common,
                    "--idempotency-key",
                    "cli-lifecycle-cancel",
                ]
            )
            watch = self.run_cli(
                [
                    "agent-sessions",
                    "watch",
                    session_id,
                    turn_id,
                    *common,
                    "--poll-seconds",
                    "0.1",
                    "--timeout-seconds",
                    "1",
                ]
            )
            archive = self.run_cli(
                [
                    "agent-sessions",
                    "archive",
                    session_id,
                    *common,
                    "--idempotency-key",
                    "cli-lifecycle-archive",
                ]
            )
            hidden = self.run_cli(["agent-sessions", "list", *common])
            retained = self.run_cli(["agent-sessions", "list", *common, "--include-archived"])
            restore = self.run_cli(
                [
                    "agent-sessions",
                    "restore",
                    session_id,
                    *common,
                    "--idempotency-key",
                    "cli-lifecycle-restore",
                ]
            )

        for code, _stdout, stderr in (rename, cancel, watch, archive, hidden, retained, restore):
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stderr, "")
        self.assertIn('title: "CLI durable session"', rename[1])
        self.assertIn('state: "cancelled"', cancel[1])
        self.assertIn('state: "cancelled"', watch[1])
        self.assertIn("archived: true", archive[1])
        self.assertIn("sessions: none", hidden[1])
        self.assertIn(f'session_id: "{session_id}"', retained[1])
        self.assertIn("archived: false", restore[1])

    def test_create_submit_list_and_show_share_the_core_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            common = [
                "--home",
                str(service.app_home),
                "--plugin-source-root",
                str(CORE_PLUGIN_SOURCE_ROOT),
            ]

            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "agent-sessions",
                    "create",
                    *common,
                    "--idempotency-key",
                    "cli-session-create",
                ]
            )
            session_id = _required_value(create_stdout, "session_id")
            submit_code, submit_stdout, submit_stderr = self.run_cli(
                [
                    "agent-sessions",
                    "submit",
                    session_id,
                    *common,
                    "--preset-id",
                    preset_id,
                    "--preset-revision",
                    preset_revision,
                    "--model-id",
                    "cli-model",
                    "--goal-text",
                    "Continue after the CLI exits.",
                    "--idempotency-key",
                    "cli-session-submit",
                ]
            )
            turn_id = _required_value(submit_stdout, "turn_id")
            list_code, list_stdout, list_stderr = self.run_cli(["agent-sessions", "list", *common])
            show_code, show_stdout, show_stderr = self.run_cli(
                [
                    "agent-sessions",
                    "show",
                    session_id,
                    *common,
                    "--after-sequence",
                    "0",
                ]
            )
            turn_code, turn_stdout, turn_stderr = self.run_cli(
                ["agent-sessions", "turn", session_id, turn_id, *common]
            )

        for code, stderr in (
            (create_code, create_stderr),
            (submit_code, submit_stderr),
            (list_code, list_stderr),
            (show_code, show_stderr),
            (turn_code, turn_stderr),
        ):
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stderr, "")
        self.assertIn(f'session_id: "{session_id}"', list_stdout)
        self.assertIn(f'turn_id: "{turn_id}"', show_stdout)
        self.assertIn('state: "queued"', show_stdout)
        self.assertIn('model_id: "cli-model"', turn_stdout)
        self.assertIn("Continue after the CLI exits.", turn_stdout)
        self.assertIn("execution: queued for the Core-owned session worker", submit_stdout)


def _required_value(output: str, label: str) -> str:
    match = re.search(rf"^{re.escape(label)}: ([^\n]+)$", output, re.MULTILINE)
    if match is None:
        raise AssertionError(f"{label} was not rendered:\n{output}")
    value = loads(match.group(1))
    if not isinstance(value, str):
        raise AssertionError(f"{label} was not rendered as a string:\n{output}")
    return value


if __name__ == "__main__":
    import unittest

    unittest.main()
