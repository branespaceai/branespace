from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.commands.agentic import computer_executions as computer_cli
from branespace.app.cli.main import main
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
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    inspect_computer_resource,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_computer_resource_descriptor,
)
from tests.support.computer.resources.descriptors import _declaration, _limits, _shell_profile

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
    limits = _limits()
    declaration = _declaration(
        provider_resource_id=f"local.current_host.{label}",
        provider_principal_revision=f"principal-revision-{label}",
        display_label=label,
        shell_profiles=(_shell_profile(executable_revision=f"shell-revision-{label}"),),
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
