from __future__ import annotations

import copy
import os
import pickle
import select
import signal
import sys
import threading
import time
import unittest
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorManager,
    ComputerProviderSupervisorOutcomeUnknownError,
    ComputerProviderSupervisorUnavailableError,
)
from branespace.app.runtime.computer_supervisor_recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.runtime.plugin_runtime_artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
    seal_computer_execution_binding,
    seal_computer_execution_direct_policy,
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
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
    if handler_raises:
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
import inspect
import os
import sys
import time

from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer_resources import ComputerExecutionResponse
from branespace.kernel.domain.permissions import RiskClass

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


def _exact_custody(proxy: object):
    return object.__getattribute__(proxy, "_custody")


def _wait_for_exact_custody_terminal(proxy: object, *, timeout_seconds: float = 2.0):
    custody = _exact_custody(proxy)
    deadline = time.monotonic() + timeout_seconds
    while True:
        observation = custody.observe_nohang()
        if observation.is_terminal:
            return observation
        if time.monotonic() >= deadline:
            raise AssertionError("supervised child did not reach exact terminal custody")
        time.sleep(0.005)


def _read_fork_child_result(process_id: int, descriptor: int) -> bytes:
    readable, _, _ = select.select((descriptor,), (), (), 2)
    if not readable:
        os.kill(process_id, signal.SIGKILL)
        os.waitpid(process_id, 0)
        raise AssertionError("fork child did not reject copied supervisor state promptly")
    result = os.read(descriptor, 128)
    _, status = os.waitpid(process_id, 0)
    if status != 0:
        raise AssertionError("fork child did not exit cleanly after supervisor rejection")
    return result


class ComputerProviderSupervisorTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_ready_fork_copy_rejects_before_inherited_lock_and_parent_invokes_once(self) -> None:
        fixture = _SupervisorFixture()
        lock_acquired = threading.Event()
        release_lock = threading.Event()
        holder = None
        manager = None
        process_id = None
        reader = None
        writer = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            proxy_lock = object.__getattribute__(proxy, "_lock")

            def hold_proxy_lock() -> None:
                with proxy_lock:
                    lock_acquired.set()
                    release_lock.wait(2)

            holder = threading.Thread(target=hold_proxy_lock)
            holder.start()
            self.assertTrue(lock_acquired.wait(1))
            reader, writer = os.pipe()
            process_id = os.fork()
            if process_id == 0:
                os.close(reader)
                result = b"raw-child-failure"
                try:
                    proxy.freeze_for_operation(_OPERATION_ID)
                except ComputerProviderSupervisorUnavailableError:
                    result = b"rejected"
                os.write(writer, result)
                os.close(writer)
                os._exit(0)
            os.close(writer)
            writer = None
            try:
                self.assertEqual(_read_fork_child_result(process_id, reader), b"rejected")
                process_id = None
            finally:
                os.close(reader)
                reader = None
            release_lock.set()
            holder.join(2)
            self.assertFalse(holder.is_alive())

            lease = proxy.freeze_for_operation(_OPERATION_ID)
            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )
            self.assertEqual(response.outcome, "completed")
        finally:
            release_lock.set()
            if holder is not None:
                holder.join(2)
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            for descriptor in (reader, writer):
                if descriptor is not None:
                    with suppress(OSError):
                        os.close(descriptor)
            if manager is not None:
                manager.close()
            fixture.close()

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_frozen_fork_copy_is_unknown_while_parent_lease_remains_single_use(self) -> None:
        fixture = _SupervisorFixture()
        manager = None
        process_id = None
        reader = None
        writer = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            reader, writer = os.pipe()
            process_id = os.fork()
            if process_id == 0:
                os.close(reader)
                result = b"raw-child-failure"
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except ComputerProviderSupervisorOutcomeUnknownError:
                    result = b"rejected"
                os.write(writer, result)
                os.close(writer)
                os._exit(0)
            os.close(writer)
            writer = None
            try:
                self.assertEqual(_read_fork_child_result(process_id, reader), b"rejected")
                process_id = None
            finally:
                os.close(reader)
                reader = None

            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )
            self.assertEqual(response.outcome, "completed")
        finally:
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            for descriptor in (reader, writer):
                if descriptor is not None:
                    with suppress(OSError):
                        os.close(descriptor)
            if manager is not None:
                manager.close()
            fixture.close()

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_sleeping_fork_child_cannot_retain_endpoints_or_delay_parent_close(self) -> None:
        fixture = _SupervisorFixture()
        manager = None
        process_id = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            process_id = os.fork()
            if process_id == 0:
                time.sleep(2)
                os._exit(0)

            started = time.monotonic()
            manager.close()

            self.assertLess(time.monotonic() - started, 1)
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
            observed, _ = os.waitpid(process_id, os.WNOHANG)
            self.assertEqual(observed, 0)
            os.kill(process_id, signal.SIGKILL)
            os.waitpid(process_id, 0)
            process_id = None
        finally:
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            if manager is not None:
                manager.close()
            fixture.close()

    @unittest.skipUnless(hasattr(os, "fork"), "requires POSIX fork")
    def test_launch_through_registration_is_serialized_against_fork_snapshot(self) -> None:
        fixture = _SupervisorFixture()
        manager = None
        entered_launch = threading.Event()
        permit_launch = threading.Event()
        proxies: list[object] = []
        failures: list[BaseException] = []
        process_id = None
        from branespace.app.runtime import computer_supervisor as supervisor_module

        exact_inner_launch = supervisor_module._launch_worker_with_fork_gate_held

        def delayed_inner_launch(*args, **kwargs):
            entered_launch.set()
            if not permit_launch.wait(2):
                raise RuntimeError("launch serialization test timed out")
            return exact_inner_launch(*args, **kwargs)

        def launch() -> None:
            try:
                if manager is None:
                    raise RuntimeError("launch manager is unavailable")
                proxies.append(
                    manager.launch(
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )
                )
            except BaseException as exc:
                failures.append(exc)

        launch_thread = threading.Thread(target=launch)
        release_thread = threading.Thread(
            target=lambda: (time.sleep(0.1), permit_launch.set()),
        )
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with patch.object(
                supervisor_module,
                "_launch_worker_with_fork_gate_held",
                side_effect=delayed_inner_launch,
            ):
                launch_thread.start()
                self.assertTrue(entered_launch.wait(1))
                release_thread.start()
                started = time.monotonic()
                process_id = os.fork()
                if process_id == 0:
                    os._exit(0)
                os.waitpid(process_id, 0)
                process_id = None
                elapsed = time.monotonic() - started
                launch_thread.join(2)
                release_thread.join(2)
            self.assertGreater(elapsed, 0.08)
            self.assertFalse(launch_thread.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(proxies), 1)
        finally:
            permit_launch.set()
            if process_id is not None:
                with suppress(ProcessLookupError):
                    os.kill(process_id, signal.SIGKILL)
                with suppress(ChildProcessError):
                    os.waitpid(process_id, 0)
            launch_thread.join(2)
            release_thread.join(2)
            if manager is not None:
                manager.close()
            fixture.close()

    def test_clean_exec_handshake_and_single_use_round_trip(self) -> None:
        fixture = _SupervisorFixture()
        launched_arguments: list[tuple[str, ...]] = []
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            from branespace.app.runtime import computer_supervisor as supervisor_module

            exact_popen = supervisor_module.subprocess.Popen

            def record_clean_exec(arguments, *args, **kwargs):
                launched_arguments.append(tuple(arguments))
                return exact_popen(arguments, *args, **kwargs)

            with patch.object(
                supervisor_module.subprocess,
                "Popen",
                side_effect=record_clean_exec,
            ):
                proxy = manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            self.assertEqual(
                launched_arguments[0][:4],
                (sys.executable, "-I", "-m", "branespace.app.runtime.computer_supervisor_worker"),
            )
            self.assertFalse(hasattr(proxy, "_process"))
            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    proxy,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            self.assertTrue(
                manager.recognizes_exact_frozen_lease(
                    lease,
                    operation_id=_OPERATION_ID,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )

            exact_request_revalidator = (
                supervisor_module.revalidate_computer_execution_request_against_limits
            )
            with patch.object(
                supervisor_module,
                "revalidate_computer_execution_request_against_limits",
                wraps=exact_request_revalidator,
            ) as request_revalidator:
                response = lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )

            self.assertEqual(request_revalidator.call_count, 1)
            self.assertEqual(response.outcome, "completed")
            self.assertEqual(response.stdout_bytes, b"ok")
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).is_clean_exit)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_worker_receive_revalidates_request_against_exact_sealed_limits(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            from branespace.app.runtime import computer_supervisor as supervisor_module

            identity = object.__getattribute__(proxy, "_identity")
            request = _request()
            deadline_monotonic_ns = time.monotonic_ns() + 5_000_000_000
            body = supervisor_module._execution_request_body(
                identity=identity,
                operation_id=_OPERATION_ID,
                request=request,
                deadline_monotonic_ns=deadline_monotonic_ns,
                limits=fixture.declaration.limits,
            )
            exact_request_revalidator = (
                supervisor_module.revalidate_computer_execution_request_against_limits
            )
            with (
                patch.object(
                    supervisor_module,
                    "_receive_envelope",
                    return_value=body,
                ),
                patch.object(
                    supervisor_module,
                    "revalidate_computer_execution_request_against_limits",
                    wraps=exact_request_revalidator,
                ) as request_revalidator,
            ):
                operation_id, request_snapshot, deadline, limits = (
                    supervisor_module._receive_execution_request(
                        object(),
                        identity=identity,
                        expected_limits=fixture.declaration.limits,
                        deadline_monotonic_ns=deadline_monotonic_ns,
                    )
                )

            self.assertEqual(request_revalidator.call_count, 1)
            self.assertEqual(operation_id, _OPERATION_ID)
            self.assertEqual(request_snapshot, request)
            self.assertIsNot(request_snapshot, request)
            self.assertEqual(deadline, deadline_monotonic_ns)
            self.assertEqual(limits, fixture.declaration.limits)
            manager.close()
        finally:
            fixture.close()

    def test_valid_response_plus_duplicate_frame_is_outcome_unknown(self) -> None:
        fixture = _SupervisorFixture(duplicate_response=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_response_verification_baseexception_cannot_strand_claimed_reaper(self) -> None:
        from branespace.app.runtime import computer_supervisor as supervisor_module

        for helper_name in ("_wait_for_exact_clean_exit", "_require_exact_control_eof"):
            fixture = _SupervisorFixture()
            manager = None
            try:
                manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
                proxy = manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
                cleanup_complete = object.__getattribute__(proxy, "_cleanup_complete")
                lease = proxy.freeze_for_operation(_OPERATION_ID)

                with (
                    self.subTest(helper_name=helper_name),
                    patch.object(
                        supervisor_module,
                        helper_name,
                        side_effect=KeyboardInterrupt("private-verification-interrupt"),
                    ),
                    self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
                ):
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                self.assertTrue(cleanup_complete.is_set())
                self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
                started = time.monotonic()
                manager.close()
                self.assertLess(time.monotonic() - started, 0.5)
            finally:
                if manager is not None:
                    manager.close()
                fixture.close()

    def test_ready_worker_can_restart_only_from_its_identical_owned_seal(self) -> None:
        fixture = _SupervisorFixture()
        try:
            first_manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            second_manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            first = first_manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            self.assertFalse(
                second_manager.recognizes_exact_ready_proxy(
                    first,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            replacement = first_manager.restart_readiness(first)
            self.assertTrue(
                first_manager.recognizes_exact_ready_proxy(
                    replacement,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                first_manager.restart_readiness(first)
            lease = replacement.freeze_for_operation(_OPERATION_ID)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                replacement.freeze_for_operation(_OPERATION_ID)
            self.assertFalse(
                second_manager.recognizes_exact_frozen_lease(
                    lease,
                    operation_id=_OPERATION_ID,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            first_manager.close()
            second_manager.close()
        finally:
            fixture.close()

    def test_restart_claim_blocks_an_interleaving_operation_freeze(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            restart_claimed = threading.Event()
            permit_relaunch = threading.Event()
            replacement: list[object] = []
            from branespace.app.runtime import computer_supervisor as supervisor_module

            exact_launcher = supervisor_module._launch_worker

            def delayed_launcher(*args, **kwargs):
                restart_claimed.set()
                if not permit_relaunch.wait(2):
                    raise RuntimeError("test relaunch gate timed out")
                return exact_launcher(*args, **kwargs)

            def restart() -> None:
                replacement.append(manager.restart_readiness(proxy))

            with patch.object(supervisor_module, "_launch_worker", side_effect=delayed_launcher):
                restart_thread = threading.Thread(target=restart)
                restart_thread.start()
                self.assertTrue(restart_claimed.wait(2))
                with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                    proxy.freeze_for_operation(_OPERATION_ID)
                permit_relaunch.set()
                restart_thread.join(3)

            self.assertFalse(restart_thread.is_alive())
            self.assertEqual(len(replacement), 1)
            manager.close()
        finally:
            fixture.close()

    def test_worker_resolver_declaration_must_match_the_parent_mounted_value(self) -> None:
        fixture = _SupervisorFixture(resolved_display_label="Drifted label")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            manager.close()
        finally:
            fixture.close()

    def test_parent_launch_rejects_declaration_drift_from_the_mounted_seal(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=_declaration(display_label="Drifted label"),
                )
            manager.close()
        finally:
            fixture.close()

    def test_worker_rejects_resolver_mutation_of_the_registered_handler_code(self) -> None:
        fixture = _SupervisorFixture(mutate_handler_code=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            manager.close()
        finally:
            fixture.close()

    def test_worker_rejects_a_one_argument_handler_with_forged_signature(self) -> None:
        fixture = _SupervisorFixture(forged_handler_signature=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            manager.close()
        finally:
            fixture.close()

    def test_launch_failure_cleanup_never_replaces_fixed_unavailable_error(self) -> None:
        fixture = _SupervisorFixture(forged_handler_signature=True)
        sentinel = "raw-launch-cleanup-sentinel"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            from branespace.app.runtime import computer_supervisor as supervisor_module

            exact_reap = supervisor_module._bounded_reap_exact_process

            def reap_then_fail(process):
                exact_reap(process)
                raise RuntimeError(sentinel)

            with (
                patch.object(
                    supervisor_module,
                    "_bounded_reap_exact_process",
                    side_effect=reap_then_fail,
                ),
                self.assertRaises(ComputerProviderSupervisorUnavailableError) as raised,
            ):
                manager.launch(
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            fixture.close()

    def test_readiness_custody_observation_failure_is_false_or_unavailable_never_raw(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-readiness-poll-sentinel"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = _exact_custody(proxy)
            with patch.object(
                type(custody),
                "observe_nohang",
                side_effect=RuntimeError(sentinel),
            ):
                self.assertFalse(
                    manager.recognizes_exact_ready_proxy(
                        proxy,
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )
                )
                with self.assertRaises(ComputerProviderSupervisorUnavailableError) as raised:
                    proxy.freeze_for_operation(_OPERATION_ID)
                self.assertNotIn(sentinel, str(raised.exception))
                self.assertIsNone(raised.exception.__cause__)
                self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            fixture.close()

    def test_provider_failure_after_dispatch_is_unknown_and_never_retryable(self) -> None:
        fixture = _SupervisorFixture(handler_raises=True)
        sentinel = "private-dispatched-request-sentinel"
        transient_request = ComputerExecutionRequest.from_payload(
            {
                "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                "executable": "/bin/echo",
                "arguments": [sentinel],
                "cwd": "/tmp",
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
                lease.invoke(
                    request=transient_request,
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            traceback = raised.exception.__traceback__
            while traceback is not None:
                if (
                    traceback.tb_frame.f_globals.get("__name__")
                    == "branespace.app.runtime.computer_supervisor"
                ):
                    for value in traceback.tb_frame.f_locals.values():
                        self.assertNotIn(sentinel, repr(value))
                traceback = traceback.tb_next
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            transient_request = None  # type: ignore[assignment]
            fixture.close()

    def test_known_deadline_response_uses_private_cleanup_transport_grace(self) -> None:
        fixture = _SupervisorFixture(late_deadline=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            response = lease.invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 50_000_000,
                limits=fixture.declaration.limits,
            )

            self.assertEqual(response.outcome, "deadline_exceeded")
            manager.close()
        finally:
            fixture.close()

    def test_post_deadline_completed_response_is_never_accepted(self) -> None:
        fixture = _SupervisorFixture(late_completed=True)
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 50_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_valid_response_with_nonzero_worker_teardown_is_unknown(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="nonzero")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_competing_reaper_after_response_is_custody_loss_never_success(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="nonzero")
        reaped_statuses: list[int] = []
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            from branespace.app.runtime import computer_supervisor as supervisor_module

            exact_clean_wait = supervisor_module._wait_for_exact_clean_exit

            def reap_before_supervisor_observation(custody, **kwargs):
                observed_pid, raw_status = os.waitpid(custody.exact_pid, 0)
                self.assertEqual(observed_pid, custody.exact_pid)
                reaped_statuses.append(raw_status)
                return exact_clean_wait(custody, **kwargs)

            with (
                patch.object(
                    supervisor_module,
                    "_wait_for_exact_clean_exit",
                    side_effect=reap_before_supervisor_observation,
                ),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )

            self.assertEqual(len(reaped_statuses), 1)
            self.assertTrue(os.WIFEXITED(reaped_statuses[0]))
            self.assertEqual(os.WEXITSTATUS(reaped_statuses[0]), 9)
            self.assertEqual(_exact_custody(proxy).snapshot().state, "LOST")
            manager.close()
        finally:
            fixture.close()

    def test_plugin_atexit_cannot_change_clean_worker_teardown(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="plugin_atexit_nonzero")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            response = proxy.freeze_for_operation(_OPERATION_ID).invoke(
                request=_request(),
                deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                limits=fixture.declaration.limits,
            )

            self.assertEqual(response.outcome, "completed")
            manager.close()
        finally:
            fixture.close()

    def test_valid_response_with_forced_worker_teardown_is_unknown(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="hang")
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            from branespace.app.runtime import computer_supervisor as supervisor_module

            with (
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 0.05),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.05),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.05),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError),
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            fixture.close()

    def test_frozen_worker_loss_is_unknown_without_replacement(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            custody = _exact_custody(proxy)
            os.kill(custody.exact_pid, signal.SIGTERM)
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            with self.assertRaises(ComputerProviderSupervisorUnavailableError):
                manager.restart_readiness(proxy)
            manager.close()
        finally:
            fixture.close()

    def test_dead_ready_worker_can_restart_before_operation_freeze(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            custody = _exact_custody(proxy)
            os.kill(custody.exact_pid, signal.SIGTERM)
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)

            replacement = manager.restart_readiness(proxy)

            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    replacement,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
            manager.close()
        finally:
            fixture.close()

    def test_parent_channel_close_cancels_callback_and_reaps_worker_boundedly(self) -> None:
        fixture = _SupervisorFixture(cancellation_loop=True)
        result: list[BaseException] = []
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            def invoke() -> None:
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except BaseException as exc:
                    result.append(exc)

            invocation_thread = threading.Thread(target=invoke)
            invocation_thread.start()
            deadline = time.monotonic() + 1
            while object.__getattribute__(proxy, "_state") != "dispatched":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.002)
            time.sleep(0.02)
            started = time.monotonic()
            manager.close()
            invocation_thread.join(3)

            self.assertLess(time.monotonic() - started, 3)
            self.assertFalse(invocation_thread.is_alive())
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
            self.assertEqual(len(result), 1)
            self.assertIsInstance(
                result[0],
                ComputerProviderSupervisorOutcomeUnknownError,
            )
        finally:
            fixture.close()

    def test_post_freeze_validation_failure_consumes_and_scrubs_transient_request(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "private-transient-command-sentinel"
        request = ComputerExecutionRequest.from_payload(
            {
                "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                "executable": "/bin/echo",
                "arguments": [sentinel],
                "cwd": "/tmp",
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)

            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
                lease.invoke(
                    request=request,
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )

            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            traceback = raised.exception.__traceback__
            while traceback is not None:
                if (
                    traceback.tb_frame.f_globals.get("__name__")
                    == "branespace.app.runtime.computer_supervisor"
                ):
                    for value in traceback.tb_frame.f_locals.values():
                        self.assertNotIn(sentinel, repr(value))
                traceback = traceback.tb_next
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                    limits=fixture.declaration.limits,
                )
            manager.close()
        finally:
            request = None  # type: ignore[assignment]
            fixture.close()

    def test_teardown_failure_cannot_replace_the_fixed_post_dispatch_error(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-reap-sentinel"
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            from branespace.app.runtime import computer_supervisor as supervisor_module

            exact_reap = supervisor_module._bounded_reap_exact_process

            def reap_then_fail(process):
                exact_reap(process)
                raise OSError(sentinel)

            with (
                patch.object(
                    supervisor_module,
                    "_bounded_reap_exact_process",
                    side_effect=reap_then_fail,
                ),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised,
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            fixture.close()

    def test_socket_and_close_callback_failures_are_total_and_sanitized(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-close-sentinel"

        class FailingControl:
            def shutdown(self, how: object) -> None:
                del how
                raise RuntimeError(sentinel)

            def close(self) -> None:
                raise RuntimeError(sentinel)

        exact_control = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            exact_control = object.__getattribute__(proxy, "_control")
            object.__setattr__(proxy, "_control", FailingControl())

            def fail_on_closed(value: object) -> None:
                del value
                raise RuntimeError(sentinel)

            object.__setattr__(proxy, "_on_closed", fail_on_closed)
            with self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised:
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            manager.close()
        finally:
            if exact_control is not None:
                exact_control.close()
            fixture.close()

    def test_exact_custody_observation_failure_cannot_escape_teardown(self) -> None:
        fixture = _SupervisorFixture()
        sentinel = "raw-process-sentinel"
        manager = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            from branespace.app.runtime import computer_supervisor as supervisor_module

            with (
                patch.object(
                    supervisor_module,
                    "_WAITPID",
                    side_effect=RuntimeError(sentinel),
                ),
                self.assertRaises(ComputerProviderSupervisorOutcomeUnknownError) as raised,
            ):
                lease.invoke(
                    request=_request(),
                    deadline_monotonic_ns=time.monotonic_ns() - 1,
                    limits=fixture.declaration.limits,
                )
            self.assertNotIn(sentinel, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)
            self.assertEqual(_exact_custody(proxy).snapshot().state, "OWNED_RUNNING")
            self.assertFalse(object.__getattribute__(proxy, "_cleanup_complete").is_set())
            self.assertIs(
                object.__getattribute__(manager, "_proxies").get(id(proxy)),
                proxy,
            )
            manager.close()
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
        finally:
            if manager is not None:
                manager.close()
            fixture.close()

    def test_manager_and_proxy_are_redacted_process_local_and_bounded_on_close(self) -> None:
        fixture = _SupervisorFixture()
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            lease = proxy.freeze_for_operation(_OPERATION_ID)
            self.assertNotIn(_PROVIDER_ID, repr(manager))
            self.assertNotIn(_PROVIDER_ID, repr(proxy))
            for value in (manager, proxy, lease):
                for operation in (
                    lambda value=value: copy.copy(value),
                    lambda value=value: copy.deepcopy(value),
                    lambda value=value: pickle.dumps(value),
                ):
                    with (
                        self.subTest(value=value, operation=operation),
                        self.assertRaises(TypeError),
                    ):
                        operation()
            manager.close()
            self.assertTrue(_wait_for_exact_custody_terminal(proxy).was_host_reaped)
        finally:
            fixture.close()

    def test_manager_close_signals_thirteen_workers_before_one_aggregate_reap_bound(self) -> None:
        fixture = _SupervisorFixture(teardown_mode="hang")
        manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
        proxies = []
        threads: list[threading.Thread] = []
        results: list[BaseException] = []
        from branespace.app.runtime import computer_supervisor as supervisor_module

        try:
            for _ in range(13):
                proxies.append(
                    manager.launch(
                        recipe=fixture.recipe,
                        mounted_resource=fixture.mounted,
                        binding=fixture.binding,
                        declaration=fixture.declaration,
                    )
                )
            leases = tuple(proxy.freeze_for_operation(_OPERATION_ID) for proxy in proxies)

            def invoke(lease) -> None:
                try:
                    lease.invoke(
                        request=_request(),
                        deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
                        limits=fixture.declaration.limits,
                    )
                except BaseException as exc:
                    results.append(exc)

            with (
                patch.object(supervisor_module, "_WORKER_GRACEFUL_EXIT_SECONDS", 2.0),
                patch.object(supervisor_module, "_WORKER_TERMINATE_SECONDS", 0.1),
                patch.object(supervisor_module, "_WORKER_KILL_SECONDS", 0.1),
            ):
                threads = [threading.Thread(target=invoke, args=(lease,)) for lease in leases]
                for thread in threads:
                    thread.start()
                deadline = time.monotonic() + 2
                while any(
                    object.__getattribute__(proxy, "_state") != "verifying_response"
                    for proxy in proxies
                ):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.002)
                started = time.monotonic()
                manager.close()
                elapsed = time.monotonic() - started
                for thread in threads:
                    thread.join(3)

            self.assertLess(elapsed, 3)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(len(results), 13)
            self.assertTrue(
                all(
                    isinstance(error, ComputerProviderSupervisorOutcomeUnknownError)
                    for error in results
                )
            )
        finally:
            manager.close()
            for thread in threads:
                thread.join(3)
            fixture.close()


if __name__ == "__main__":
    unittest.main()
