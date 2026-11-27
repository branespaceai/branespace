from __future__ import annotations

import asyncio
import base64
import io
import re
import shutil
import signal
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from json import dumps, loads
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.cli.sequential import function_tool_run as tool_cli
from branespace.app.services.agents.runs.function_tools.execution import coordinator
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.artifacts import import_artifact
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as tool_worker
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as tool_fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as tool_model
from tests.support.agents.runs.session_service import (
    CORE_PLUGIN_SOURCE_ROOT,
    configured_service,
)
from tests.support.extensions.mcp_gateway import fault_server, reply
from tests.support.substrate.cli import LocalCliTestCase
from tools.repository.repository_paths import REPOSITORY_ROOT


class CliDurableAgentSessionTests(LocalCliTestCase):
    def test_rename_archive_restore_cancel_and_watch_use_the_durable_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            self.addCleanup(service.close)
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
            self.addCleanup(service.close)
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


class CliFunctionToolSessionTests(LocalCliTestCase):
    def setUp(self):
        from tests.integration.agents.function_tools.profiles import test_tool_options as options
        from tests.integration.models.context.agent_fixture import (
            with_context_install,
            with_context_profile,
        )

        self.fixture = tool_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(self.fixture.doCleanups)
        profile_case = tool_fixture.fixture.FunctionToolProfilePreparationTests
        with (
            patch.object(options, "_install", with_context_install(options._install)),
            patch.object(profile_case, "harness", with_context_profile(profile_case.harness)),
            patch.object(tool_model, "WORKER_SOURCE", tool_worker.WORKER_SOURCE),
        ):
            self.fixture.setUp(remote_only=True)
        self.harness = self.fixture.harness
        asyncio.run(self.harness.mounted.stop())
        for package in ("core.conversations", "core.artifacts"):
            shutil.copytree(
                REPOSITORY_ROOT / "plugins" / package,
                self.harness.root / package,
            )
        self.service = AgentSessionService(
            app_home=self.harness.home, plugin_source_roots=(self.harness.root,)
        )
        self.addCleanup(self.service.close)
        session = self.service.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.harness.home}",
            idempotency_key=str(uuid4()),
        ).session
        self.args = [
            "agent-sessions",
            "run-tools",
            session.session_id,
            "--home",
            str(self.harness.home),
            "--plugin-source-root",
            str(self.harness.root),
            "--preset-id",
            self.harness.preset.preset_id,
            "--preset-revision",
            self.harness.preset.revision,
            "--idempotency-key",
            str(uuid4()),
            "--computer-allowance",
            "1",
            "--delegation-lifetime-seconds",
            "600",
            "--exact-executable",
            "/bin/printf",
            "per_operation",
        ]
        self.presentations = []
        self.responses = [
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": "tool_0001",
                    "arguments_json": '{"message":"synthetic CLI request"}',
                },
            },
            {**tool_worker.FINAL, "assistant_text": "Synthetic CLI answer."},
        ]

    def exercise(self, *, approve=True, terminal_available=True, cancel_after_model=False):
        presentations = self.presentations
        cancelled = Event()
        self.cancellation_results = []
        self.dispatch_readings = []
        owners, provider_codes, observation_errors = set(), {}, []

        def observe(label):
            try:
                self.dispatch_readings.append(
                    (label, sum(owner.state().active for owner in owners))
                )
            except Exception as error:
                observation_errors.append(type(error).__name__)

        lease = ConnectionOwner.lease

        @contextmanager
        def observe_lease(owner, *args, **kwargs):
            owners.add(owner)
            with lease(owner, *args, **kwargs) as borrowed:
                yield borrowed

        def profile(frame, event, _argument):
            if event == "call" and frame.f_code in provider_codes:
                observe(provider_codes[frame.f_code])

        launch = coordinator.launch_agent_run_sequential_worker

        def observed_launch(**kwargs):
            observe("worker.launch")
            return launch(**kwargs)

        class Terminal:
            def present_and_confirm_prepared(self, **values):
                presentations.append(values["display_bytes"])
                return approve

            def present_and_select_exact(self, **values):
                presentations.append(values["display_bytes"])
                return 0 if approve else len(values["accepted_phrases"]) - 1

        @contextmanager
        def terminal():
            if not terminal_available:
                raise OSError("Synthetic controlling terminal is unavailable")
            yield Terminal()

        invoke = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference

        def next_model(host, **kwargs):
            self.harness.set_response(self.responses.pop(0))
            result = invoke(host, **kwargs)
            if cancel_after_model:
                signal.raise_signal(signal.SIGINT)
                self.assertTrue(cancelled.wait(60), "SIGINT did not publish a cancellation result")
            return result

        publish = FunctionToolWorkerHostSession.publish_cancellation_result

        def publish_cancellation(host, reservation, result):
            publish(host, reservation, result)
            self.cancellation_results.append(result)
            cancelled.set()

        with ExitStack() as effects:
            self.assertIsNone(
                sys.getprofile(), "effect observation cannot replace an active profiler"
            )
            effects.callback(sys.setprofile, None)
            sys.setprofile(profile)
            effects.enter_context(patch.object(ConnectionOwner, "lease", observe_lease))
            effects.enter_context(
                patch.object(coordinator, "launch_agent_run_sequential_worker", observed_launch)
            )
            load = tool_cli.load_and_mount_plugin_runtime

            def mount_fresh_runtime(**kwargs):
                mounted = load(**kwargs)
                runtime = mounted.loading_result_for_host(
                    app_home=self.harness.home, source_roots=(self.harness.root,)
                )
                for item in runtime.provider_handlers:
                    target = item.handler
                    while hasattr(target, "__wrapped__"):
                        target = target.__wrapped__
                    code = getattr(target, "__code__", None)
                    if code is not None:
                        provider_codes[code] = item.capability_name
                handler = next(
                    item.handler
                    for item in runtime.provider_handlers
                    if item.capability_name == "mcp.tool.invoke"
                )
                # The CLI owns a genuinely fresh runtime. Route only its actual
                # gateway's socket connection to the disposable loopback server.
                http = handler.__wrapped__.__globals__["http"]
                effects.enter_context(
                    patch.object(http, "_open_connection", self.fixture.http._open_connection)
                )
                return mounted

            effects.enter_context(
                patch.object(tool_cli, "load_and_mount_plugin_runtime", mount_fresh_runtime)
            )
            effects.enter_context(
                patch.object(
                    FunctionToolWorkerHostSession,
                    "publish_cancellation_result",
                    publish_cancellation,
                )
            )
            for module in (
                "branespace.app.cli.sequential.function_tool_run",
                "branespace.app.services.agents.runs.sequential.preparation.initial.presenter",
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter",
            ):
                effects.enter_context(
                    patch(
                        module + ".open_local_computer_execution_controlling_terminal",
                        side_effect=terminal,
                    )
                )
            effects.enter_context(
                patch.object(
                    FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", next_model
                )
            )
            effects.enter_context(
                patch(
                    "sys.stdin",
                    io.TextIOWrapper(io.BytesIO(b"Use the selected MCP tool."), encoding="utf-8"),
                )
            )
            calls = effects.enter_context(
                fault_server(
                    self.fixture.http,
                    lambda body, _: reply(
                        body, {"content": [{"type": "text", "text": "CLI tool answer"}]}
                    ),
                )
            )
            result = self.run_cli(self.args)
        self.assertEqual(observation_errors, [], "effect observer failed")
        self.assertTrue(
            all(active == 0 for _, active in self.dispatch_readings), self.dispatch_readings
        )
        return result, calls

    def test_public_cli_runs_mcp_and_duplicate_only_inspects_the_same_turn(self):
        (code, out, error), calls = self.exercise()
        self.assertEqual(code, 0, (out, error))
        result = loads(out)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["output"], ["Synthetic CLI answer."])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.harness.requests()), 2)
        self.assertEqual(len(self.presentations), 3)
        observed = [label for label, _ in self.dispatch_readings]
        self.assertEqual(observed.count("worker.launch"), 1)
        self.assertEqual(observed.count("model.infer"), 2)
        self.assertEqual(observed.count("mcp.tool.invoke"), 1)
        self.assertTrue(self.presentations[0].startswith(b"Review persistent Profile permissions:"))
        (again, out, error), calls = self.exercise()
        self.assertEqual(again, 0, (out, error))
        duplicate = loads(out)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["turn_id"], result["turn_id"])
        self.assertEqual(calls, [])
        self.assertEqual(len(self.harness.requests()), 2)
        self.assertEqual(len(self.presentations), 3)

    def test_declined_cli_permissions_close_the_claimed_turn_without_a_run(self):
        (code, out, error), calls = self.exercise(approve=False)
        self.assertEqual(code, 1, (out, error))
        result = loads(out)
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["job_id"])
        self.assertEqual(calls, [])
        self.assertEqual(self.harness.requests(), [])
        self.assertEqual(len(self.presentations), 1)

    def test_noninteractive_cli_refuses_permissions_without_a_run_or_provider_call(self):
        (code, out, error), calls = self.exercise(terminal_available=False)
        self.assertEqual(code, 1, (out, error))
        result = loads(out)
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["job_id"])
        self.assertEqual(calls, [])
        self.assertEqual(self.harness.requests(), [])
        self.assertEqual(self.presentations, [])

    def test_sigint_cancels_the_actual_run_and_restores_the_signal_handler(self):
        previous = signal.getsignal(signal.SIGINT)
        (code, out, error), calls = self.exercise(cancel_after_model=True)
        self.assertEqual(code, 1, (out, error))
        result = loads(out)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(calls, [])
        self.assertEqual(len(self.harness.requests()), 1)
        self.assertEqual(len(self.cancellation_results), 1)
        self.assertEqual(self.cancellation_results[0].state, "revoked")
        self.assertIs(signal.getsignal(signal.SIGINT), previous)


class CliContextualFunctionToolSessionTests(LocalCliTestCase):
    exercise = CliFunctionToolSessionTests.exercise

    def setUp(self):
        profile_fixture = tool_fixture.fixture.FunctionToolProfilePreparationTests
        harness = profile_fixture.harness
        with patch.object(
            profile_fixture,
            "harness",
            lambda owner, **options: harness(
                owner, **(options | {"profile": CONTEXTUAL_FUNCTION_TOOLS_PROFILE})
            ),
        ):
            CliFunctionToolSessionTests.setUp(self)
        self.content = b"Synthetic attachment: the preferred review day is Thursday."
        imported = import_artifact(
            home=self.harness.home,
            plugin_source_roots=(self.harness.root,),
            content=self.content,
            display_name="review.txt",
            media_type="text/plain",
            command_origin="local.cli",
            actor_id="local.node.operator",
        )
        self.attachment = {
            "position": 1,
            "artifact_id": imported.artifact_id,
            "artifact_version_id": imported.version_id,
            "content_object_id": imported.content_object_id,
            "display_name": imported.display_name,
            "media_type": imported.media_type,
            "size_bytes": imported.content_size_bytes,
        }
        manifest = self.harness.home / "synthetic-attachment.json"
        manifest.write_text(dumps([self.attachment]))
        self.args += ["--attachment-manifest", str(manifest), "--confirm-attachment-egress"]

    def test_contextual_cli_keeps_exact_attachment_through_model_mcp_and_model(self):
        (code, out, error), calls = self.exercise()
        self.assertEqual(code, 0, (out, error))
        result = loads(out)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(len(calls), 1)
        requests = self.harness.requests()
        self.assertEqual(len(requests), 2)
        for request in requests:
            artifacts = [item for item in request["input"] if item["type"] == "artifact"]
            self.assertEqual(len(artifacts), 1)
            self.assertEqual(
                artifacts[0]["artifact_version_id"], self.attachment["artifact_version_id"]
            )
            self.assertEqual(base64.b64decode(artifacts[0]["data"]), self.content)
        workspace = self.harness.home / "agent-session-workspaces" / result["turn_id"]
        self.assertEqual((workspace / "inputs" / "01-review.txt").read_bytes(), self.content)
        self.assertNotIn(
            base64.b64encode(self.content).decode(), repr(self.harness.events.list_events())
        )

    def test_unconfirmed_attachment_refuses_before_a_turn_or_model_egress(self):
        self.args.remove("--confirm-attachment-egress")
        (code, _, _), calls = self.exercise()
        self.assertEqual(code, 1)
        self.assertEqual(calls, [])
        self.assertEqual(self.harness.requests(), [])
        self.assertEqual(self.presentations, [])
        self.assertEqual(self.service.get_session(session_id=self.args[2]).turns, ())

    def test_closed_currentness_rechecks_attachment_after_runtime_callback(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel

        callback = SelectedFunctionToolCurrentness._require_participant_callbacks
        changed = []

        def remove_after_callback(selected, live, delegation, sources, **options):
            callback(selected, live, delegation, sources, **options)
            if not changed:
                identity = self.attachment["content_object_id"]
                (self.harness.home / "objects" / "sha256" / identity[:2] / identity).unlink()
                changed.append(identity)

        with (
            patch.object(
                _BoundFunctionToolModel,
                "_require_current_boundary",
                _BoundFunctionToolModel._require_closed_current_boundary,
            ),
            patch.object(
                SelectedFunctionToolCurrentness,
                "_require_participant_callbacks",
                remove_after_callback,
            ),
        ):
            (code, out, error), calls = self.exercise()
        self.assertEqual(code, 1, (out, error))
        self.assertEqual(len(changed), 1, (out, error))
        self.assertEqual(calls, [])
        self.assertEqual(self.harness.requests(), [])

    def test_closed_currentness_preserves_model_binding_after_runtime_callback(self):
        from dataclasses import replace

        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel

        callback = SelectedFunctionToolCurrentness._require_participant_callbacks
        current, changed = [], []

        def boundary(bound, **arguments):
            current[:] = [bound]
            return bound._require_closed_current_boundary(**arguments)

        def replace_binding(selected, live, delegation, sources, **options):
            callback(selected, live, delegation, sources, **options)
            if not changed:
                bound = current[0]
                changed.append(bound.identity)
                bound.identity = replace(bound.identity, worker_generation_id=str(uuid4()))

        with (
            patch.object(_BoundFunctionToolModel, "_require_current_boundary", boundary),
            patch.object(
                SelectedFunctionToolCurrentness, "_require_participant_callbacks", replace_binding
            ),
        ):
            (code, out, error), calls = self.exercise()
        self.assertEqual(code, 1, (out, error))
        self.assertEqual(len(changed), 1, (out, error))
        self.assertEqual(calls, [])
        self.assertEqual(self.harness.requests(), [])

    def test_changed_workspace_input_refuses_before_initial_consent_or_model_egress(self):
        prepare = AgentSessionOperationWorkspace.prepare

        def changed(**options):
            workspace = prepare(**options)
            (workspace.inputs / "01-review.txt").write_bytes(b"Synthetic substituted bytes")
            return workspace

        with patch.object(AgentSessionOperationWorkspace, "prepare", side_effect=changed):
            (code, out, error), calls = self.exercise()
        self.assertEqual(code, 1, (out, error))
        result = loads(out)
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(result["job_id"])
        self.assertEqual(calls, [])
        self.assertEqual(self.harness.requests(), [])
        self.assertEqual(len(self.presentations), 1)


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
