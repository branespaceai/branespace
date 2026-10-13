from __future__ import annotations

import io
import json
import os
import signal
import sys
import tempfile
import threading
import unittest
from contextlib import closing, suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.commands.agentic import computer_executions as computer_cli
from branespace.app.cli.main import main
from branespace.app.cli.sequential.sequential_agent_run_runtime import (
    _SequentialRunLiveSigintControl,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_presenter import (
    LocalSequentialRunResponseConstructionInitialChallengePresenter,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    fence as runtime_fence_service,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    operation as operation_service,
)
from branespace.app.services.agents.runs.sequential.construction.production import (
    execution as production_service,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
)
from branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence import (
    list_shared_quarantining_physical_resource_lock_ids,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from tests.support.agents.sequential.memory_runtime import _MEMORY_SCOPE_ID
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    COMPUTER_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
    _copy_contract_stewards,
    _copy_response_construction_provider,
    _write_agent_plugin,
    _write_computer_plugin,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
    _write_model_provider,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID, _provider_id
from tests.support.models.embedding_provider import _copy_contract_steward
from tests.support.models.inference_provider import grant_scoped_model_infer
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin
from tests.system.agents.runs.local_access.test_sequential_cli_controls import (
    _collect_until_child_exit,
    _read_until_approval,
    _read_until_resource_selection,
    _wait_for_presenter_input_gate,
)

_PRIVATE_LINK = "https://private.example/secret"
_PUBLIC_RESPONSE = f"before {_PRIVATE_LINK} after"
_HANDLER_SOURCE = f"""def handle(request, context):
    return {{'schema_version': 1, 'output': [{{'type': 'text', 'text': {_PUBLIC_RESPONSE!r}}}]}}
"""


class _AttemptStream(io.BytesIO):
    def __init__(self) -> None:
        super().__init__()
        self.write_calls = 0
        self.flush_calls = 0

    def write(self, value: bytes) -> int:
        self.write_calls += 1
        return super().write(value)

    def flush(self) -> None:
        self.flush_calls += 1
        super().flush()


class _BinaryStdout:
    def __init__(self) -> None:
        self.buffer = _AttemptStream()
        self.text = io.StringIO()

    def write(self, value: str) -> int:
        return self.text.write(value)

    def flush(self) -> None:
        self.text.flush()


class SequentialResponseConstructionCliRealRuntimeTests(unittest.TestCase):
    def test_real_main_zero_stage_makes_one_canonical_disclosure_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))
            stdout = _BinaryStdout()
            stderr = io.StringIO()
            stdin = SimpleNamespace(buffer=io.BytesIO(b"zero-stage goal"))

            with (
                patch("sys.stdin", stdin),
                patch("sys.stdout", stdout),
                patch("sys.stderr", stderr),
                patch.object(
                    computer_cli,
                    "_select_current_generation_resource",
                    return_value=0,
                ),
                patch.object(
                    LocalSequentialRunResponseConstructionInitialChallengePresenter,
                    "present",
                    return_value=True,
                ),
            ):
                exit_code = main(
                    [
                        *_cli_arguments(app_home, source_root),
                        "--response-construction",
                    ]
                )

            result = _sole_canonical_result(stdout.buffer.getvalue())
            self.assertEqual(exit_code, 0)
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(stdout.text.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(result["state"], "succeeded")
            self.assertEqual(
                result["disclosure"]["blocks"],
                [{"type": "text", "text": _PUBLIC_RESPONSE}],
            )
            self._assert_durable_completion(app_home)

    def test_real_projected_withholding_is_emitted_once_and_fully_acknowledged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))
            stdout = _BinaryStdout()
            stderr = io.StringIO()
            stdin = SimpleNamespace(buffer=io.BytesIO(b"withheld after strict success"))
            owners: list[object] = []
            fences: list[object] = []
            open_owner = production_service._open_local_cli_sequential_response_construction_production_execution_owner
            open_fence = (
                runtime_fence_service._open_local_cli_sequential_response_construction_runtime_fence
            )

            def capture_owner() -> object:
                owner = open_owner()
                owners.append(owner)
                return owner

            def capture_fence() -> object:
                fence = open_fence()
                fences.append(fence)
                return fence

            with (
                patch("sys.stdin", stdin),
                patch("sys.stdout", stdout),
                patch("sys.stderr", stderr),
                patch.object(
                    computer_cli,
                    "_select_current_generation_resource",
                    return_value=0,
                ),
                patch.object(
                    LocalSequentialRunResponseConstructionInitialChallengePresenter,
                    "present",
                    return_value=True,
                ),
                patch.object(
                    operation_service,
                    "_seal_operation_plan",
                    side_effect=RuntimeError("injected operation preparation failure"),
                ),
                patch.object(
                    production_service,
                    "_open_local_cli_sequential_response_construction_production_execution_owner",
                    side_effect=capture_owner,
                ),
                patch.object(
                    runtime_fence_service,
                    "_open_local_cli_sequential_response_construction_runtime_fence",
                    side_effect=capture_fence,
                ),
            ):
                exit_code = main(
                    [
                        *_cli_arguments(app_home, source_root),
                        "--response-construction",
                    ]
                )

            result = _sole_canonical_result(stdout.buffer.getvalue())
            self.assertEqual(exit_code, 1)
            self.assertEqual(result["state"], "disclosure_withheld")
            self.assertEqual(result["disclosure_disposition"], "withheld")
            self.assertIsNone(result["disclosure"])
            self.assertNotIn(_PRIVATE_LINK.encode("utf-8"), stdout.buffer.getvalue())
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(
                stderr.getvalue(),
                "Sequential agent response disclosure was withheld.\n",
            )
            self.assertEqual(len(owners), 1)
            self.assertEqual(len(fences), 1)
            owner = owners[0]
            fence = fences[0]
            self.assertEqual(owner._result_destination._state, "acknowledged")
            self.assertIsNone(owner._result_destination._result)
            self.assertTrue(fence._acknowledged)
            self.assertIsNone(fence._binding)
            self._assert_durable_completion(app_home)

    def test_sticky_live_control_failure_withholds_unopened_construction_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))

            exit_code, result, stdout, stderr, settle_calls = _invoke_with_control_failure(
                app_home,
                source_root,
                presenter_approved=True,
            )

            self.assertEqual(exit_code, 1)
            self.assertEqual(result["state"], "disclosure_withheld")
            self.assertIsNone(result["disclosure"])
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(settle_calls, 1)
            self.assertEqual(
                stderr.getvalue(),
                "Sequential agent response disclosure was withheld.\n",
            )
            self.assertNotIn(_PRIVATE_LINK.encode("utf-8"), stdout.buffer.getvalue())
            self._assert_durable_completion(app_home)

    def test_sticky_live_control_failure_preserves_exact_projected_terminal(self) -> None:
        failing_handler = "def handle(request, context):\n    raise RuntimeError('PRIVATE')\n"
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(
                Path(temporary),
                handler_source=failing_handler,
            )

            with self.assertLogs(
                "branespace.app.runtime.agent_worker.diagnostics", level="WARNING"
            ) as diagnostics:
                exit_code, result, stdout, stderr, settle_calls = _invoke_with_control_failure(
                    app_home,
                    source_root,
                    presenter_approved=True,
                )

            self.assertEqual(exit_code, 1)
            self.assertEqual(result["state"], "failed")
            self.assertIs(result["lifecycle_present"], True)
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(settle_calls, 1)
            self.assertEqual(stderr.getvalue(), "")
            self.assertNotIn(b"PRIVATE", stdout.buffer.getvalue())
            self.assertEqual(len(diagnostics.records), 1)
            diagnostic = diagnostics.records[0].getMessage()
            self.assertRegex(
                diagnostic,
                rf"^agent_worker_failure run={result['run_id']} reason=worker_failed "
                r"exception_families=RuntimeError worker_sites=plugin\[\d+\]:2$",
            )
            self.assertNotIn("PRIVATE", diagnostic)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                jobs = SQLiteRuntimeStore(connection).list_jobs()
                self.assertEqual(len(jobs), 1)
                self.assertIs(jobs[0].state, JobState.FAILED)
                self.assertEqual(
                    tuple(
                        tuple(row) for row in connection.execute("PRAGMA quick_check").fetchall()
                    ),
                    (("ok",),),
                )

    def test_sticky_live_control_failure_preserves_known_prelifecycle_denial(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))

            exit_code, result, stdout, stderr, settle_calls = _invoke_with_control_failure(
                app_home,
                source_root,
                presenter_approved=False,
            )

            self.assertEqual(exit_code, 1)
            self.assertEqual(result["state"], "approval_denied")
            self.assertIs(result["lifecycle_present"], False)
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(settle_calls, 1)
            self.assertEqual(stderr.getvalue(), "")
            with closing(connect_existing_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteRuntimeStore(connection).list_jobs(), ())
                self.assertEqual(
                    tuple(
                        tuple(row) for row in connection.execute("PRAGMA quick_check").fetchall()
                    ),
                    (("ok",),),
                )

    def test_live_control_start_return_loss_closes_thread_and_preproduction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))
            stdout = _BinaryStdout()
            stderr = io.StringIO()
            stdin = SimpleNamespace(buffer=io.BytesIO(b"control-start-loss goal"))
            original_start = _SequentialRunLiveSigintControl.start

            def start_then_interrupt(control: _SequentialRunLiveSigintControl) -> None:
                original_start(control)
                raise KeyboardInterrupt

            with (
                patch("sys.stdin", stdin),
                patch("sys.stdout", stdout),
                patch("sys.stderr", stderr),
                patch.object(
                    computer_cli,
                    "_select_current_generation_resource",
                    return_value=0,
                ),
                patch.object(
                    _SequentialRunLiveSigintControl,
                    "start",
                    start_then_interrupt,
                ),
            ):
                exit_code = main(
                    [
                        *_cli_arguments(app_home, source_root),
                        "--response-construction",
                    ]
                )

            result = _sole_canonical_result(stdout.buffer.getvalue())
            self.assertEqual(exit_code, 1)
            self.assertEqual(result["state"], "unavailable")
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(stderr.getvalue(), "")
            self.assertFalse(
                any(
                    thread.name == "branespace-sequential-run-sigint" and thread.is_alive()
                    for thread in threading.enumerate()
                )
            )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteRuntimeStore(connection).list_jobs(), ())
                self.assertEqual(
                    tuple(
                        tuple(row) for row in connection.execute("PRAGMA quick_check").fetchall()
                    ),
                    (("ok",),),
                )

    def test_sigint_during_session_initialization_dispatches_once_after_live_publication(
        self,
    ) -> None:
        from branespace.app.services.agents.runs.sequential.construction.session import (
            initialization as session_initialization,
        )

        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))
            stdout = _BinaryStdout()
            stderr = io.StringIO()
            stdin = SimpleNamespace(buffer=io.BytesIO(b"initialization-interrupt goal"))
            previous_handler = signal.getsignal(signal.SIGINT)
            initializer_name = "_initialize_approved_sequential_response_construction_agent_session"
            original_initialize = getattr(session_initialization, initializer_name)
            initialize_calls = 0

            def interrupt_then_initialize(*arguments: object, **keywords: object):
                nonlocal initialize_calls
                initialize_calls += 1
                if initialize_calls == 1:
                    os.kill(os.getpid(), signal.SIGINT)
                return original_initialize(*arguments, **keywords)

            with (
                patch("sys.stdin", stdin),
                patch("sys.stdout", stdout),
                patch("sys.stderr", stderr),
                patch.object(
                    computer_cli,
                    "_select_current_generation_resource",
                    return_value=0,
                ),
                patch.object(
                    LocalSequentialRunResponseConstructionInitialChallengePresenter,
                    "present",
                    return_value=True,
                ),
                patch.object(
                    session_initialization,
                    initializer_name,
                    side_effect=interrupt_then_initialize,
                ),
            ):
                exit_code = main(
                    [
                        *_cli_arguments(app_home, source_root),
                        "--response-construction",
                    ]
                )

            result = _sole_canonical_result(stdout.buffer.getvalue())
            self.assertEqual(exit_code, 1)
            self.assertEqual(
                (result["state"], result["reason_code"]), ("cancelled", "operator_cancelled")
            )
            self.assertEqual(initialize_calls, 1)
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(stderr.getvalue(), "")
            self.assertIs(signal.getsignal(signal.SIGINT), previous_handler)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                jobs = runtime.list_jobs()
                self.assertEqual(len(jobs), 1)
                runs = runtime.list_runs_for_job(jobs[0].id)
                self.assertEqual(len(runs), 1)
                cancellation_events = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,)
                )
                reservation_count = connection.execute(
                    "SELECT COUNT(*) FROM computer_execution_physical_resource_reservations"
                ).fetchone()[0]
            self.assertIs(jobs[0].state, JobState.CANCELLED)
            self.assertIs(runs[0].state, RunState.CANCELLED)
            self.assertEqual(len(cancellation_events), 1)
            self.assertEqual(reservation_count, 0)

    @unittest.skipUnless(
        sys.platform == "darwin" and hasattr(os, "forkpty"),
        "native response-construction CLI proof requires macOS forkpty",
    )
    def test_public_forkpty_provider_stage_transforms_before_one_stdout_result(self) -> None:
        if not _forkpty_controlling_terminal_available():
            self.skipTest("the execution sandbox denies the forkpty child /dev/tty")
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root = _build_response_cli_fixture(Path(temporary))
            arguments = [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "branespace",
                *_cli_arguments(app_home, source_root),
                "--response-construction",
                "--response-operator-provider-id",
                RESPONSE_CONSTRUCTION_PROVIDER_ID,
            ]

            child_pid, terminal_master = os.forkpty()
            if child_pid == 0:
                try:
                    os.execv(sys.executable, arguments)
                except BaseException:
                    os._exit(127)

            wait_status: int | None = None
            output = b""
            try:
                os.write(terminal_master, b"provider-stage goal\n\x04")
                resource_output, resource_reference = _read_until_resource_selection(
                    terminal_master
                )
                _wait_for_presenter_input_gate()
                os.write(terminal_master, b"select " + resource_reference + b"\n")
                approval_output, approval_phrase = _read_until_approval(terminal_master)
                _wait_for_presenter_input_gate()
                os.write(terminal_master, approval_phrase + b"\n")
                wait_status, remaining_output = _collect_until_child_exit(
                    child_pid,
                    terminal_master,
                )
                output = resource_output + approval_output + remaining_output
            finally:
                if wait_status is None:
                    with suppress(ProcessLookupError):
                        os.kill(child_pid, signal.SIGKILL)
                    with suppress(ChildProcessError):
                        os.waitpid(child_pid, 0)
                with suppress(OSError):
                    os.close(terminal_master)

            self.assertTrue(os.WIFEXITED(wait_status), output.decode("utf-8", "replace"))
            self.assertEqual(os.WEXITSTATUS(wait_status), 0, output.decode("utf-8", "replace"))
            results = _canonical_results(output)
            self.assertEqual(len(results), 1, output.decode("utf-8", "replace"))
            result = results[0]
            self.assertEqual(result["state"], "succeeded")
            self.assertEqual(
                result["disclosure"]["blocks"],
                [{"type": "text", "text": "before [link removed] after"}],
            )
            self.assertNotIn(_PRIVATE_LINK.encode("utf-8"), output)
            self._assert_durable_completion(app_home)

    def _assert_durable_completion(self, app_home: Path) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            jobs = runtime.list_jobs()
            self.assertEqual(len(jobs), 1)
            runs = runtime.list_runs_for_job(jobs[0].id)
            self.assertEqual(len(runs), 1)
            reservation_count = connection.execute(
                "SELECT COUNT(*) FROM computer_execution_physical_resource_reservations"
            ).fetchone()[0]
            quarantining_locks = list_shared_quarantining_physical_resource_lock_ids(connection)
            quick_check = connection.execute("PRAGMA quick_check").fetchall()
            foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()

        self.assertIs(jobs[0].state, JobState.COMPLETED)
        self.assertIs(runs[0].state, RunState.COMPLETED)
        self.assertEqual(reservation_count, 0)
        self.assertEqual(quarantining_locks, ())
        self.assertEqual(tuple(tuple(row) for row in quick_check), (("ok",),))
        self.assertEqual(foreign_key_failures, [])


def _build_response_cli_fixture(
    root: Path,
    *,
    handler_source: str = _HANDLER_SOURCE,
) -> tuple[Path, Path]:
    app_home = initialized_home(root)
    source_root = (root / "plugins").resolve()
    model_log = root / "model-calls.log"
    _copy_contract_steward(source_root)
    _copy_contract_stewards(source_root)
    _write_model_provider(source_root, model_call_log=model_log)
    _write_agent_plugin(
        source_root,
        handler_source=handler_source,
        handler_name="handle",
    )
    _write_computer_plugin(
        source_root,
        response_payload={"schema_version": 1, "outcome": "launch_failed"},
    )
    _copy_response_construction_provider(source_root)
    for plugin_id in (
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.computer_resources",
        MODEL_PROVIDER_PLUGIN_ID,
        COMPUTER_PLUGIN_ID,
        AGENT_PLUGIN_ID,
        RESPONSE_CONSTRUCTION_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)
    grant_scoped_model_infer(
        app_home,
        caller_plugin_id=AGENT_PLUGIN_ID,
        provider_id=MODEL_INFER_PROVIDER_ID,
        provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        model_id=RETENTION_MODEL_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    return app_home, source_root


def _build_bound_response_cli_fixture(
    root: Path,
    *,
    handler_source: str,
) -> tuple[Path, Path, tuple[Path, Path]]:
    root = root.expanduser().resolve()
    fixture, _model_log = _build_dependency_fixture(
        root,
        with_memory_provider_database=True,
        synchronous_memory_handlers=True,
        with_retention_settings=True,
    )
    app_home = fixture.app_home
    source_root = fixture.source_root
    _copy_contract_stewards(source_root)
    _write_agent_plugin(
        source_root,
        handler_source=handler_source,
        handler_name="handle",
    )
    _write_computer_plugin(
        source_root,
        response_payload={"schema_version": 1, "outcome": "launch_failed"},
    )
    _copy_response_construction_provider(source_root)
    for plugin_id in (
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.computer_resources",
        COMPUTER_PLUGIN_ID,
        AGENT_PLUGIN_ID,
        RESPONSE_CONSTRUCTION_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)
    for caller_plugin_id in (AGENT_PLUGIN_ID, PROVIDER_ONE_PLUGIN_ID):
        grant_scoped_model_infer(
            app_home,
            caller_plugin_id=caller_plugin_id,
            provider_id=MODEL_INFER_PROVIDER_ID,
            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
            model_id=RETENTION_MODEL_ID,
            provider_class="deterministic_test",
            data_egress_class="none",
            connection_type_id=None,
        )
    return app_home, source_root, fixture.call_logs


def _cli_arguments(
    app_home: Path,
    source_root: Path,
    *,
    memory_mode: str = "disabled",
) -> list[str]:
    arguments = [
        "agent-runs",
        "sequential-invoke",
        "--home",
        str(app_home),
        "--plugin-source-root",
        str(source_root),
        "--agent-provider-id",
        AGENT_PROVIDER_ID,
        "--model-provider-id",
        MODEL_INFER_PROVIDER_ID,
        "--model-id",
        RETENTION_MODEL_ID,
        "--memory-mode",
        memory_mode,
    ]
    if memory_mode == "bound":
        arguments.extend(
            (
                "--memory-recall-provider-id",
                _provider_id(1, "recall"),
                "--memory-observe-provider-id",
                _provider_id(1, "observe"),
                "--memory-scope-id",
                _MEMORY_SCOPE_ID,
            )
        )
    arguments.extend(
        (
            "--computer-cwd",
            "/tmp",
            "--exact-executable",
            "/bin/printf",
            "run_delegated",
            "--computer-allowance",
            "1",
            "--delegation-lifetime-seconds",
            "300",
        )
    )
    return arguments


def _invoke_with_control_failure(
    app_home: Path,
    source_root: Path,
    *,
    presenter_approved: bool,
) -> tuple[int, dict[str, object], _BinaryStdout, io.StringIO, int]:
    stdout = _BinaryStdout()
    stderr = io.StringIO()
    stdin = SimpleNamespace(buffer=io.BytesIO(b"sticky-control-failure goal"))
    original_settle = _SequentialRunLiveSigintControl.settle
    settle_calls = 0

    def settle_then_report_failure(control: _SequentialRunLiveSigintControl) -> bool:
        nonlocal settle_calls
        settle_calls += 1
        original_settle(control)
        return True

    with (
        patch("sys.stdin", stdin),
        patch("sys.stdout", stdout),
        patch("sys.stderr", stderr),
        patch.object(
            computer_cli,
            "_select_current_generation_resource",
            return_value=0,
        ),
        patch.object(
            LocalSequentialRunResponseConstructionInitialChallengePresenter,
            "present",
            return_value=presenter_approved,
        ),
        patch.object(
            _SequentialRunLiveSigintControl,
            "settle",
            settle_then_report_failure,
        ),
    ):
        exit_code = main(
            [
                *_cli_arguments(app_home, source_root),
                "--response-construction",
            ]
        )
    return (
        exit_code,
        _sole_canonical_result(stdout.buffer.getvalue()),
        stdout,
        stderr,
        settle_calls,
    )


def _canonical_results(output: bytes) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    for line in output.decode("utf-8", "strict").splitlines():
        stripped = line.strip()
        if not stripped.startswith("{") or not stripped.endswith("}"):
            continue
        decoded = json.loads(stripped)
        if (
            type(decoded) is dict
            and decoded.get("schema_id") == "agent.run.sequential.command_result.v2"
        ):
            results.append(decoded)
    return results


def _forkpty_controlling_terminal_available() -> bool:
    child_pid, terminal_master = os.forkpty()
    if child_pid == 0:
        try:
            descriptor = os.open("/dev/tty", os.O_RDWR)
            os.close(descriptor)
        except BaseException:
            os._exit(1)
        os._exit(0)
    try:
        _, wait_status = os.waitpid(child_pid, 0)
        return os.WIFEXITED(wait_status) and os.WEXITSTATUS(wait_status) == 0
    finally:
        with suppress(OSError):
            os.close(terminal_master)


def _sole_canonical_result(output: bytes) -> dict[str, object]:
    results = _canonical_results(output)
    if len(results) != 1:
        raise AssertionError(f"expected one canonical result, found {len(results)}")
    return results[0]


if __name__ == "__main__":
    unittest.main()
