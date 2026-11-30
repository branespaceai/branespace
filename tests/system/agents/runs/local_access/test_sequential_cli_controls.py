from __future__ import annotations

import argparse
import errno
import io
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli.sequential import sequential_agent_run_runtime as runtime_module
from branespace.app.cli.sequential import sequential_agent_runs as cli_module
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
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
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    COMPUTER_PLUGIN_ID,
    _copy_contract_stewards,
    _write_agent_plugin,
    _write_computer_plugin,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _write_model_provider,
)
from tests.support.models.embedding_provider import _copy_contract_steward
from tests.support.models.inference_provider import grant_scoped_model_infer
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin
from tests.system.agents.runs.local_access.test_sequential_cli_runtime import (
    PRIVATE_REQUEST,
    _FakeCancellation,
    _public_success_payload,
    _public_success_result,
    _public_unavailable_payload,
    _public_unavailable_result,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

_NATIVE_TIMEOUT_SECONDS = 45.0
_PRESENTER_HANDOFF_SECONDS = 0.2
_GOAL = "native-sigint-goal-e4a8c712"
_RESOURCE_PATTERN = re.compile(
    rb'"resource_reference":"([0-9a-f-]{36})".*'
    rb"Type exactly: select <resource_reference>\r?\n",
    re.DOTALL,
)
_APPROVAL_PATTERN = re.compile(rb'approval_phrase = "(run [0-9a-f]{16})"')
_HANDLER_SOURCE = """def handle(request, context):
    context.execute_bound_computer(request={
        'schema_version': 1,
        'executable': '/bin/printf',
        'arguments': ['%s', 'first-operation'],
        'cwd': '/tmp',
    })
    base = context.seal_base_blocks(tuple(request['goal']))
    context.invoke_bound_model_inference(layout=base, generation={})
    context.execute_bound_computer(request={
        'schema_version': 1,
        'executable': '/bin/printf',
        'arguments': ['%s', 'forbidden-second-operation'],
        'cwd': '/tmp',
    })
    return {'schema_version': 1, 'output': []}
"""


@unittest.skipUnless(
    sys.platform == "darwin" and hasattr(os, "forkpty"),
    "native controlling-terminal SIGINT proof requires macOS forkpty",
)
class NativeSequentialAgentRunCliSigintTests(unittest.TestCase):
    def test_real_cli_sigint_settles_one_admitted_computer_effect_without_redispatch(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_home, source_root, computer_log, model_log = _build_cli_fixture(root)
            arguments = _sequential_invoke_arguments(app_home, source_root)

            child_pid, terminal_master = os.forkpty()
            if child_pid == 0:
                try:
                    os.chdir(REPOSITORY_ROOT)
                    os.execv(sys.executable, arguments)
                except BaseException:
                    os._exit(127)

            wait_status: int | None = None
            output = b""
            try:
                os.write(terminal_master, _GOAL.encode("utf-8") + b"\n\x04")
                resource_output, resource_reference = _read_until_resource_selection(
                    terminal_master
                )
                _wait_for_presenter_input_gate()
                os.write(terminal_master, b"select " + resource_reference + b"\n")
                approval_output, approval_phrase = _read_until_approval(terminal_master)
                _wait_for_presenter_input_gate()
                os.write(terminal_master, approval_phrase + b"\n")
                _wait_for_call_count(computer_log, expected=1)

                interrupt_started = time.monotonic()
                os.kill(child_pid, signal.SIGINT)
                wait_status, remaining_output = _collect_until_child_exit(
                    child_pid,
                    terminal_master,
                )
                output = resource_output + approval_output + remaining_output
                self.assertLess(time.monotonic() - interrupt_started, 15.0)
            finally:
                if wait_status is None:
                    with suppress(ProcessLookupError):
                        os.kill(child_pid, signal.SIGKILL)
                    with suppress(ChildProcessError):
                        os.waitpid(child_pid, 0)
                with suppress(OSError):
                    os.close(terminal_master)

            self.assertTrue(os.WIFEXITED(wait_status), output.decode("utf-8", "replace"))
            self.assertEqual(os.WEXITSTATUS(wait_status), 1, output.decode("utf-8", "replace"))
            command_result = _last_json_object(output)
            self.assertEqual(command_result["state"], "cancelled")
            self.assertEqual(command_result["reason_code"], "operator_cancelled")
            self.assertEqual(command_result["observation_lane_state"], "disabled")
            self.assertIs(command_result["lifecycle_present"], True)
            self.assertIs(command_result["resource_quarantined"], False)
            self.assertEqual(_call_count(computer_log), 1)
            self.assertEqual(_call_count(model_log), 0)

            job_id = self._assert_durable_cancelled_effect(app_home)
            self.assertEqual(command_result["job_id"], job_id)
            inspection = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "branespace",
                    "agent-runs",
                    "inspect",
                    job_id,
                    "--home",
                    str(app_home),
                ],
                cwd=REPOSITORY_ROOT,
                check=False,
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertEqual(inspection.returncode, 0, inspection.stdout + inspection.stderr)
            self.assertEqual(inspection.stderr, "")
            inspection_payload = json.loads(inspection.stdout)
            self.assertEqual(inspection_payload["classification"], "cancelled")
            inspection_record = inspection_payload["record"]
            self.assertEqual(inspection_record["job_state"], "cancelled")
            self.assertEqual(inspection_record["run_state"], "cancelled")
            self.assertEqual(_call_count(computer_log), 1)
            self.assertEqual(_call_count(model_log), 0)

    def _assert_durable_cancelled_effect(self, app_home: Path) -> str:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            jobs = runtime.list_jobs()
            self.assertEqual(len(jobs), 1)
            job = jobs[0]
            runs = runtime.list_runs_for_job(job.id)
            self.assertEqual(len(runs), 1)
            run = runs[0]
            moves = runtime.list_moves_for_run(run.id)
            metadata = validate_sequential_agent_run_job_metadata(job.payload)
            delegation = SQLiteSequentialRunDelegationStore(connection).get(
                metadata["delegation_id"]
            )
            operation_rows = connection.execute(
                """
                SELECT state, allowance_ordinal, provider_outcome
                FROM agent_run_sequential_computer_operations
                WHERE run_id = ?
                ORDER BY move_sequence
                """,
                (run.id,),
            ).fetchall()
            reservation_count = connection.execute(
                "SELECT COUNT(*) FROM computer_execution_physical_resource_reservations"
            ).fetchone()[0]
            events = SQLiteEventStore(connection).list_events_by_type(
                event_types=(
                    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
                    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
                    SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
                )
            )
            quarantining_locks = list_shared_quarantining_physical_resource_lock_ids(connection)
            quick_check = connection.execute("PRAGMA quick_check").fetchall()
            foreign_key_failures = connection.execute("PRAGMA foreign_key_check").fetchall()

        self.assertIs(job.state, JobState.CANCELLED)
        self.assertIs(run.state, RunState.CANCELLED)
        self.assertEqual(tuple(move.state for move in moves), (MoveState.COMPLETED,))
        self.assertIsNotNone(delegation)
        assert delegation is not None
        self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
        self.assertIs(
            delegation.terminal_reason,
            SequentialRunDelegationTerminalReason.RUN_CANCELLED,
        )
        self.assertEqual(delegation.allowance_reserved, 1)
        self.assertIsNone(delegation.active_operation_id)
        self.assertEqual(
            tuple(tuple(row) for row in operation_rows),
            (("terminal_recorded", 1, "cancelled"),),
        )
        self.assertEqual(reservation_count, 0)
        self.assertEqual(
            tuple(event.event_type for event in events),
            (
                SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
                SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
                SEQUENTIAL_CANCELLATION_CLOSURE_EVENT_TYPE,
            ),
        )
        self.assertEqual(quarantining_locks, ())
        self.assertEqual(tuple(tuple(row) for row in quick_check), (("ok",),))
        self.assertEqual(foreign_key_failures, [])
        self.assertNotIn(_GOAL, repr((job, run, moves, events, operation_rows)))
        return job.id


def _build_cli_fixture(root: Path) -> tuple[Path, Path, Path, Path]:
    app_home = initialized_home(root)
    # Activation custody records the exact source root.  macOS exposes the
    # temporary directory through both /var and /private/var; resolve the root
    # before activation so the fresh CLI process observes the same identity.
    source_root = (root / "plugins").resolve()
    model_log = root / "model-calls.log"
    computer_log = root / "computer-calls.log"
    _copy_contract_steward(source_root)
    _copy_contract_stewards(source_root)
    _write_model_provider(source_root, model_call_log=model_log)
    _write_agent_plugin(
        source_root,
        handler_source=_HANDLER_SOURCE,
        handler_name="handle",
    )
    _write_computer_plugin(
        source_root,
        response_payload={"schema_version": 1, "outcome": "cancelled"},
        cancel_response_on_signal=True,
        call_log_path=computer_log,
    )
    for plugin_id in (
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.computer_resources",
        MODEL_PROVIDER_PLUGIN_ID,
        COMPUTER_PLUGIN_ID,
        AGENT_PLUGIN_ID,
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
    return app_home, source_root, computer_log, model_log


def _sequential_invoke_arguments(app_home: Path, source_root: Path) -> list[str]:
    return [
        sys.executable,
        "-m",
        "branespace",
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
        "disabled",
        "--computer-cwd",
        "/tmp",
        "--exact-executable",
        "/bin/printf",
        "run_delegated",
        "--computer-allowance",
        "2",
        "--delegation-lifetime-seconds",
        "300",
    ]


def _read_until_approval(descriptor: int) -> tuple[bytes, bytes]:
    return _read_until_pattern(
        descriptor,
        pattern=_APPROVAL_PATTERN,
        description="real CLI approval phrase",
    )


def _read_until_resource_selection(descriptor: int) -> tuple[bytes, bytes]:
    return _read_until_pattern(
        descriptor,
        pattern=_RESOURCE_PATTERN,
        description="real CLI resource selection",
    )


def _read_until_pattern(
    descriptor: int,
    *,
    pattern: re.Pattern[bytes],
    description: str,
) -> tuple[bytes, bytes]:
    deadline = time.monotonic() + _NATIVE_TIMEOUT_SECONDS
    collected = bytearray()
    while True:
        match = pattern.search(collected)
        if match is not None:
            return bytes(collected), match.group(1)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"timed out waiting for the {description}")
        readable, _, _ = select.select((descriptor,), (), (), remaining)
        if not readable:
            raise AssertionError(f"timed out waiting for the {description}")
        try:
            chunk = os.read(descriptor, 16_384)
        except OSError as exception:
            if exception.errno == errno.EIO:
                break
            raise
        if not chunk:
            break
        collected.extend(chunk)
    raise AssertionError(
        f"real CLI exited before displaying its {description}: "
        + bytes(collected).decode("utf-8", "replace")
    )


def _wait_for_call_count(path: Path, *, expected: int) -> None:
    deadline = time.monotonic() + _NATIVE_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if _call_count(path) == expected:
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {expected} provider call")


def _wait_for_presenter_input_gate() -> None:
    # The service drains the just-rendered display and then purges any queued
    # input before reading.  A real operator cannot answer before seeing the
    # final prompt; keep this PTY driver on the same side of that handoff.
    time.sleep(_PRESENTER_HANDOFF_SECONDS)


def _call_count(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _collect_until_child_exit(pid: int, descriptor: int) -> tuple[int, bytes]:
    deadline = time.monotonic() + _NATIVE_TIMEOUT_SECONDS
    collected = bytearray()
    while time.monotonic() < deadline:
        waited_pid, wait_status = os.waitpid(pid, os.WNOHANG)
        if waited_pid == pid:
            _drain_terminal(descriptor, collected)
            return wait_status, bytes(collected)
        readable, _, _ = select.select((descriptor,), (), (), 0.05)
        if readable:
            try:
                chunk = os.read(descriptor, 16_384)
            except OSError as exception:
                if exception.errno != errno.EIO:
                    raise
            else:
                collected.extend(chunk)
    raise AssertionError("timed out waiting for the interrupted CLI to settle")


def _drain_terminal(descriptor: int, collected: bytearray) -> None:
    while True:
        readable, _, _ = select.select((descriptor,), (), (), 0.0)
        if not readable:
            return
        try:
            chunk = os.read(descriptor, 16_384)
        except OSError as exception:
            if exception.errno == errno.EIO:
                return
            raise
        if not chunk:
            return
        collected.extend(chunk)


def _last_json_object(output: bytes) -> dict[str, object]:
    for line in reversed(output.decode("utf-8", "strict").splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            decoded = json.loads(stripped)
            if type(decoded) is dict:
                return decoded
    raise AssertionError("real CLI emitted no canonical JSON result")


class SequentialAgentRunLiveSignalTests(unittest.TestCase):
    def test_sigint_during_binding_survives_immediate_owner_settlement(self) -> None:
        previous_handler = object()
        handlers: list[object] = []
        cancellation_called = threading.Event()
        cancellation = _FakeCancellation()
        owner_thread_id = threading.get_ident()
        real_thread_type = threading.Thread

        class _DeferredControlThread:
            def __init__(thread_self, *, target: object, **_kwargs: object) -> None:
                thread_self.target = target
                thread_self.alive = False

            def start(thread_self) -> None:
                thread_self.alive = True

            def is_alive(thread_self) -> bool:
                return thread_self.alive

            def join(thread_self, _timeout_seconds: float) -> None:
                if not thread_self.alive:
                    return
                runner = real_thread_type(target=thread_self.target)
                runner.start()
                runner.join(1.0)
                if runner.is_alive():
                    raise AssertionError("deferred live-control thread did not settle")
                thread_self.alive = False

        def cancel() -> None:
            cancellation.call_count += 1
            cancellation.thread_ids.append(threading.get_ident())
            cancellation_called.set()

        cancellation.cancel = cancel  # type: ignore[method-assign]

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            if len(handlers) == 1:
                self.assertIsNone(control._live_cancellation)
                self.assertIsNone(control._interrupt_event)
                self.assertTrue(callable(handler))
                handler(signal.SIGINT, None)  # type: ignore[operator]
                return previous_handler
            self.assertIs(handler, previous_handler)
            return signal.SIG_DFL

        with (
            patch.object(runtime_module.threading, "Thread", _DeferredControlThread),
            patch.object(
                runtime_module,
                "signal",
                SimpleNamespace(
                    SIGINT=signal.SIGINT,
                    getsignal=lambda _signal_number: previous_handler,
                    signal=set_signal,
                ),
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            control.bind_live_cancellation(cancellation)
            self.assertFalse(control.settle())

        self.assertTrue(cancellation_called.is_set())
        self.assertEqual(cancellation.call_count, 1)
        self.assertEqual(len(cancellation.thread_ids), 1)
        self.assertNotEqual(cancellation.thread_ids[0], owner_thread_id)
        self.assertEqual(handlers[-1], previous_handler)

    def test_handler_install_failure_never_publishes_live_cancellation(self) -> None:
        failure = RuntimeError("signal install failed")
        signal_calls = 0
        cancellation = _FakeCancellation()

        def set_signal(_signal_number: int, _handler: object) -> object:
            nonlocal signal_calls
            signal_calls += 1
            raise failure

        with patch.object(
            runtime_module,
            "signal",
            SimpleNamespace(
                SIGINT=signal.SIGINT,
                getsignal=lambda _signal_number: signal.SIG_DFL,
                signal=set_signal,
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            with self.assertRaises(RuntimeError) as raised:
                control.bind_live_cancellation(cancellation)
            self.assertIs(raised.exception, failure)
            self.assertIsNone(control._live_cancellation)
            self.assertIsNone(control._interrupt_event)
            self.assertFalse(control.settle())

        self.assertEqual(signal_calls, 1)
        self.assertEqual(cancellation.call_count, 0)

    def test_sigint_during_handler_restoration_precedes_owner_settlement(self) -> None:
        previous_handler = object()
        installed_handler: object | None = None
        handlers: list[object] = []
        cancellation_called = threading.Event()
        cancellation = _FakeCancellation()
        owner_thread_id = threading.get_ident()
        real_thread_type = threading.Thread

        class _DeferredControlThread:
            def __init__(thread_self, *, target: object, **_kwargs: object) -> None:
                thread_self.target = target
                thread_self.alive = False

            def start(thread_self) -> None:
                thread_self.alive = True

            def is_alive(thread_self) -> bool:
                return thread_self.alive

            def join(thread_self, _timeout_seconds: float) -> None:
                if not thread_self.alive:
                    return
                runner = real_thread_type(target=thread_self.target)
                runner.start()
                runner.join(1.0)
                if runner.is_alive():
                    raise AssertionError("deferred live-control thread did not settle")
                thread_self.alive = False

        def cancel() -> None:
            cancellation.call_count += 1
            cancellation.thread_ids.append(threading.get_ident())
            cancellation_called.set()

        cancellation.cancel = cancel  # type: ignore[method-assign]

        def set_signal(_signal_number: int, handler: object) -> object:
            nonlocal installed_handler
            handlers.append(handler)
            if len(handlers) == 1:
                installed_handler = handler
                return previous_handler
            self.assertIs(handler, previous_handler)
            self.assertTrue(callable(installed_handler))
            installed_handler(signal.SIGINT, None)  # type: ignore[operator]
            return signal.SIG_DFL

        with (
            patch.object(runtime_module.threading, "Thread", _DeferredControlThread),
            patch.object(
                runtime_module,
                "signal",
                SimpleNamespace(
                    SIGINT=signal.SIGINT,
                    getsignal=lambda _signal_number: previous_handler,
                    signal=set_signal,
                ),
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            control.bind_live_cancellation(cancellation)
            self.assertFalse(cancellation.interrupt_event.is_set())
            self.assertFalse(control.settle())

        self.assertTrue(cancellation_called.is_set())
        self.assertEqual(cancellation.call_count, 1)
        self.assertEqual(len(cancellation.thread_ids), 1)
        self.assertNotEqual(cancellation.thread_ids[0], owner_thread_id)
        self.assertIs(handlers[-1], previous_handler)

    def test_sigint_notifies_one_non_owner_cancellation_and_restores_exact_handler(
        self,
    ) -> None:
        previous_handler = object()
        handlers: list[object] = []
        cancellation_called = threading.Event()
        cancellation = _FakeCancellation()
        owner_thread_id = threading.get_ident()

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            return previous_handler

        def cancel() -> None:
            cancellation.call_count += 1
            cancellation.thread_ids.append(threading.get_ident())
            cancellation_called.set()

        cancellation.cancel = cancel  # type: ignore[method-assign]

        with patch.object(
            runtime_module,
            "signal",
            SimpleNamespace(
                SIGINT=signal.SIGINT,
                getsignal=lambda _signal_number: previous_handler,
                signal=set_signal,
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            control.bind_live_cancellation(cancellation)
            handler = handlers[0]
            self.assertTrue(callable(handler))
            handler(signal.SIGINT, None)
            handler(signal.SIGINT, None)
            self.assertTrue(cancellation_called.wait(1.0))
            self.assertFalse(control.settle())

        self.assertEqual(cancellation.call_count, 1)
        self.assertEqual(len(cancellation.thread_ids), 1)
        self.assertNotEqual(cancellation.thread_ids[0], owner_thread_id)
        self.assertIs(handlers[-1], previous_handler)

    def test_normal_foreground_completion_never_cancels_and_restores_handler(self) -> None:
        previous_handler = object()
        handlers: list[object] = []
        cancellation = _FakeCancellation()

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            return previous_handler

        with patch.object(
            runtime_module,
            "signal",
            SimpleNamespace(
                SIGINT=signal.SIGINT,
                getsignal=lambda _signal_number: previous_handler,
                signal=set_signal,
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            control.bind_live_cancellation(cancellation)
            self.assertFalse(control.settle())

        self.assertEqual(cancellation.call_count, 0)
        self.assertIs(handlers[-1], previous_handler)

    def test_control_thread_start_exception_occurs_before_any_handler(self) -> None:
        failure = RuntimeError("control thread start failed")

        class _StartFailureThread:
            def __init__(self, **_kwargs: object) -> None:
                pass

            def start(self) -> None:
                raise failure

            def is_alive(self) -> bool:
                return False

        with patch.object(runtime_module.threading, "Thread", _StartFailureThread):
            control = runtime_module._SequentialRunLiveSigintControl()
            with self.assertRaises(RuntimeError) as raised:
                control.start()

        self.assertIs(raised.exception, failure)

    def test_slow_control_settles_before_return_and_handler_restoration(self) -> None:
        previous_handler = object()
        handlers: list[object] = []
        release = threading.Event()
        started = threading.Event()
        finished = threading.Event()

        class _SlowCancellation(_FakeCancellation):
            def __init__(self) -> None:
                super().__init__()

            def cancel(self) -> None:
                try:
                    started.set()
                    release.wait(1.0)
                finally:
                    finished.set()

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            return previous_handler

        def release_after_initial_join_bound() -> None:
            self.assertTrue(started.wait(1.0))
            time.sleep(0.05)
            release.set()

        releaser = threading.Thread(target=release_after_initial_join_bound)
        releaser.start()
        try:
            with (
                patch.object(
                    runtime_module,
                    "signal",
                    SimpleNamespace(
                        SIGINT=signal.SIGINT,
                        getsignal=lambda _signal_number: previous_handler,
                        signal=set_signal,
                    ),
                ),
                patch.object(runtime_module, "_CONTROL_THREAD_JOIN_TIMEOUT_SECONDS", 0.01),
            ):
                control = runtime_module._SequentialRunLiveSigintControl()
                control.start()
                control.bind_live_cancellation(_SlowCancellation())
                handler = handlers[0]
                self.assertTrue(callable(handler))
                handler(signal.SIGINT, None)
                self.assertTrue(started.wait(1.0))
                self.assertFalse(control.settle())
        finally:
            release.set()
            releaser.join(1.0)
            self.assertFalse(releaser.is_alive())
            self.assertTrue(finished.wait(1.0))

        self.assertIs(handlers[-1], previous_handler)


class SequentialAgentRunCliRenderingTests(unittest.TestCase):
    def test_cli_prints_only_canonical_result_and_succeeds_only_for_succeeded(self) -> None:
        class _BinaryStdin:
            def __init__(self, value: bytes) -> None:
                self.buffer = io.BytesIO(value)

        success = _public_success_result()
        unavailable = _public_unavailable_result()
        args = argparse.Namespace(
            home=Path("/tmp/sequential-cli-runtime-home"),
            plugin_source_roots=(Path("/tmp/sequential-cli-runtime-plugins"),),
        )
        expected_success = _public_success_payload()
        for result, expected_code in ((success, 0), (unavailable, 1)):
            with self.subTest(state=result.state.value):
                stdout = io.StringIO()
                stderr = io.StringIO()
                binder = Mock()
                with (
                    patch("sys.stdin", _BinaryStdin(PRIVATE_REQUEST.encode("utf-8"))),
                    patch("sys.stdout", stdout),
                    patch("sys.stderr", stderr),
                    patch.object(
                        cli_module,
                        "_sequential_agent_run_prepare_request_binder_from_args",
                        return_value=binder,
                    ),
                    patch.object(
                        cli_module,
                        "invoke_local_cli_sequential_agent_run",
                        return_value=result,
                    ) as invoke,
                ):
                    code = cli_module.run_agent_runs_sequential_invoke(args)

                self.assertEqual(code, expected_code)
                self.assertEqual(stderr.getvalue(), "")
                self.assertNotIn(PRIVATE_REQUEST, stdout.getvalue())
                invoke.assert_called_once_with(
                    home=args.home,
                    plugin_source_roots=args.plugin_source_roots,
                    prepare_request_for_resource=binder,
                    selected_storage=None,
                )
                if result.state is AgentRunSequentialCommandResultState.SUCCEEDED:
                    self.assertEqual(json.loads(stdout.getvalue()), expected_success)
                else:
                    self.assertEqual(json.loads(stdout.getvalue()), _public_unavailable_payload())


if __name__ == "__main__":
    unittest.main()
