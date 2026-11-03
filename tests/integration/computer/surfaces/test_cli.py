from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.commands.agentic import computer_executions as computer_cli
from branespace.app.cli.main import main
from branespace.app.services.computer_executions.approvals.presenter import (
    LocalComputerExecutionPresenterState,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    inspect_computer_resource,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_computer_resource_descriptor,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.computer.surfaces.terminals import _Terminal

STORAGE_PROVIDER = object()
APP_HOME = Path("/tmp/brane-computer-cli-home").resolve()
SOURCE_ROOT_ONE = Path("/tmp/brane-computer-cli-plugins-one")
SOURCE_ROOT_TWO = Path("/tmp/brane-computer-cli-plugins-two")
RESOURCE_ONE = "00000000-0000-4000-8000-000000000001"
RESOURCE_TWO = "00000000-0000-4000-8000-000000000002"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000003"
OPERATION_ID = "00000000-0000-4000-8000-000000000004"


class _Runtime:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls
        self.computer_resources = object()

    async def start(self) -> None:
        self.calls.append("runtime.start")

    async def stop(self) -> None:
        self.calls.append("runtime.stop")


class ComputerExecutionCliTests(unittest.TestCase):
    def test_help_exposes_only_the_accepted_closed_surface(self) -> None:
        code, stdout, stderr = self.run_cli(["computer-resources", "list", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("--home", stdout)
        self.assertIn("--plugin-source-root", stdout)
        for forbidden in (
            "provider",
            "resource-reference",
            "idempotency",
            "approval",
            "token",
            "packet",
        ):
            self.assertNotIn(forbidden, stdout)

        code, stdout, stderr = self.run_cli(["computer-executions", "execute", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        for required in ("--home", "--plugin-source-root", "--executable", "--cwd", "--argument"):
            self.assertIn(required, stdout)
        for forbidden in (
            "provider",
            "resource-reference",
            "idempotency",
            "approval",
            "token",
            "packet",
        ):
            self.assertNotIn(forbidden, stdout)

        code, stdout, stderr = self.run_cli(["computer-executions", "approve", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("--home", stdout)
        self.assertNotIn("--plugin-source-root", stdout)
        self.assertNotIn("stdin", stdout.lower())
        self.assertNotIn("packet", stdout.lower())

        code, stdout, stderr = self.run_cli(["computer-executions", "show", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("operation_id", stdout)
        self.assertIn("--home", stdout)
        self.assertNotIn("--plugin-source-root", stdout)

    def test_malformed_sensitive_arguments_are_fixed_and_never_echoed(self) -> None:
        cases = (
            ["computer-resources", "PRIVATE_UNKNOWN"],
            ["computer-executions", "PRIVATE_UNKNOWN"],
            [*self.execute_args(), "--provider-id", "PRIVATE_PROVIDER"],
            [*self.execute_args(), "--resource-reference", "PRIVATE_RESOURCE"],
            [*self.execute_args(), "--idempotency-key", "PRIVATE_KEY"],
            ["computer-executions", "approve", "--packet", "PRIVATE_PACKET"],
            [
                "computer-executions",
                "show",
                OPERATION_ID,
                "--plugin-source-root",
                "PRIVATE_ROOT",
            ],
        )

        for argv in cases:
            with self.subTest(argv=argv):
                code, stdout, stderr = self.run_cli(argv)

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertEqual(
                    stderr,
                    "branespace: error: unrecognized arguments for sensitive command.\n",
                )
                self.assertNotIn("PRIVATE_", stderr)

    def test_invalid_or_oversized_request_is_rejected_before_runtime_loading(self) -> None:
        cases = (
            self.execute_args(executable="relative"),
            self.execute_args(cwd="relative"),
            self.execute_args(arguments=("x" * 8_193,)),
            self.execute_args(arguments=tuple("x" for _ in range(129))),
        )
        for argv in cases:
            with (
                self.subTest(argv=argv),
                patch(
                    "branespace.app.cli.commands.agentic.computer_executions.load_and_mount_plugin_runtime",
                    side_effect=AssertionError("invalid input must not mount"),
                ) as load,
            ):
                code, stdout, stderr = self.run_cli(argv)

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertEqual(stderr, "Computer execution request is invalid.\n")
                load.assert_not_called()

    def test_execute_mounts_once_requires_exact_selection_and_reuses_one_packet(self) -> None:
        calls: list[str] = []
        runtime = _Runtime(calls)
        terminal = _Terminal(calls, selected_index=1)
        service = Mock()
        packet_payload = {
            "schema_id": "computer.execute.challenge_packet.direct_supervised.v1",
            "challenge_id": CHALLENGE_ID,
            "challenge_token": "PRIVATE_TOKEN_MUST_NOT_BE_PRINTED",
            "resource_reference": RESOURCE_TWO,
            "request": {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["%s", "hello"],
                "cwd": "/tmp",
            },
        }
        challenge_packet = Mock()
        challenge_packet.to_transport_payload.side_effect = lambda: dict(packet_payload)
        prepare_result = SimpleNamespace(challenge_packet=challenge_packet)
        service.prepare_supervised.return_value = object()
        service.execute_supervised.return_value = succeeded_result()
        service.finish_shutdown.return_value = SimpleNamespace(
            state=ComputerExecutionProcessGateShutdownState.COMPLETE
        )
        service.begin_shutdown.side_effect = lambda: calls.append("service.begin_shutdown")
        service.finish_shutdown.side_effect = lambda **_kwargs: (
            calls.append("service.finish_shutdown")
            or SimpleNamespace(state=ComputerExecutionProcessGateShutdownState.COMPLETE)
        )
        service.prepare_supervised.side_effect = lambda _command: (
            calls.append("service.prepare") or object()
        )
        service.execute_supervised.side_effect = lambda _command: (
            calls.append("service.execute") or succeeded_result()
        )
        records = (safe_record(RESOURCE_ONE, "one"), safe_record(RESOURCE_TWO, "two"))

        with (
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.load_and_mount_plugin_runtime",
                side_effect=lambda **_kwargs: calls.append("runtime.load") or runtime,
            ) as load,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.ComputerExecutionProcessGates",
                return_value=object(),
            ) as gates_type,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.DirectSupervisedComputerExecutionService",
                return_value=service,
            ) as service_type,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.list_mounted_computer_resources",
                side_effect=lambda **_kwargs: calls.append("resources.list") or records,
            ) as list_resources,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions."
                "open_local_computer_execution_controlling_terminal",
                return_value=terminal,
            ) as open_terminal,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions._require_prepared_result",
                return_value=prepare_result,
            ),
            patch(
                "branespace.app.cli.commands.agentic.computer_executions."
                "approve_prepared_supervised_computer_execution_from_local_controlling_terminal",
                side_effect=lambda **_kwargs: (
                    calls.append("presenter.approve")
                    or LocalComputerExecutionPresenterState.APPROVED
                ),
            ) as approve,
        ):
            code, stdout, stderr = self.run_cli(self.execute_args())

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(
            calls,
            [
                "runtime.load",
                "runtime.start",
                "resources.list",
                "terminal.open",
                "terminal.select",
                "terminal.close",
                "service.prepare",
                "presenter.approve",
                "service.execute",
                "service.begin_shutdown",
                "service.finish_shutdown",
                "runtime.stop",
            ],
        )
        load.assert_called_once_with(
            storage_provider=STORAGE_PROVIDER,
            home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT_ONE, SOURCE_ROOT_TWO),
        )
        gates_type.assert_called_once_with()
        service_type.assert_called_once_with(
            storage_provider=STORAGE_PROVIDER,
            app_home=APP_HOME,
            catalog=runtime.computer_resources,
            process_gates=gates_type.return_value,
        )
        list_resources.assert_called_once_with(
            storage_provider=STORAGE_PROVIDER,
            home=APP_HOME,
            catalog=runtime.computer_resources,
        )
        open_terminal.assert_called_once_with()
        self.assertEqual(
            terminal.accepted_phrases,
            (
                f"select {RESOURCE_ONE}".encode("ascii"),
                f"select {RESOURCE_TWO}".encode("ascii"),
            ),
        )
        assert terminal.display_bytes is not None
        self.assertIn(RESOURCE_ONE.encode("ascii"), terminal.display_bytes)
        self.assertIn(RESOURCE_TWO.encode("ascii"), terminal.display_bytes)

        prepare_command = service.prepare_supervised.call_args.args[0]
        self.assertIs(type(prepare_command), PrepareSupervisedComputerCommand)
        self.assertEqual(prepare_command.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(prepare_command.authority_scope, f"app_home:{APP_HOME}")
        self.assertEqual(
            prepare_command.prepare_request_payload,
            {
                "schema_id": "computer.execute.prepare_request.direct_supervised.v1",
                "resource_reference": RESOURCE_TWO,
                "request": {
                    "schema_version": 1,
                    "executable": "/bin/printf",
                    "arguments": ["%s", "hello"],
                    "cwd": "/tmp",
                },
            },
        )
        approve.assert_called_once_with(
            storage_provider=STORAGE_PROVIDER,
            app_home=APP_HOME,
            packet_payload=packet_payload,
        )
        execute_command = service.execute_supervised.call_args.args[0]
        self.assertIs(type(execute_command), ExecuteSupervisedComputerCommand)
        self.assertEqual(execute_command.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(execute_command.authority_scope, f"app_home:{APP_HOME}")
        self.assertIsNone(execute_command.idempotency_key)
        self.assertEqual(execute_command.packet_payload, packet_payload)
        service.finish_shutdown.assert_called_once_with(timeout_seconds=5.0)

        output_lines = stdout.splitlines()
        self.assertEqual(len(output_lines), 1)
        self.assertIn('"state":"succeeded"', output_lines[0])
        self.assertNotIn("PRIVATE_TOKEN", stdout)
        self.assertNotIn("plan", stdout)

    def test_execute_failure_still_shuts_service_before_runtime(self) -> None:
        calls: list[str] = []
        runtime = _Runtime(calls)
        terminal = _Terminal(calls, selected_index=0)
        service = Mock()

        def fail_begin_shutdown() -> None:
            calls.append("service.begin_shutdown")
            raise RuntimeError("PRIVATE_BEGIN_SHUTDOWN_FAILURE")

        service.begin_shutdown.side_effect = fail_begin_shutdown
        service.finish_shutdown.side_effect = lambda **_kwargs: (
            calls.append("service.finish_shutdown")
            or SimpleNamespace(state=ComputerExecutionProcessGateShutdownState.COMPLETE)
        )

        def fail_prepare(_command: object) -> object:
            calls.append("service.prepare")
            raise RuntimeError("PRIVATE_FAILURE")

        service.prepare_supervised.side_effect = fail_prepare
        with (
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.DirectSupervisedComputerExecutionService",
                return_value=service,
            ),
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.list_mounted_computer_resources",
                return_value=(safe_record(RESOURCE_ONE, "one"),),
            ),
            patch(
                "branespace.app.cli.commands.agentic.computer_executions."
                "open_local_computer_execution_controlling_terminal",
                return_value=terminal,
            ),
        ):
            code, stdout, stderr = self.run_cli(self.execute_args())

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(
            stderr,
            "Computer execution failed.\nComputer execution shutdown failed.\n",
        )
        self.assertEqual(
            calls,
            [
                "runtime.start",
                "terminal.open",
                "terminal.select",
                "terminal.close",
                "service.prepare",
                "service.begin_shutdown",
                "service.finish_shutdown",
                "runtime.stop",
            ],
        )
        self.assertNotIn("PRIVATE_FAILURE", stderr)

    def test_selection_displays_all_records_but_accepts_only_execution_ready_ones(
        self,
    ) -> None:
        calls: list[str] = []
        terminal = _Terminal(calls, selected_index=0)
        records = (
            safe_record(RESOURCE_ONE, "unavailable", execution_ready=False),
            safe_record(RESOURCE_TWO, "ready"),
        )
        payloads = computer_cli._resource_record_payloads(records)
        with patch(
            "branespace.app.cli.commands.agentic.computer_executions."
            "open_local_computer_execution_controlling_terminal",
            return_value=terminal,
        ):
            selected_index = computer_cli._select_current_generation_resource(
                records=records,
                record_payloads=payloads,
            )

        self.assertEqual(selected_index, 1)
        self.assertEqual(
            terminal.accepted_phrases,
            (f"select {RESOURCE_TWO}".encode("ascii"),),
        )
        assert terminal.display_bytes is not None
        self.assertIn(RESOURCE_ONE.encode("ascii"), terminal.display_bytes)
        self.assertIn(RESOURCE_TWO.encode("ascii"), terminal.display_bytes)

    def test_list_is_diagnostic_and_stops_the_same_mounted_generation(self) -> None:
        calls: list[str] = []
        runtime = _Runtime(calls)
        records = (safe_record(RESOURCE_ONE, "one"),)
        with (
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.load_and_mount_plugin_runtime",
                side_effect=lambda **_kwargs: calls.append("runtime.load") or runtime,
            ),
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.list_mounted_computer_resources",
                side_effect=lambda **_kwargs: calls.append("resources.list") or records,
            ),
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.DirectSupervisedComputerExecutionService"
            ) as service_type,
        ):
            code, stdout, stderr = self.run_cli(
                [
                    "computer-resources",
                    "list",
                    "--home",
                    str(APP_HOME),
                    "--plugin-source-root",
                    str(SOURCE_ROOT_ONE),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(
            calls,
            ["runtime.load", "runtime.start", "resources.list", "runtime.stop"],
        )
        service_type.assert_not_called()
        self.assertIn(RESOURCE_ONE, stdout)
        self.assertNotIn("provider", stdout)

    def test_approve_is_pasted_presenter_only_and_show_is_database_only(self) -> None:
        inspection = SimpleNamespace(
            to_payload=lambda: {
                "schema_id": "computer.execute.operation_inspection.v1",
                "operation": {"operation_id": OPERATION_ID},
            }
        )
        with (
            patch(
                "branespace.app.cli.commands.agentic.computer_executions."
                "approve_supervised_computer_execution_from_local_controlling_terminal",
                return_value=LocalComputerExecutionPresenterState.APPROVED,
            ) as approve,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.inspect_computer_execution_operation",
                return_value=inspection,
            ) as inspect,
            patch(
                "branespace.app.cli.commands.agentic.computer_executions.load_and_mount_plugin_runtime",
                side_effect=AssertionError("approve/show must not mount"),
            ) as load,
        ):
            approve_code, approve_stdout, approve_stderr = self.run_cli(
                ["computer-executions", "approve", "--home", str(APP_HOME)]
            )
            show_code, show_stdout, show_stderr = self.run_cli(
                [
                    "computer-executions",
                    "show",
                    OPERATION_ID,
                    "--home",
                    str(APP_HOME),
                ]
            )

        self.assertEqual(approve_code, 0)
        self.assertEqual(approve_stderr, "")
        self.assertEqual(approve_stdout, '{"state":"approved"}\n')
        approve.assert_called_once_with(app_home=APP_HOME, storage_provider=STORAGE_PROVIDER)
        self.assertEqual(show_code, 0)
        self.assertEqual(show_stderr, "")
        self.assertIn(OPERATION_ID, show_stdout)
        inspect.assert_called_once_with(
            home=APP_HOME, operation_id=OPERATION_ID, storage_provider=STORAGE_PROVIDER
        )
        load.assert_not_called()

    def execute_args(
        self,
        *,
        executable: str = "/bin/printf",
        cwd: str = "/tmp",
        arguments: tuple[str, ...] = ("%s", "hello"),
    ) -> list[str]:
        argv = [
            "computer-executions",
            "execute",
            "--home",
            str(APP_HOME),
            "--plugin-source-root",
            str(SOURCE_ROOT_ONE),
            "--plugin-source-root",
            str(SOURCE_ROOT_TWO),
            "--executable",
            executable,
            "--cwd",
            cwd,
        ]
        for argument in arguments:
            argv.extend(("--argument", argument))
        return argv

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            patch.object(
                computer_cli,
                "select_core_storage",
                return_value=SimpleNamespace(
                    conversation_storage=lambda: STORAGE_PROVIDER, close=Mock()
                ),
            ),
        ):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = int(exc.code)
        return code, stdout.getvalue(), stderr.getvalue()


def safe_record(
    resource_reference: str,
    label: str,
    *,
    execution_ready: bool = True,
):
    limits = ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=120_000,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=None,
        command_line_unit="none",
        concurrency=1,
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id=f"local.current_host.{label}",
        provider_principal_revision=f"principal-revision-{label}",
        display_label=label,
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.posix.sh.v1",
                executable="/bin/sh",
                executable_revision=f"shell-revision-{label}",
                dialect_id="shell.posix.v1",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient",
            network="ambient",
            persistence="ambient",
            stdin="eof",
            pty="unsupported",
            streaming="buffered",
            background="unsupported",
            descendant_lifetime="unmanaged",
        ),
        limits=limits,
    )
    descriptor = seal_computer_resource_descriptor(
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=f"provider.local.fixture.{label}",
        provider_plugin_id=f"ai.branespace.fixture.computer.{label}",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest="sha256:" + ("a" * 64),
        runtime_artifact_revision="sha256:" + ("b" * 64),
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        runtime_sidecar_contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST),
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family="macos",
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )
    return inspect_computer_resource(
        descriptor,
        resource_quarantined=False,
        handler_present=execution_ready,
        supervisor_available=True,
    )


def succeeded_result() -> ComputerExecutionDirectResult:
    response = ComputerExecutionResponse.from_payload(
        {
            "schema_version": 1,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": {"data_base64": "", "byte_count": 0, "complete": True},
            "stderr": {"data_base64": "", "byte_count": 0, "complete": True},
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
    return ComputerExecutionDirectResult(
        schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
        state=ComputerExecutionDirectResultState.SUCCEEDED,
        challenge_id=CHALLENGE_ID,
        operation_id=OPERATION_ID,
        reason_code=None,
        resource_quarantined=False,
        duplicate_state=None,
        provider_response=response,
    )


if __name__ == "__main__":
    unittest.main()
