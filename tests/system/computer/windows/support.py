"""Disposable Windows supervisor fixtures; no product registration or grant."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.app.runtime.computer.recipe import ComputerSupervisorLaunchRecipe
from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID as STEWARD,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST as DIGEST,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID as CONTRACT,
)
from branespace.kernel.domain.computer.resources.computer_resources import ComputerExecutionRequest
from branespace.kernel.domain.computer.resources.execution_bindings import (
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)

PLUGIN = "ai.branespace.fixture.windows_computer"
PROVIDER = PLUGIN + ".current_user"
OPERATION = "00000000-0000-4000-8000-000000000013"
MANIFEST = "sha256:" + "a" * 64
DECLARATION = {
    "schema_id": COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    "provider_resource_id": "windows_fixture.current_user",
    "provider_principal_revision": "fixture-principal",
    "display_label": "Windows test fixture",
    "target_kind": "local_current_host",
    "platform_family": "windows",
    "platform_release": "10.0",
    "platform_build": "26100",
    "architecture": "x86_64",
    "shell_profiles": [],
    "principal_class": "current_user",
    "trust_class": "trusted_host",
    "containment": "none",
    "affordances": {
        "filesystem": "ambient",
        "network": "ambient",
        "persistence": "ambient",
        "stdin": "eof",
        "pty": "unsupported",
        "streaming": "buffered",
        "background": "unsupported",
        "descendant_lifetime": "unmanaged",
    },
    "limits": {
        "schema_id": COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        "deadline_milliseconds": 120000,
        "stdout_bytes": 786432,
        "stderr_bytes": 786432,
        "argument_count": 128,
        "argument_bytes": 8192,
        "aggregate_argument_bytes": 65536,
        "command_line_limit": 32767,
        "command_line_unit": "utf16_code_units",
        "concurrency": 1,
    },
}


class WindowsSupervisorFixture:
    def __init__(self, *, mode="complete", directory=None):
        self.temporary = TemporaryDirectory(prefix="branespace-supervisor-", dir=directory)
        self.root = Path(self.temporary.name)
        self.allow_registration = self.root / "allow-registration"
        self.startup_checkpoint = self.root / "startup-checkpoint"
        self.invocations = self.root / "invocations"
        self.app_home, self.source = self.root / "home", self.root / "source"
        self.app_home.mkdir()
        self.source.mkdir()
        self.declaration = ComputerResourceDescriptorDeclaration.from_payload(DECLARATION)
        runtime = f"""import os
import sys
import threading
import time
from branespace.plugin_api.contracts.computer.trusted_host_v1 import (
    ComputerResourceDescriptorDeclaration, ComputerExecutionResponse,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
)

def resolve():
    return ComputerResourceDescriptorDeclaration.from_payload({DECLARATION!r})

def execute(request, context):
    with open({str(self.invocations)!r}, "ab") as called:
        called.write(b"x")
    if {mode!r} == "crash":
        os._exit(9)
    if {mode!r} == "cancel":
        while not context.cancellation_requested():
            time.sleep(0.002)
        return ComputerExecutionResponse.from_payload(
            {{"schema_version": 1, "outcome": "cancelled"}}, contract_id={CONTRACT!r})
    return ComputerExecutionResponse.from_payload({{
        "schema_version": 1, "outcome": "completed",
        "termination": {{"kind": "exit_code", "code": 0}},
        "stdout": {{"data_base64": "b2s=", "byte_count": 2, "complete": True}},
        "stderr": {{"data_base64": "", "byte_count": 0, "complete": True}},
    }}, contract_id={CONTRACT!r})

def register(context):
    if {mode!r} == "wait_for_registration":
        with open({str(self.startup_checkpoint)!r}, "xb") as checkpoint:
            checkpoint.write(b"waiting")
        while not os.path.isfile({str(self.allow_registration)!r}):
            time.sleep(0.01)
    if {mode!r} == "malformed_handshake":
        def malformed(stream, identity, *, deadline_monotonic_ns):
            with open({str(self.startup_checkpoint)!r}, "xb") as checkpoint:
                checkpoint.write(b"malformed")
            stream.sendall((2).to_bytes(4, "big") + b"{{}}")
        sys.modules["__main__"]._send_computer_supervisor_handshake = malformed
    if {mode!r} == "register_crash":
        os._exit(9)
    if {mode!r} == "competing_thread":
        threading.Thread(target=time.sleep, args=(10,), daemon=True).start()
    if {mode!r} in ("duplicate", "nonzero", "partial", "reset"):
        owner = sys.modules["__main__"]
        send = owner._send_execution_response
        def changed_send(*args, **kwargs):
            if {mode!r} == "partial":
                args[0].sendall(bytes(2))
                return
            send(*args, **kwargs)
            if {mode!r} == "nonzero":
                os._exit(9)
            if {mode!r} == "reset":
                import socket, struct
                args[0].setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
                args[0].close()
                os._exit(0)
            send(*args, **kwargs)
        owner._send_execution_response = changed_send
    context.provide_capability(provider_id={PROVIDER!r}, capability_name="computer.execute",
        risk_class=COMPUTER_EXECUTE_REQUIRED_RISK_CLASS, handler=execute)
    context.declare_computer_resource_resolver(provider_id={PROVIDER!r}, resolver=resolve)
    context.declare_provider_contract(provider_id={PROVIDER!r}, steward_plugin_id={STEWARD!r},
        contract_id={CONTRACT!r}, contract_digest={DIGEST!r})
"""
        (self.source / "runtime.py").write_text(runtime, encoding="utf-8")
        self.stage = stage_plugin_runtime_artifacts(
            app_home=self.app_home,
            plugin_id=PLUGIN,
            source_root=self.source,
            artifact_paths=("runtime.py",),
        )
        self.mounted = seal_mounted_computer_resource(
            host_generation_id="00000000-0000-4000-8000-000000000012",
            declaration=self.declaration,
            resource_reference="00000000-0000-4000-8000-000000000011",
            provider_id=PROVIDER,
            provider_plugin_id=PLUGIN,
            capability_name="computer.execute",
            risk_class="critical",
            activated_manifest_digest=MANIFEST,
            runtime_artifact_revision=self.stage.runtime_artifact_revision,
            contract_steward_plugin_id=STEWARD,
            contract_id=CONTRACT,
            contract_digest=DIGEST,
            runtime_sidecar_steward_plugin_id=STEWARD,
            runtime_sidecar_contract_id=CONTRACT,
            runtime_sidecar_contract_digest=DIGEST,
            argument_transport_id="windows_create_process_msvcrt",
            host_platform_family="windows",
            host_platform_release="10.0",
            host_platform_build="26100",
            host_architecture="x86_64",
        )
        self.binding = seal_computer_execution_binding(
            mounted_resource=self.mounted,
            policy=seal_computer_execution_direct_policy(limits=self.declaration.limits),
            host_principal_revision="fixture-host-principal",
        )
        self.recipe = ComputerSupervisorLaunchRecipe(
            provider_id=PROVIDER,
            provider_plugin_id=PLUGIN,
            capability_name="computer.execute",
            activated_manifest_digest=MANIFEST,
            runtime_artifact_revision=self.stage.runtime_artifact_revision,
            runtime_artifact_paths=("runtime.py",),
            runtime_entrypoint="runtime:register",
            steward_plugin_id=STEWARD,
            contract_id=CONTRACT,
            contract_digest=DIGEST,
        )

    def launch(self, manager):
        return manager.launch(
            recipe=self.recipe,
            mounted_resource=self.mounted,
            binding=self.binding,
            declaration=self.declaration,
        )

    def request(self):
        return ComputerExecutionRequest.from_payload(
            {
                "schema_version": 1,
                "executable": sys.executable,
                "arguments": [],
                "cwd": str(self.root),
            },
            contract_id=CONTRACT,
        )

    def close(self):
        from tests.integration.extensions.runtime_core.test_plugin_windows_artifacts import (
            _restore_fixture_acl,
        )

        _restore_fixture_acl(self.stage.root_path, ("runtime.py",))
        self.temporary.cleanup()
