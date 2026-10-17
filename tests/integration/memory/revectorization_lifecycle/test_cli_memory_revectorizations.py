from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.cli.main import main
from branespace.app.services.memory.revectorizations import (
    MemoryRevectorizationCancelResult,
    MemoryRevectorizationStartResult,
    MemoryRevectorizationStatusResult,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

APP_HOME = Path("/tmp/brane-memory-revectorization-cli-home")
SOURCE_ROOT_ONE = Path("/tmp/brane-memory-revectorization-cli-plugins-one")
SOURCE_ROOT_TWO = Path("/tmp/brane-memory-revectorization-cli-plugins-two")
MEMORY_PROVIDER_ID = "ai.branespace.fixture.memory.revectorization"
MEMORY_PLUGIN_ID = "ai.branespace.fixture.memory"
MEMORY_SCOPE_ID = "fixture.memory.scope.personal.v1"
EXPECTED_SETTINGS_REVISION = "fixture-memory-settings-revision-v1"
TARGET_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
TARGET_MODEL_ID = "nomic-embed-text-v2-moe:latest"
TARGET_VECTOR_SPACE_DIGEST = "sha256:" + ("a" * 64)
JOB_ID = "11111111-1111-4111-8111-111111111111"
ACTOR_ID = "local-user"


class _MountedRuntimeStub:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def start(self) -> None:
        self.calls.append("runtime.start")

    async def stop(self) -> None:
        self.calls.append("runtime.stop")


class MemoryRevectorizationCliTests(unittest.TestCase):
    def setUp(self):
        self.storage_provider = object()
        selection = patch("branespace.app.cli.commands.agentic.memory.select_core_storage")
        self.addCleanup(selection.stop)
        selected = selection.start().return_value
        selected.conversation_storage.return_value = self.storage_provider
        self.native_vector_layouts = object()
        selected.memory_native_vector_layouts.return_value = self.native_vector_layouts

    def test_help_exposes_only_the_three_dedicated_commands(self) -> None:
        code, stdout, stderr = self.run_cli(["memory", "revectorize", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("start", stdout)
        self.assertIn("cancel", stdout)
        self.assertIn("status", stdout)

        code, stdout, stderr = self.run_cli(["memory", "revectorize", "start", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("--memory-provider-id", stdout)
        self.assertIn("--memory-scope-id", stdout)
        self.assertIn("--expected-settings-revision", stdout)
        self.assertIn("--actor-id", stdout)
        self.assertIn("--home", stdout)
        self.assertIn("--plugin-source-root", stdout)
        for forbidden in (
            "idempotency",
            "target-provider",
            "target-model",
            "command-origin",
            "authority-scope",
            "payload",
        ):
            self.assertNotIn(forbidden, stdout)

        code, stdout, stderr = self.run_cli(["memory", "revectorize", "status", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("job_id", stdout)
        self.assertIn("--home", stdout)
        self.assertNotIn("--plugin-source-root", stdout)
        self.assertNotIn("--actor-id", stdout)

    def test_malformed_arguments_do_not_echo_forbidden_private_values(self) -> None:
        start = self.start_args()
        cases = (
            ["memory", "PRIVATE_UNKNOWN_GROUP"],
            ["memory", "revectorize", "PRIVATE_UNKNOWN_OPERATION"],
            [*start, "--target-provider-id", "PRIVATE_TARGET_OVERRIDE"],
            [*start, "--idempotency-key", "PRIVATE_IDEMPOTENCY_KEY"],
            [
                "memory",
                "revectorize",
                "cancel",
                JOB_ID,
                "--verified-authority-scope",
                "PRIVATE_RAW_AUTHORITY",
            ],
            [
                "memory",
                "revectorize",
                "status",
                JOB_ID,
                "--plugin-source-root",
                "PRIVATE_PLUGIN_ROOT",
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

    def test_start_mounts_starts_drives_queries_and_stops_in_order(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        driver = Mock()

        def load_runtime(**_kwargs: object) -> _MountedRuntimeStub:
            calls.append("runtime.load")
            return runtime

        def start_command(**_kwargs: object) -> MemoryRevectorizationStartResult:
            calls.append("command.start")
            return start_result()

        def build_driver(**_kwargs: object) -> Mock:
            calls.append("driver.build")
            return driver

        def wake_job(**_kwargs: object) -> None:
            calls.append("driver.wake")

        def status_query(**_kwargs: object) -> MemoryRevectorizationStatusResult:
            calls.append("status.read")
            return status_result(job_state="completed")

        driver.wake_job.side_effect = wake_job
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.load_and_mount_plugin_runtime",
                side_effect=load_runtime,
            ) as load,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.start_memory_revectorization_from_local_operator",
                side_effect=start_command,
            ) as start,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground._MemoryRevectorizationDriver",
                side_effect=build_driver,
            ) as driver_type,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.get_memory_revectorization_status",
                side_effect=status_query,
            ) as status,
        ):
            code, stdout, stderr = self.run_cli(self.start_args())

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(
            calls,
            [
                "runtime.load",
                "runtime.start",
                "command.start",
                "driver.build",
                "driver.wake",
                "status.read",
                "runtime.stop",
            ],
        )
        load.assert_called_once_with(
            storage_provider=self.storage_provider,
            home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT_ONE, SOURCE_ROOT_TWO),
        )
        start.assert_called_once_with(
            home=APP_HOME,
            mounted_runtime=runtime,
            memory_provider_id=MEMORY_PROVIDER_ID,
            memory_scope_id=MEMORY_SCOPE_ID,
            expected_settings_revision=EXPECTED_SETTINGS_REVISION,
            plugin_source_roots=(SOURCE_ROOT_ONE, SOURCE_ROOT_TWO),
            actor_id=ACTOR_ID,
        )
        driver_type.assert_called_once_with(
            native_vector_layouts=self.native_vector_layouts,
            app_home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT_ONE, SOURCE_ROOT_TWO),
            mounted_runtime=runtime,
        )
        driver.wake_job.assert_called_once_with(job_id=JOB_ID)
        status.assert_called_once_with(
            storage_provider=self.storage_provider, app_home=APP_HOME, job_id=JOB_ID
        )
        self.assertIn("Memory revectorization start: queued", stdout)
        self.assertIn("Memory revectorization status: found", stdout)
        self.assertIn("job_state: completed", stdout)
        self.assertNotIn("acquisition_generation", stdout)
        self.assertNotIn("private", stdout.lower())
        self.assertNotIn("request_digest", stdout)

    def test_cancel_mounts_starts_drives_queries_and_stops_in_order(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        driver = Mock()

        def load_runtime(**_kwargs: object) -> _MountedRuntimeStub:
            calls.append("runtime.load")
            return runtime

        def cancel_command(**_kwargs: object) -> MemoryRevectorizationCancelResult:
            calls.append("command.cancel")
            return cancel_result()

        def build_driver(**_kwargs: object) -> Mock:
            calls.append("driver.build")
            return driver

        def wake_job(**_kwargs: object) -> None:
            calls.append("driver.wake")

        def status_query(**_kwargs: object) -> MemoryRevectorizationStatusResult:
            calls.append("status.read")
            return status_result(job_state="cancelled")

        driver.wake_job.side_effect = wake_job
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.load_and_mount_plugin_runtime",
                side_effect=load_runtime,
            ) as load,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.cancel_memory_revectorization_from_local_operator",
                side_effect=cancel_command,
            ) as cancel,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground._MemoryRevectorizationDriver",
                side_effect=build_driver,
            ) as driver_type,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.get_memory_revectorization_status",
                side_effect=status_query,
            ) as status,
        ):
            code, stdout, stderr = self.run_cli(self.cancel_args())

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(
            calls,
            [
                "command.cancel",
                "runtime.load",
                "runtime.start",
                "driver.build",
                "driver.wake",
                "status.read",
                "runtime.stop",
            ],
        )
        load.assert_called_once_with(
            storage_provider=self.storage_provider,
            home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT_ONE, SOURCE_ROOT_TWO),
        )
        cancel.assert_called_once_with(
            storage_provider=self.storage_provider,
            home=APP_HOME,
            job_id=JOB_ID,
            actor_id=ACTOR_ID,
        )
        driver_type.assert_called_once_with(
            native_vector_layouts=self.native_vector_layouts,
            app_home=APP_HOME,
            plugin_source_roots=(SOURCE_ROOT_ONE, SOURCE_ROOT_TWO),
            mounted_runtime=runtime,
        )
        driver.wake_job.assert_called_once_with(job_id=JOB_ID)
        status.assert_called_once_with(
            storage_provider=self.storage_provider, app_home=APP_HOME, job_id=JOB_ID
        )
        self.assertIn("Memory revectorization cancel: cancel_requested", stdout)
        self.assertIn("Memory revectorization status: found", stdout)
        self.assertIn("job_state: cancelled", stdout)
        self.assertNotIn("acquisition_generation", stdout)
        self.assertNotIn("request_digest", stdout)

    def test_no_generation_still_starts_and_stops_runtime_without_a_driver(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        no_generation = start_result(
            result_state="no_generation",
            result_reason="Memory revectorization has no active generation.",
            job_id=None,
            job_state=None,
        )
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.start_memory_revectorization_from_local_operator",
                return_value=no_generation,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground._MemoryRevectorizationDriver"
            ) as driver_type,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.get_memory_revectorization_status"
            ) as status,
        ):
            code, stdout, stderr = self.run_cli(self.start_args())

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(calls, ["runtime.start", "runtime.stop"])
        driver_type.assert_not_called()
        status.assert_not_called()
        self.assertIn("Memory revectorization start: no_generation", stdout)

    def test_already_failed_cancel_is_a_successful_terminal_noop(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        terminal = cancel_result(
            result_state="already_terminal",
            result_reason="Memory revectorization Job is already terminal.",
            job_state="failed",
            authorization_state="invalidated",
        )
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ) as load,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "cancel_memory_revectorization_from_local_operator",
                return_value=terminal,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "_MemoryRevectorizationDriver"
            ) as driver_type,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "get_memory_revectorization_status"
            ) as status,
        ):
            code, stdout, stderr = self.run_cli(self.cancel_args())

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(calls, [])
        load.assert_not_called()
        driver_type.assert_not_called()
        status.assert_not_called()
        self.assertIn("Memory revectorization cancel: already_terminal", stdout)
        self.assertIn("job_state: failed", stdout)

    def test_status_is_read_only_and_never_loads_or_invokes_plugins(self) -> None:
        found = status_result(job_state="completed")
        with (
            patch(
                "branespace.app.cli.commands.agentic.memory.get_memory_revectorization_status",
                return_value=found,
            ) as status,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.load_and_mount_plugin_runtime",
                side_effect=AssertionError("status must not load plugins"),
            ) as load,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.start_memory_revectorization_from_local_operator",
                side_effect=AssertionError("status must not start work"),
            ) as start,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.cancel_memory_revectorization_from_local_operator",
                side_effect=AssertionError("status must not cancel work"),
            ) as cancel,
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground._MemoryRevectorizationDriver"
            ) as driver_type,
        ):
            code, stdout, stderr = self.run_cli(
                [
                    "memory",
                    "revectorize",
                    "status",
                    JOB_ID,
                    "--home",
                    str(APP_HOME),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        status.assert_called_once_with(
            storage_provider=self.storage_provider, app_home=APP_HOME, job_id=JOB_ID
        )
        load.assert_not_called()
        start.assert_not_called()
        cancel.assert_not_called()
        driver_type.assert_not_called()
        self.assertIn("Memory revectorization status: found", stdout)
        self.assertIn(f"memory_provider_id: {MEMORY_PROVIDER_ID}", stdout)
        self.assertIn(f"target_embedding_model_id: {TARGET_MODEL_ID}", stdout)
        self.assertNotIn("source_vector", stdout)
        self.assertNotIn("binding_digest", stdout)
        self.assertNotIn("acquisition_generation", stdout)

    def test_command_exception_is_fixed_and_runtime_is_stopped(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground.start_memory_revectorization_from_local_operator",
                side_effect=RuntimeError("PRIVATE_PROVIDER_EXCEPTION"),
            ),
        ):
            code, stdout, stderr = self.run_cli(self.start_args())

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "Memory revectorization start failed.\n")
        self.assertNotIn("PRIVATE_PROVIDER_EXCEPTION", stderr)
        self.assertEqual(calls, ["runtime.start", "runtime.stop"])

    def test_start_drive_failure_preserves_the_committed_job_result(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        driver = Mock()
        driver.wake_job.side_effect = RuntimeError("PRIVATE_DRIVE_EXCEPTION")
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "start_memory_revectorization_from_local_operator",
                return_value=start_result(),
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "_MemoryRevectorizationDriver",
                return_value=driver,
            ),
        ):
            code, stdout, stderr = self.run_cli(self.start_args())

        self.assertEqual(code, 1)
        self.assertIn("Memory revectorization start: queued", stdout)
        self.assertIn(f"job_id: {JOB_ID}", stdout)
        self.assertIn("job_state: queued", stdout)
        self.assertEqual(
            stderr,
            "Memory revectorization foreground drive unavailable.\n",
        )
        self.assertNotIn("PRIVATE_DRIVE_EXCEPTION", stdout + stderr)
        self.assertEqual(calls, ["runtime.start", "runtime.stop"])

    def test_cancel_drive_failure_preserves_the_committed_job_result(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        driver = Mock()
        driver.wake_job.side_effect = RuntimeError("PRIVATE_DRIVE_EXCEPTION")
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "cancel_memory_revectorization_from_local_operator",
                return_value=cancel_result(),
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "_MemoryRevectorizationDriver",
                return_value=driver,
            ),
        ):
            code, stdout, stderr = self.run_cli(self.cancel_args())

        self.assertEqual(code, 1)
        self.assertIn("Memory revectorization cancel: cancel_requested", stdout)
        self.assertIn(f"job_id: {JOB_ID}", stdout)
        self.assertIn("job_state: running", stdout)
        self.assertEqual(
            stderr,
            "Memory revectorization foreground drive unavailable.\n",
        )
        self.assertNotIn("PRIVATE_DRIVE_EXCEPTION", stdout + stderr)
        self.assertEqual(calls, ["runtime.start", "runtime.stop"])

    def test_start_interrupt_preserves_the_committed_job_result(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        driver = Mock()
        driver.wake_job.side_effect = KeyboardInterrupt
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "start_memory_revectorization_from_local_operator",
                return_value=start_result(),
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "_MemoryRevectorizationDriver",
                return_value=driver,
            ),
        ):
            code, stdout, stderr = self.run_cli(self.start_args())

        self.assertEqual(code, 1)
        self.assertIn("Memory revectorization start: queued", stdout)
        self.assertIn(f"job_id: {JOB_ID}", stdout)
        self.assertIn("job_state: queued", stdout)
        self.assertEqual(
            stderr,
            "Memory revectorization foreground drive unavailable.\n",
        )
        self.assertEqual(calls, ["runtime.start", "runtime.stop"])

    def test_cancel_interrupt_preserves_the_committed_job_result(self) -> None:
        calls: list[str] = []
        runtime = _MountedRuntimeStub(calls)
        driver = Mock()
        driver.wake_job.side_effect = KeyboardInterrupt
        with (
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "cancel_memory_revectorization_from_local_operator",
                return_value=cancel_result(),
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch(
                "branespace.app.services.memory.revectorizations.operator.foreground."
                "_MemoryRevectorizationDriver",
                return_value=driver,
            ),
        ):
            code, stdout, stderr = self.run_cli(self.cancel_args())

        self.assertEqual(code, 1)
        self.assertIn("Memory revectorization cancel: cancel_requested", stdout)
        self.assertIn(f"job_id: {JOB_ID}", stdout)
        self.assertIn("job_state: running", stdout)
        self.assertEqual(
            stderr,
            "Memory revectorization foreground drive unavailable.\n",
        )
        self.assertEqual(calls, ["runtime.start", "runtime.stop"])

    def start_args(self) -> list[str]:
        return [
            "memory",
            "revectorize",
            "start",
            "--home",
            str(APP_HOME),
            "--plugin-source-root",
            str(SOURCE_ROOT_ONE),
            "--plugin-source-root",
            str(SOURCE_ROOT_TWO),
            "--memory-provider-id",
            MEMORY_PROVIDER_ID,
            "--memory-scope-id",
            MEMORY_SCOPE_ID,
            "--expected-settings-revision",
            EXPECTED_SETTINGS_REVISION,
            "--actor-id",
            ACTOR_ID,
        ]

    def cancel_args(self) -> list[str]:
        return [
            "memory",
            "revectorize",
            "cancel",
            JOB_ID,
            "--home",
            str(APP_HOME),
            "--plugin-source-root",
            str(SOURCE_ROOT_ONE),
            "--plugin-source-root",
            str(SOURCE_ROOT_TWO),
            "--actor-id",
            ACTOR_ID,
        ]

    @staticmethod
    def run_cli(argv: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(sys, "stdout", stdout), patch.object(sys, "stderr", stderr):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = int(exc.code)
        return code, stdout.getvalue(), stderr.getvalue()


def start_result(
    *,
    result_state: str = "queued",
    result_reason: str = "Memory revectorization Job queued.",
    job_id: str | None = JOB_ID,
    job_state: str | None = "queued",
) -> MemoryRevectorizationStartResult:
    return MemoryRevectorizationStartResult(
        app_home=APP_HOME,
        command_name="kernel.memory_revectorizations.start",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        capability_name="memory.revectorize",
        requested_provider_id=MEMORY_PROVIDER_ID,
        memory_scope_id=MEMORY_SCOPE_ID,
        expected_settings_revision=EXPECTED_SETTINGS_REVISION,
        result_state=result_state,
        result_reason=result_reason,
        job_id=job_id,
        job_state=job_state,
    )


def cancel_result(
    *,
    result_state: str = "cancel_requested",
    result_reason: str = "Memory revectorization cancellation requested.",
    job_state: str = "running",
    authorization_state: str = "cancel_requested",
) -> MemoryRevectorizationCancelResult:
    return MemoryRevectorizationCancelResult(
        app_home=APP_HOME,
        command_name="kernel.memory_revectorizations.cancel",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        capability_name="memory.revectorize",
        requested_job_id=JOB_ID,
        requested_provider_id=MEMORY_PROVIDER_ID,
        memory_scope_id=MEMORY_SCOPE_ID,
        result_state=result_state,
        result_reason=result_reason,
        job_id=JOB_ID,
        job_state=job_state,
        authorization_state=authorization_state,
    )


def status_result(*, job_state: str) -> MemoryRevectorizationStatusResult:
    return MemoryRevectorizationStatusResult(
        result_state="found",
        result_reason="Memory revectorization status found.",
        job_id=JOB_ID,
        job_type="memory.revectorize.v1",
        job_state=job_state,
        memory_provider_id=MEMORY_PROVIDER_ID,
        memory_provider_plugin_id=MEMORY_PLUGIN_ID,
        memory_scope_id=MEMORY_SCOPE_ID,
        desired_settings_revision=EXPECTED_SETTINGS_REVISION,
        target_embedding_provider_id=TARGET_PROVIDER_ID,
        target_embedding_model_id=TARGET_MODEL_ID,
        target_vector_space_digest=TARGET_VECTOR_SPACE_DIGEST,
        authorization_state="invalidated",
        created_at="2026-07-18T12:00:00Z",
        updated_at="2026-07-18T12:01:00Z",
    )


if __name__ == "__main__":
    unittest.main()
