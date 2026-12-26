from __future__ import annotations

import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.runtime.plugins.artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)

if TYPE_CHECKING:
    from branespace.app.runtime.computer.proxy import (
        ComputerProviderSupervisorLease,
        ComputerProviderSupervisorProxy,
    )
    from branespace.app.runtime.computer.supervisor import ComputerProviderSupervisorManager
    from branespace.kernel.domain.computer.resources.computer_resources import (
        ComputerExecutionResponse,
    )

_PLUGIN_ID = "ai.branespace.fixture.supervised_computer"
_PROVIDER_ID = "ai.branespace.fixture.supervised_computer.local"
_MANIFEST_DIGEST = "sha256:" + ("a" * 64)
_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000011"
_HOST_GENERATION = "00000000-0000-4000-8000-000000000012"
_OPERATION_ID = "00000000-0000-4000-8000-000000000013"


def _limits() -> ComputerExecutionLimits:
    return ComputerExecutionLimits(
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


def _declaration(
    *, display_label: str = "Local macOS computer"
) -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="fixture-principal-revision",
        display_label=display_label,
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.posix.sh.v1",
                executable="/bin/sh",
                executable_revision="fixture-shell-revision",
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
        limits=_limits(),
    )


def _runtime_source(
    *,
    real_subprocess_execution: bool = False,
    handler_raises: bool = False,
    late_deadline: bool = False,
    late_completed: bool = False,
    cancellation_loop: bool = False,
    teardown_mode: str = "clean",
    mutate_handler_code: bool = False,
    forged_handler_signature: bool = False,
    duplicate_response: bool = False,
    resolved_display_label: str = "Local macOS computer",
) -> str:
    if real_subprocess_execution:
        handler_body = f'''    if context.schema_id != "computer.execute.provider_context.v1":
        raise RuntimeError("bad context")
    if context.operation_id != "{_OPERATION_ID}":
        raise RuntimeError("bad operation context")
    if context.cancellation_requested():
        return ComputerExecutionResponse.from_payload({{
            "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
            "outcome": "cancelled",
        }}, contract_id=CONTRACT_ID)
    remaining_ns = context.deadline_monotonic_ns - time.monotonic_ns()
    if remaining_ns <= 0:
        return ComputerExecutionResponse.from_payload({{
            "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
            "outcome": "deadline_exceeded",
        }}, contract_id=CONTRACT_ID)
    limits = context.limits
    with tempfile.TemporaryFile() as stdout_capture, tempfile.TemporaryFile() as stderr_capture:
        try:
            completed = subprocess.run(
                (request.executable, *request.arguments),
                cwd=request.cwd,
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=stdout_capture,
                stderr=stderr_capture,
                timeout=remaining_ns / 1_000_000_000,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                "real subprocess fixture outcome is unknown after timeout"
            ) from None
        except (OSError, ValueError):
            return ComputerExecutionResponse.from_payload({{
                "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
                "outcome": "launch_failed",
            }}, contract_id=CONTRACT_ID)
        stdout_size = stdout_capture.tell()
        stderr_size = stderr_capture.tell()
        stdout_capture.seek(0)
        stderr_capture.seek(0)
        stdout = stdout_capture.read(limits.stdout_bytes)
        stderr = stderr_capture.read(limits.stderr_bytes)
    stdout_complete = stdout_size <= limits.stdout_bytes
    stderr_complete = stderr_size <= limits.stderr_bytes
    return_code = completed.returncode
    termination = (
        {{"kind": "signal", "code": -return_code}}
        if return_code < 0
        else {{"kind": "exit_code", "code": return_code}}
    )
    return ComputerExecutionResponse.from_payload({{
        "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
        "outcome": (
            "completed"
            if stdout_complete and stderr_complete
            else "output_limit_exceeded"
        ),
        "termination": termination,
        "stdout": {{
            "data_base64": base64.b64encode(stdout).decode("ascii"),
            "byte_count": len(stdout),
            "complete": stdout_complete,
        }},
        "stderr": {{
            "data_base64": base64.b64encode(stderr).decode("ascii"),
            "byte_count": len(stderr),
            "complete": stderr_complete,
        }},
    }}, contract_id=CONTRACT_ID)
'''
    elif handler_raises:
        handler_body = '    raise RuntimeError("private provider failure")\n'
    elif late_completed:
        handler_body = f"""    while time.monotonic_ns() <= context.deadline_monotonic_ns:
        time.sleep(0.002)
    return ComputerExecutionResponse.from_payload({{
        "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
        "outcome": "completed",
        "termination": {{"kind": "exit_code", "code": 0}},
        "stdout": {{"data_base64": "", "byte_count": 0, "complete": True}},
        "stderr": {{"data_base64": "", "byte_count": 0, "complete": True}},
    }}, contract_id=CONTRACT_ID)
"""
    elif late_deadline:
        handler_body = f"""    while time.monotonic_ns() <= context.deadline_monotonic_ns:
        time.sleep(0.002)
    return ComputerExecutionResponse.from_payload({{
        "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
        "outcome": "deadline_exceeded",
        "termination": {{"kind": "exit_code", "code": 0}},
        "stdout": {{"data_base64": "", "byte_count": 0, "complete": True}},
        "stderr": {{"data_base64": "", "byte_count": 0, "complete": True}},
    }}, contract_id=CONTRACT_ID)
"""
    elif cancellation_loop:
        handler_body = f"""    while not context.cancellation_requested():
        time.sleep(0.002)
    return ComputerExecutionResponse.from_payload({{
        "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
        "outcome": "cancelled",
    }}, contract_id=CONTRACT_ID)
"""
    else:
        handler_body = f'''    if context.schema_id != "computer.execute.provider_context.v1":
        raise RuntimeError("bad context")
    if context.operation_id != "{_OPERATION_ID}" or context.cancellation_requested():
        raise RuntimeError("bad operation context")
    return ComputerExecutionResponse.from_payload({{
        "schema_version": {COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION},
        "outcome": "completed",
        "termination": {{"kind": "exit_code", "code": 0}},
        "stdout": {{"data_base64": "b2s=", "byte_count": 2, "complete": True}},
        "stderr": {{"data_base64": "", "byte_count": 0, "complete": True}},
    }}, contract_id=CONTRACT_ID)
'''
    teardown_setup = {
        "clean": "",
        "plugin_atexit_nonzero": "atexit.register(lambda: os._exit(9))",
        "nonzero": """
_exact_send_for_nonzero_teardown = sys.modules["__main__"]._send_execution_response

def _send_then_exit_nonzero(*args, **kwargs):
    _exact_send_for_nonzero_teardown(*args, **kwargs)
    os._exit(9)

sys.modules["__main__"]._send_execution_response = _send_then_exit_nonzero
""",
        "hang": """
_exact_send_for_hanging_teardown = sys.modules["__main__"]._send_execution_response

def _send_then_hang(*args, **kwargs):
    _exact_send_for_hanging_teardown(*args, **kwargs)
    time.sleep(10)

sys.modules["__main__"]._send_execution_response = _send_then_hang
""",
    }[teardown_mode]
    resolver_mutation = (
        "    execute.__code__ = replacement.__code__\n" if mutate_handler_code else ""
    )
    replacement_definition = (
        "\ndef replacement(request, context):\n    raise RuntimeError('mutated handler')\n"
        if mutate_handler_code
        else ""
    )
    forged_definition = ""
    registration_handler = "execute"
    if forged_handler_signature:
        forged_definition = """
def forged_execute(request):
    return request

forged_execute.__signature__ = inspect.Signature(parameters=(
    inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD),
    inspect.Parameter("context", inspect.Parameter.POSITIONAL_OR_KEYWORD),
))
"""
        registration_handler = "forged_execute"
    duplicate_setup = ""
    if duplicate_response:
        duplicate_setup = """
_exact_send_execution_response = sys.modules["__main__"]._send_execution_response

def _send_duplicate_execution_response(*args, **kwargs):
    _exact_send_execution_response(*args, **kwargs)
    _exact_send_execution_response(*args, **kwargs)

sys.modules["__main__"]._send_execution_response = _send_duplicate_execution_response
"""
    return f'''import atexit
import base64
import inspect
import os
import subprocess
import sys
import tempfile
import time

from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import ComputerExecutionResponse
from branespace.kernel.domain.governance.permissions import RiskClass

PROVIDER_ID = "{_PROVIDER_ID}"
CONTRACT_ID = "{COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID}"
{teardown_setup}
{duplicate_setup}

def resolve():
{resolver_mutation}
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="fixture-principal-revision",
        display_label="{resolved_display_label}",
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(ComputerResourceShellProfile(
            shell_profile_id="shell.posix.sh.v1",
            executable="/bin/sh",
            executable_revision="fixture-shell-revision",
            dialect_id="shell.posix.v1",
        ),),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient", network="ambient", persistence="ambient",
            stdin="eof", pty="unsupported", streaming="buffered",
            background="unsupported", descendant_lifetime="unmanaged",
        ),
        limits=ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120000, stdout_bytes=786432,
            stderr_bytes=786432, argument_count=128, argument_bytes=8192,
            aggregate_argument_bytes=65536, command_line_limit=None,
            command_line_unit="none", concurrency=1,
        ),
    )

def execute(request, context):
{handler_body}
{replacement_definition}
{forged_definition}

def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name="computer.execute",
        risk_class=RiskClass.CRITICAL,
        handler={registration_handler},
    )
    context.declare_computer_resource_resolver(provider_id=PROVIDER_ID, resolver=resolve)
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id="{COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID}",
        contract_id=CONTRACT_ID,
        contract_digest="{COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST}",
    )
'''


class _SupervisorFixture:
    def __init__(
        self,
        *,
        real_subprocess_execution: bool = False,
        handler_raises: bool = False,
        late_deadline: bool = False,
        late_completed: bool = False,
        cancellation_loop: bool = False,
        teardown_mode: str = "clean",
        mutate_handler_code: bool = False,
        forged_handler_signature: bool = False,
        duplicate_response: bool = False,
        resolved_display_label: str = "Local macOS computer",
    ) -> None:
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.app_home = self.root / "home"
        self.source_root = self.root / "source"
        self.app_home.mkdir()
        self.source_root.mkdir()
        (self.source_root / "runtime.py").write_text(
            _runtime_source(
                real_subprocess_execution=real_subprocess_execution,
                handler_raises=handler_raises,
                late_deadline=late_deadline,
                late_completed=late_completed,
                cancellation_loop=cancellation_loop,
                teardown_mode=teardown_mode,
                mutate_handler_code=mutate_handler_code,
                forged_handler_signature=forged_handler_signature,
                duplicate_response=duplicate_response,
                resolved_display_label=resolved_display_label,
            ),
            encoding="utf-8",
        )
        staged = stage_plugin_runtime_artifacts(
            app_home=self.app_home,
            plugin_id=_PLUGIN_ID,
            source_root=self.source_root,
            artifact_paths=("runtime.py",),
        )
        self.declaration = _declaration()
        self.mounted = seal_mounted_computer_resource(
            host_generation_id=_HOST_GENERATION,
            declaration=self.declaration,
            resource_reference=_RESOURCE_REFERENCE,
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class="critical",
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=staged.runtime_artifact_revision,
            contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            runtime_sidecar_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            runtime_sidecar_contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
            host_platform_family="macos",
            host_platform_release="15.5",
            host_platform_build="24F74",
            host_architecture="arm64",
        )
        self.binding = seal_computer_execution_binding(
            mounted_resource=self.mounted,
            policy=seal_computer_execution_direct_policy(limits=self.declaration.limits),
            host_principal_revision="fixture-host-principal",
        )
        self.recipe = ComputerSupervisorLaunchRecipe(
            provider_id=_PROVIDER_ID,
            provider_plugin_id=_PLUGIN_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=staged.runtime_artifact_revision,
            runtime_artifact_paths=("runtime.py",),
            runtime_entrypoint="runtime:register",
            steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        )

    def launch(self, manager: ComputerProviderSupervisorManager) -> ComputerProviderSupervisorProxy:
        return manager.launch(
            recipe=self.recipe,
            mounted_resource=self.mounted,
            binding=self.binding,
            declaration=self.declaration,
        )

    def invoke(self, lease: ComputerProviderSupervisorLease) -> ComputerExecutionResponse:
        return lease.invoke(
            request=_request(),
            deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
            limits=self.declaration.limits,
        )

    def close(self) -> None:
        self.temporary.cleanup()


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
            "executable": "/bin/echo",
            "arguments": ["hello"],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )
