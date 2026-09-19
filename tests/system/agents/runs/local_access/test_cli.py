from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.main import main, parse_args
from branespace.app.cli.sequential.sequential_agent_runs import (
    sequential_agent_run_prepare_request_from_args,
)
from branespace.app.services.agents.runs.core import (
    AgentRunInspectionProfileKind,
    AgentRunInspectionResult,
    AgentRunInvocationResult,
    ProfileAwareAgentRunInspectionResult,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspection,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import read_jobs
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AUTHORITY_GRANT_COMMAND,
    AGENT_RUN_AUTHORITY_REVOKE_COMMAND,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_INVOKE_COMMAND,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    CALLER_PLUGIN_ID,
    MODEL_ID,
    MODEL_PROVIDER_ID,
    activate_fixture_plugins,
    write_fixture_plugins,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PRIVATE_GOAL = "PRIVATE_GOAL_NEVER_DURABLE"
PRIVATE_MODEL_OUTPUT = "PRIVATE_MODEL_OUTPUT_NEVER_DURABLE"
SEQUENTIAL_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000501"
PRIVATE_SEQUENTIAL_REQUEST = "PRIVATE_SEQUENTIAL_REQUEST_NEVER_ECHOED"


class AgentRunCliTests(unittest.TestCase):
    def test_help_exposes_only_dedicated_commands_and_read_only_inspect_inputs(self) -> None:
        code, stdout, stderr = self.run_cli(["agent-runs", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("invoke", stdout)
        self.assertIn("sequential-invoke", stdout)
        self.assertIn("sequential-approve", stdout)
        self.assertIn("inspect", stdout)
        self.assertIn("authority", stdout)

        code, stdout, stderr = self.run_cli(["agent-runs", "inspect", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("job_id", stdout)
        self.assertIn("--home", stdout)
        self.assertIn("--after-sequence", stdout)
        self.assertIn("--page-limit", stdout)
        self.assertNotIn("--plugin-source-root", stdout)
        self.assertNotIn("--agent-provider-id", stdout)
        self.assertNotIn("--model-provider-id", stdout)

        code, stdout, stderr = self.run_cli(["agent-runs", "authority", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("grant", stdout)
        self.assertIn("revoke", stdout)

    def test_sequential_help_fixes_stdin_and_controlling_terminal_transports(self) -> None:
        code, stdout, stderr = self.run_cli(["agent-runs", "sequential-invoke", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("--memory-mode", stdout)
        self.assertIn("--exact-executable", stdout)
        self.assertIn("--advertised-shell", stdout)
        self.assertIn("--computer-allowance", stdout)
        self.assertIn("--delegation-lifetime-seconds", stdout)
        self.assertIn("read only from stdin", stdout)
        self.assertNotIn("--goal", stdout)
        self.assertNotIn("--request", stdout)
        self.assertNotIn("--challenge-token", stdout)

        code, stdout, stderr = self.run_cli(["agent-runs", "sequential-approve", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("/dev/tty", stdout)
        self.assertIn("--home", stdout)
        self.assertNotIn("--plugin-source-root", stdout)
        self.assertNotIn("packet", stdout.split("options:", maxsplit=1)[-1])
        self.assertNotIn("token", stdout)

    def test_sequential_normalization_preserves_mixed_predicate_order(self) -> None:
        args = parse_args(
            [
                *self.sequential_invoke_args(include_predicate=False),
                "--exact-executable",
                "/bin/printf",
                "run_delegated",
                "--advertised-shell",
                "shell.posix.sh.v1",
                "/bin/sh",
                "sha256:" + ("a" * 64),
                "posix.sh.v1",
                "per_operation",
                "--exact-executable",
                "/usr/bin/id",
                "per_operation",
            ]
        )

        prepared = sequential_agent_run_prepare_request_from_args(
            args,
            request_text=PRIVATE_SEQUENTIAL_REQUEST,
            resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
        )
        payload = prepared.payload

        self.assertEqual(
            payload["schema_id"], "agent.run.prepare_request.sequential_trusted_host.v1"
        )
        self.assertEqual(payload["presenter_session_id"], None)
        self.assertEqual(payload["memory_mode"], "disabled")
        self.assertEqual(payload["memory_recall_provider_id"], None)
        self.assertEqual(payload["memory_observe_provider_id"], None)
        self.assertEqual(payload["memory_scope_id"], None)
        self.assertEqual(payload["computer_allowance"], 3)
        self.assertEqual(payload["delegation_lifetime_seconds"], 600)
        self.assertEqual(
            [predicate["predicate_kind"] for predicate in payload["computer_predicates"]],
            ["exact_executable", "advertised_shell", "exact_executable"],
        )
        self.assertEqual(
            [predicate["predicate_ordinal"] for predicate in payload["computer_predicates"]],
            [1, 2, 3],
        )
        self.assertEqual(
            [predicate["approval_requirement"] for predicate in payload["computer_predicates"]],
            ["run_delegated", "per_operation", "per_operation"],
        )
        shell = payload["computer_predicates"][1]
        self.assertEqual(shell["shell_profile_id"], "shell.posix.sh.v1")
        self.assertEqual(shell["executable"], "/bin/sh")
        self.assertEqual(shell["executable_revision"], "sha256:" + ("a" * 64))
        self.assertEqual(shell["dialect_id"], "posix.sh.v1")
        self.assertIs(shell["arbitrary_shell_script"], True)
        self.assertEqual(
            payload["request"],
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": PRIVATE_SEQUENTIAL_REQUEST}],
                "metadata": {},
            },
        )
        self.assertNotIn(PRIVATE_SEQUENTIAL_REQUEST, repr(prepared))

    def test_sequential_memory_cross_product_and_bounds_fail_closed(self) -> None:
        bound = parse_args(
            [
                *self.sequential_invoke_args(
                    memory_mode="bound",
                    computer_allowance="16",
                    delegation_lifetime="3600",
                ),
                "--memory-recall-provider-id",
                "memory.recall",
                "--memory-observe-provider-id",
                "memory.observe",
                "--memory-scope-id",
                "memory.scope",
            ]
        )
        bound_payload = sequential_agent_run_prepare_request_from_args(
            bound,
            request_text=PRIVATE_SEQUENTIAL_REQUEST,
            resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
        ).payload
        self.assertEqual(bound_payload["memory_mode"], "bound")
        self.assertEqual(bound_payload["memory_recall_provider_id"], "memory.recall")
        self.assertEqual(bound_payload["memory_observe_provider_id"], "memory.observe")
        self.assertEqual(bound_payload["memory_scope_id"], "memory.scope")
        self.assertEqual(bound_payload["computer_allowance"], 16)
        self.assertEqual(bound_payload["delegation_lifetime_seconds"], 3600)

        invalid_cases = (
            [*self.sequential_invoke_args(), "--memory-recall-provider-id", "memory.recall"],
            [
                *self.sequential_invoke_args(memory_mode="bound"),
                "--memory-recall-provider-id",
                "memory.recall",
                "--memory-observe-provider-id",
                "memory.observe",
            ],
            [*self.sequential_invoke_args(computer_allowance="0")],
            [*self.sequential_invoke_args(computer_allowance="17")],
            [*self.sequential_invoke_args(delegation_lifetime="0")],
            [*self.sequential_invoke_args(delegation_lifetime="3601")],
            [*self.sequential_invoke_args(), "--exact-executable", "/bin/id", "sometimes"],
        )
        for argv in invalid_cases:
            with self.subTest(argv=argv):
                args = parse_args(argv)
                with self.assertRaises(ValueError):
                    sequential_agent_run_prepare_request_from_args(
                        args,
                        request_text=PRIVATE_SEQUENTIAL_REQUEST,
                        resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
                    )

        no_predicate_args = parse_args(self.sequential_invoke_args(include_predicate=False))
        with self.assertRaises(ValueError):
            sequential_agent_run_prepare_request_from_args(
                no_predicate_args,
                request_text=PRIVATE_SEQUENTIAL_REQUEST,
                resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
            )

        too_many_predicates = self.sequential_invoke_args(include_predicate=False)
        for ordinal in range(17):
            too_many_predicates.extend(
                ["--exact-executable", f"/bin/tool-{ordinal}", "run_delegated"]
            )
        with self.assertRaises(ValueError):
            sequential_agent_run_prepare_request_from_args(
                parse_args(too_many_predicates),
                request_text=PRIVATE_SEQUENTIAL_REQUEST,
                resource_reference=SEQUENTIAL_RESOURCE_REFERENCE,
            )

    def test_sequential_invoke_reads_only_stdin_and_never_echoes_request(self) -> None:
        class _BinaryStdin:
            def __init__(self, value: bytes) -> None:
                self.buffer = io.BytesIO(value)

        request = f"{PRIVATE_SEQUENTIAL_REQUEST} café".encode()
        with patch("sys.stdin", _BinaryStdin(request)):
            code, stdout, stderr = self.run_cli(self.sequential_invoke_args())
        self.assertEqual((code, stdout), (1, ""))
        self.assertEqual(stderr, "Sequential agent run invocation is unavailable.\n")
        self.assertNotIn(PRIVATE_SEQUENTIAL_REQUEST, stderr)

        invalid_requests = (
            b"",
            b"x" * 1_048_577,
            (b"a" * 1_048_575) + "é".encode(),
            b"\xff",
            b"\x00" * 174_763,
        )
        for invalid_request in invalid_requests:
            with self.subTest(size=len(invalid_request)):
                with patch("sys.stdin", _BinaryStdin(invalid_request)):
                    code, stdout, stderr = self.run_cli(self.sequential_invoke_args())
                self.assertEqual((code, stdout), (2, ""))
                self.assertEqual(
                    stderr,
                    "Sequential agent run invocation input is invalid.\n",
                )

    def test_sequential_approve_accepts_only_home_and_never_reads_stdin(self) -> None:
        class _ForbiddenStdin:
            def read(self, *args: object, **kwargs: object) -> str:
                del args, kwargs
                raise AssertionError("sequential approval must not read stdin")

        with patch("sys.stdin", _ForbiddenStdin()):
            code, stdout, stderr = self.run_cli(
                ["agent-runs", "sequential-approve", "--home", "/tmp/home"]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "Sequential agent run approval is unavailable.\n")

        code, stdout, stderr = self.run_cli(
            [
                "agent-runs",
                "sequential-approve",
                "--home",
                "/tmp/home",
                "PRIVATE_PACKET_OR_TOKEN",
            ]
        )
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr,
            "branespace: error: unrecognized arguments for sensitive command.\n",
        )
        self.assertNotIn("PRIVATE_", stderr)

    def test_malformed_arguments_do_not_echo_private_values(self) -> None:
        malformed_cases = (
            ["agent-runs", "PRIVATE_UNKNOWN_COMMAND"],
            ["agent-runs", "authority", "PRIVATE_UNKNOWN_OPERATION"],
            [
                *self.invoke_args(Path("/unused"), Path("/unused-plugins")),
                "--provider-override",
                "PRIVATE_PROVIDER_OVERRIDE",
            ],
            [
                "agent-runs",
                "inspect",
                "job-1",
                "--plugin-source-root",
                "PRIVATE_INSPECTION_SOURCE_ROOT",
            ],
            ["agent-runs", "inspect", "job-1", "PRIVATE_EXTRA_MODEL_OUTPUT"],
        )

        for argv in malformed_cases:
            with self.subTest(argv=argv):
                code, stdout, stderr = self.run_cli(argv)

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertEqual(
                    stderr,
                    "branespace: error: unrecognized arguments for sensitive command.\n",
                )
                self.assertNotIn("PRIVATE_", stderr)
                self.assertNotIn(PRIVATE_GOAL, stderr)

    def test_invoke_forwards_only_the_closed_request_and_exact_local_origin(self) -> None:
        app_home = Path("/tmp/agent-run-cli-home")
        source_root = Path("/tmp/agent-run-cli-plugins")
        response = SimpleNamespace(text_outputs=("first output", "second output"))
        result = invocation_result(
            app_home=app_home,
            state="succeeded",
            reason="agent run completed.",
            response_envelope=response,
        )

        with patch(
            "branespace.app.cli.commands.agentic.agents.invoke_agent_run",
            return_value=result,
        ) as invoke:
            code, stdout, stderr = self.run_cli(
                [
                    *self.invoke_args(app_home, source_root, goal_text="first goal"),
                    "--goal-text",
                    "second goal",
                ]
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Agent run: succeeded", stdout)
        self.assertIn("first output", stdout)
        self.assertIn("second output", stdout)
        invoke.assert_called_once_with(
            home=app_home,
            caller_plugin_id=CALLER_PLUGIN_ID,
            request_payload={
                "schema_version": 1,
                "goal": [
                    {"type": "text", "text": "first goal"},
                    {"type": "text", "text": "second goal"},
                ],
                "metadata": {},
            },
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(source_root,),
        )

    def test_non_success_invoke_is_nonzero_and_never_prints_provider_output(self) -> None:
        cases = (
            ("failed", "PRIVATE_RAW_FAILURE", "agent run failed."),
            (
                "handler_missing",
                "PRIVATE_HANDLER_DETAIL",
                "agent run handler is unavailable.",
            ),
            (
                "outcome_unknown",
                "PRIVATE_RAW_COMMIT_ERROR",
                "agent run durable outcome is unknown.",
            ),
        )
        for state, private_reason, expected_reason in cases:
            with self.subTest(state=state):
                result = invocation_result(
                    app_home=Path("/tmp/agent-run-cli-home"),
                    state=state,
                    reason=private_reason,
                    response_envelope=SimpleNamespace(
                        text_outputs=(PRIVATE_MODEL_OUTPUT,),
                    ),
                )
                with patch(
                    "branespace.app.cli.commands.agentic.agents.invoke_agent_run",
                    return_value=result,
                ):
                    code, stdout, stderr = self.run_cli(
                        self.invoke_args(
                            Path("/tmp/agent-run-cli-home"),
                            Path("/tmp/agent-run-cli-plugins"),
                        )
                    )

                self.assertEqual(code, 1)
                self.assertEqual(stderr, "")
                self.assertIn(f"Agent run: {state}", stdout)
                self.assertIn(f"reason: {expected_reason}", stdout)
                self.assertIn("output_text: none", stdout)
                self.assertNotIn(private_reason, stdout)
                self.assertNotIn(PRIVATE_MODEL_OUTPUT, stdout)
                self.assertNotIn(PRIVATE_GOAL, stdout)

    def test_invoke_without_caller_is_direct_local_operator_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, source_root = self.prepare_fixture(root, behavior="success")
            self.grant_model_authority(app_home, source_root)
            argv = self.invoke_args(app_home, source_root, goal_text="direct goal")
            caller_index = argv.index("--caller-plugin-id")
            del argv[caller_index : caller_index + 2]

            code, stdout, stderr = self.run_cli(argv)

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Agent run: succeeded", stdout)
            self.assertIn("initiator_kind: local_operator", stdout)
            self.assertIn("initiator_id: local.node.operator", stdout)
            self.assertIn("caller_plugin_id: none", stdout)
            self.assertIn("leaf model output", stdout)
            job_id = output_value(stdout, "job_id")
            job = next(
                job for job in read_jobs(database_path(app_home), limit=20) if job.id == job_id
            )

        self.assertEqual(job.payload["schema_id"], "agent.run.job_metadata.v2")
        self.assertEqual(job.payload["initiator"]["kind"], "local_operator")

    def test_empty_goal_is_rejected_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / "missing-home"

            code, stdout, stderr = self.run_cli(
                self.invoke_args(app_home, root / "plugins", goal_text="")
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Agent run: payload_invalid", stdout)
            self.assertIn("output_text: none", stdout)
            self.assertFalse(app_home.exists())

    def test_command_failures_are_fixed_and_do_not_echo_exception_details(self) -> None:
        app_home = Path("/tmp/agent-run-cli-home")
        source_root = Path("/tmp/agent-run-cli-plugins")
        cases = (
            (
                "branespace.app.cli.commands.agentic.agents.invoke_agent_run",
                self.invoke_args(app_home, source_root),
                "Agent run invocation failed.\n",
            ),
            (
                "branespace.app.cli.sequential.sequential_agent_runs.inspect_agent_run_by_profile",
                ["agent-runs", "inspect", "job-1", "--home", str(app_home)],
                "Agent run inspection failed.\n",
            ),
            (
                "branespace.app.cli.commands.agentic.agents.grant_agent_run_authority",
                self.agent_authority_args("grant", app_home, source_root),
                "Agent run authority grant failed.\n",
            ),
            (
                "branespace.app.cli.commands.agentic.agents.revoke_agent_run_authority",
                self.agent_authority_args("revoke", app_home, source_root),
                "Agent run authority revoke failed.\n",
            ),
        )
        for target, argv, expected_stderr in cases:
            with (
                self.subTest(target=target),
                patch(
                    target,
                    side_effect=RuntimeError("PRIVATE_EXCEPTION_DETAIL"),
                ),
            ):
                code, stdout, stderr = self.run_cli(argv)

                self.assertEqual(code, 1)
                self.assertEqual(stdout, "")
                self.assertEqual(stderr, expected_stderr)
                self.assertNotIn("PRIVATE_EXCEPTION_DETAIL", stderr)

    def test_authority_grant_and_revoke_are_exact_and_preserve_model_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root = self.prepare_fixture(Path(tmpdir), behavior="success")
            self.grant_model_authority(app_home, source_root)

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                self.agent_authority_args("grant", app_home, source_root)
            )

            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")
            self.assertIn("Agent run authority grant: active", grant_stdout)
            self.assertIn(
                f"command_name: {AGENT_RUN_AUTHORITY_GRANT_COMMAND}",
                grant_stdout,
            )
            self.assertIn(f"command_origin: {LOCAL_CLI_COMMAND_ORIGIN}", grant_stdout)
            self.assertIn(f"caller_plugin_id: {CALLER_PLUGIN_ID}", grant_stdout)
            self.assertIn(f"agent_provider_id: {AGENT_PROVIDER_ID}", grant_stdout)
            self.assertIn(f"model_provider_id: {MODEL_PROVIDER_ID}", grant_stdout)
            self.assertIn(f"selected_model_id: {MODEL_ID}", grant_stdout)
            self.assertIn(f"execution_profile: {AGENT_RUN_EXECUTION_PROFILE}", grant_stdout)

            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(
                self.agent_authority_args("revoke", app_home, source_root)
            )

            self.assertEqual(revoke_code, 0, revoke_stdout + revoke_stderr)
            self.assertEqual(revoke_stderr, "")
            self.assertIn("Agent run authority revoke: revoked", revoke_stdout)
            self.assertIn(
                f"command_name: {AGENT_RUN_AUTHORITY_REVOKE_COMMAND}",
                revoke_stdout,
            )
            self.assertIn("grant_found: yes", revoke_stdout)
            self.assertIn("already_revoked: no", revoke_stdout)

            with closing(connect_database(database_path(app_home))) as connection:
                records = SQLiteScopedPermissionGrantStore(connection).list_grants()
            by_capability = {record.capability_name: record for record in records}
            self.assertEqual(
                set(by_capability), {AGENT_RUN_CAPABILITY_NAME, MODEL_INFER_CAPABILITY_NAME}
            )
            self.assertEqual(by_capability[AGENT_RUN_CAPABILITY_NAME].status.value, "revoked")
            self.assertEqual(by_capability[MODEL_INFER_CAPABILITY_NAME].status.value, "active")
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

            regrant_code, regrant_stdout, regrant_stderr = self.run_cli(
                self.agent_authority_args("grant", app_home, source_root)
            )

            self.assertEqual(regrant_code, 0, regrant_stdout + regrant_stderr)
            self.assertEqual(regrant_stderr, "")
            self.assertIn("reactivated: yes", regrant_stdout)
            self.assertEqual(read_jobs(database_path(app_home), limit=20), ())

    def test_success_and_fresh_process_inspection_are_durable_content_free_and_read_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root = self.prepare_authorized_fixture(
                Path(tmpdir),
                behavior="success",
            )

            invoke_code, invoke_stdout, invoke_stderr = self.run_cli(
                self.invoke_args(app_home, source_root)
            )

            self.assertEqual(invoke_code, 0, invoke_stdout + invoke_stderr)
            self.assertEqual(invoke_stderr, "")
            self.assertIn("Agent run: succeeded", invoke_stdout)
            self.assertIn("leaf model output", invoke_stdout)
            job_id = output_value(invoke_stdout, "job_id")
            before = database_path(app_home).read_bytes()

            inspect_code, inspect_stdout, inspect_stderr = self.run_fresh_cli(
                ["agent-runs", "inspect", job_id, "--home", str(app_home)]
            )

            self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
            self.assertEqual(inspect_stderr, "")
            self.assertIn("Agent run inspection: completed", inspect_stdout)
            self.assertIn(
                "reason: agent run completed with canonical durable facts.", inspect_stdout
            )
            self.assertIn("job_state: completed", inspect_stdout)
            self.assertIn("run_state: completed", inspect_stdout)
            self.assertIn("move_state: completed", inspect_stdout)
            self.assertNotIn("relation_id: none", inspect_stdout)
            self.assertNotIn("outer_trace_event_id: none", inspect_stdout)
            self.assertIn("failure_closure_event_id: none", inspect_stdout)
            self.assertIn("validation_error_count: 0", inspect_stdout)
            self.assertNotIn(PRIVATE_GOAL, inspect_stdout)
            self.assertNotIn("leaf model output", inspect_stdout)
            self.assertNotIn("output_text", inspect_stdout)
            self.assertEqual(database_path(app_home).read_bytes(), before)

    def test_failed_run_has_nonzero_exit_and_fresh_inspection_has_no_private_content(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root = self.prepare_authorized_fixture(
                Path(tmpdir),
                behavior="raise",
            )

            invoke_code, invoke_stdout, invoke_stderr = self.run_cli(
                self.invoke_args(app_home, source_root)
            )

            self.assertEqual(invoke_code, 1, invoke_stdout + invoke_stderr)
            self.assertEqual(invoke_stderr, "")
            self.assertIn("Agent run: failed", invoke_stdout)
            self.assertIn("reason: agent_provider_failed", invoke_stdout)
            self.assertIn("output_text: none", invoke_stdout)
            self.assertNotIn(PRIVATE_GOAL, invoke_stdout)
            self.assertNotIn("private provider detail", invoke_stdout)
            self.assertNotIn("leaf model output", invoke_stdout)
            job_id = output_value(invoke_stdout, "job_id")
            before = database_path(app_home).read_bytes()

            inspect_code, inspect_stdout, inspect_stderr = self.run_fresh_cli(
                ["agent-runs", "inspect", job_id, "--home", str(app_home)]
            )

            self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
            self.assertEqual(inspect_stderr, "")
            self.assertIn("Agent run inspection: failed", inspect_stdout)
            self.assertIn("reason: agent_provider_failed", inspect_stdout)
            self.assertIn("job_state: failed", inspect_stdout)
            self.assertIn("run_state: failed", inspect_stdout)
            self.assertIn("move_state: failed", inspect_stdout)
            self.assertNotIn("failure_closure_event_id: none", inspect_stdout)
            self.assertIn("validation_error_count: 0", inspect_stdout)
            self.assertNotIn(PRIVATE_GOAL, inspect_stdout)
            self.assertNotIn("private provider detail", inspect_stdout)
            self.assertNotIn("leaf model output", inspect_stdout)
            self.assertNotIn("output_text", inspect_stdout)
            self.assertEqual(database_path(app_home).read_bytes(), before)

    def test_invalid_inspection_is_nonzero_read_only_and_does_not_create_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            code, stdout, stderr = self.run_fresh_cli(
                ["agent-runs", "inspect", "missing-job", "--home", str(app_home)]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Agent run inspection: unavailable", stdout)
            self.assertIn("reason: database_missing", stdout)
            self.assertIn("validation_error_count: 1", stdout)
            self.assertFalse(app_home.exists())

    def test_sequential_inspection_forwards_page_and_prints_exact_contract_json(self) -> None:
        sequential = SequentialAgentRunInspection(
            classification="invalid",
            reason_code="structural_invalid",
            record=None,
        )
        dispatched = ProfileAwareAgentRunInspectionResult(
            app_home=Path("/tmp/sequential-inspection-home"),
            job_id="job-1",
            profile_kind=AgentRunInspectionProfileKind.SEQUENTIAL,
            execution_profile="agent.run.sequential.trusted_host.v1",
            legacy_inspection=None,
            sequential_inspection=sequential,
            reason_code=None,
        )
        with patch(
            "branespace.app.cli.sequential.sequential_agent_runs.inspect_agent_run_by_profile",
            return_value=dispatched,
        ) as inspect:
            code, stdout, stderr = self.run_cli(
                [
                    "agent-runs",
                    "inspect",
                    "job-1",
                    "--home",
                    "/tmp/sequential-inspection-home",
                    "--after-sequence",
                    "9",
                    "--page-limit",
                    "17",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        self.assertEqual(
            json.loads(stdout),
            {
                "schema_id": "agent.run.sequential.inspection.v1",
                "schema_version": 1,
                "classification": "invalid",
                "reason_code": "structural_invalid",
                "record": None,
            },
        )
        inspect.assert_called_once_with(
            home=Path("/tmp/sequential-inspection-home"),
            job_id="job-1",
            after_sequence=9,
            page_limit=17,
        )

    def test_inspection_rejects_page_bounds_before_storage(self) -> None:
        invalid_pages = (
            ("-1", "1"),
            (str(1 << 63), "1"),
            ("0", "0"),
            ("0", "257"),
            ("PRIVATE_PAGE", "1"),
        )
        for after_sequence, page_limit in invalid_pages:
            with (
                self.subTest(
                    after_sequence=after_sequence,
                    page_limit=page_limit,
                ),
                patch(
                    "branespace.app.cli.sequential.sequential_agent_runs.inspect_agent_run_by_profile"
                ) as inspect,
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "agent-runs",
                        "inspect",
                        "job-1",
                        "--home",
                        "/tmp/home",
                        "--after-sequence",
                        after_sequence,
                        "--page-limit",
                        page_limit,
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertEqual(stderr, "Agent run inspection failed.\n")
            self.assertNotIn("PRIVATE_PAGE", stderr)
            inspect.assert_not_called()

    def test_inspection_sanitizes_unknown_state_reason_ids_and_error_details(self) -> None:
        result = AgentRunInspectionResult(
            app_home=Path("/tmp/agent-run-cli-home"),
            job_id="PRIVATE_JOB\nINJECTED_LINE",
            inspection_state="PRIVATE_STATE",
            inspection_reason="PRIVATE_DATABASE_EXCEPTION",
            agent_run_invocation_id=None,
            run_id=None,
            move_id=None,
            child_model_invocation_id=None,
            job_state=None,
            run_state=None,
            move_state=None,
            relation_id=None,
            outer_trace_event_id=None,
            failure_closure_event_id=None,
            errors=("PRIVATE_ERROR_DETAIL",),
        )
        dispatched = ProfileAwareAgentRunInspectionResult(
            app_home=result.app_home,
            job_id=result.job_id,
            profile_kind=AgentRunInspectionProfileKind.LEGACY,
            execution_profile=AGENT_RUN_EXECUTION_PROFILE,
            legacy_inspection=result,
            sequential_inspection=None,
            reason_code=None,
        )
        with patch(
            "branespace.app.cli.sequential.sequential_agent_runs.inspect_agent_run_by_profile",
            return_value=dispatched,
        ):
            code, stdout, stderr = self.run_cli(
                ["agent-runs", "inspect", "job-1", "--home", "/tmp/home"]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        self.assertIn("Agent run inspection: invalid", stdout)
        self.assertIn("reason: agent_lifecycle_invalid", stdout)
        self.assertIn("job_id: invalid", stdout)
        self.assertIn("validation_error_count: 1", stdout)
        self.assertNotIn("PRIVATE_", stdout)
        self.assertNotIn("INJECTED_LINE", stdout)

    def prepare_fixture(self, root: Path, *, behavior: str) -> tuple[Path, Path]:
        app_home = root / ".branespace"
        source_root = root / "plugins"
        write_fixture_plugins(source_root, behavior=behavior)
        init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(init_code, 0, init_stdout + init_stderr)
        self.assertEqual(init_stderr, "")
        activate_fixture_plugins(app_home, source_root)
        return app_home, source_root

    def prepare_authorized_fixture(
        self,
        root: Path,
        *,
        behavior: str,
    ) -> tuple[Path, Path]:
        app_home, source_root = self.prepare_fixture(root, behavior=behavior)
        self.grant_model_authority(app_home, source_root)
        code, stdout, stderr = self.run_cli(
            self.agent_authority_args("grant", app_home, source_root)
        )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        return app_home, source_root

    def grant_model_authority(self, app_home: Path, source_root: Path) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "model-inference",
                "authority",
                "grant",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(source_root),
                "--caller-plugin-id",
                AGENT_PLUGIN_ID,
                "--provider-id",
                MODEL_PROVIDER_ID,
                "--model-id",
                MODEL_ID,
            ]
        )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")

    def invoke_args(
        self,
        app_home: Path,
        source_root: Path,
        *,
        goal_text: str = PRIVATE_GOAL,
    ) -> list[str]:
        return [
            "agent-runs",
            "invoke",
            "--home",
            str(app_home),
            "--plugin-source-root",
            str(source_root),
            "--caller-plugin-id",
            CALLER_PLUGIN_ID,
            "--agent-provider-id",
            AGENT_PROVIDER_ID,
            "--model-provider-id",
            MODEL_PROVIDER_ID,
            "--model-id",
            MODEL_ID,
            "--goal-text",
            goal_text,
        ]

    def sequential_invoke_args(
        self,
        *,
        memory_mode: str = "disabled",
        computer_allowance: str = "3",
        delegation_lifetime: str = "600",
        include_predicate: bool = True,
    ) -> list[str]:
        arguments = [
            "agent-runs",
            "sequential-invoke",
            "--home",
            "/tmp/sequential-agent-run-home",
            "--plugin-source-root",
            "/tmp/sequential-agent-run-plugins",
            "--agent-provider-id",
            "ai.example.agent.sequential",
            "--model-provider-id",
            "ai.example.model.local",
            "--model-id",
            "model.example",
            "--memory-mode",
            memory_mode,
            "--computer-cwd",
            "/tmp",
            "--computer-allowance",
            computer_allowance,
            "--delegation-lifetime-seconds",
            delegation_lifetime,
        ]
        if include_predicate:
            arguments.extend(["--exact-executable", "/usr/bin/printf", "run_delegated"])
        return arguments

    def agent_authority_args(
        self,
        operation: str,
        app_home: Path,
        source_root: Path,
    ) -> list[str]:
        return [
            "agent-runs",
            "authority",
            operation,
            "--home",
            str(app_home),
            "--plugin-source-root",
            str(source_root),
            "--caller-plugin-id",
            CALLER_PLUGIN_ID,
            "--agent-provider-id",
            AGENT_PROVIDER_ID,
            "--model-provider-id",
            MODEL_PROVIDER_ID,
            "--model-id",
            MODEL_ID,
            "--actor-id",
            "local-user",
        ]

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = int(exc.code)
        return code, stdout.getvalue(), stderr.getvalue()

    def run_fresh_cli(self, argv: list[str]) -> tuple[int, str, str]:
        completed = subprocess.run(
            [sys.executable, "-m", "branespace", *argv],
            cwd=PROJECT_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        return completed.returncode, completed.stdout, completed.stderr


def invocation_result(
    *,
    app_home: Path,
    state: str,
    reason: str,
    response_envelope: object | None,
) -> AgentRunInvocationResult:
    return AgentRunInvocationResult(
        app_home=app_home,
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="allowed",
        initiator_kind="plugin",
        initiator_id=CALLER_PLUGIN_ID,
        caller_plugin_id=CALLER_PLUGIN_ID,
        requested_agent_provider_id=AGENT_PROVIDER_ID,
        requested_model_provider_id=MODEL_PROVIDER_ID,
        selected_model_id=MODEL_ID,
        invocation_state=state,
        invocation_reason=reason,
        agent_run_invocation_id="agent-invocation-1",
        job_id="job-1",
        run_id="run-1",
        move_id="move-1",
        child_model_invocation_id="model-invocation-1",
        response_envelope=response_envelope,
        trace_event_id="event-1",
        trace_event_sequence=1,
    )


def output_value(stdout: str, label: str) -> str:
    prefix = f"{label}: "
    values = [line.removeprefix(prefix) for line in stdout.splitlines() if line.startswith(prefix)]
    if len(values) != 1 or values[0] in {"none", "invalid"}:
        raise AssertionError(f"expected one concrete {label}, found {values!r}")
    return values[0]


if __name__ == "__main__":
    unittest.main()
