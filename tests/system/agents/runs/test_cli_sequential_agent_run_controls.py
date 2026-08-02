from __future__ import annotations

import argparse
import io
import json
import signal
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli import sequential_agent_run_runtime as runtime_module
from branespace.app.cli import sequential_agent_runs as cli_module
from branespace.kernel.domain.agents.sequential_contracts import (
    AgentRunSequentialCommandResultState,
)
from tests.system.agents.runs.test_cli_sequential_agent_run_runtime import (
    PRIVATE_REQUEST,
    _FakeCancellation,
    _public_success_payload,
    _public_success_result,
    _public_unavailable_payload,
    _public_unavailable_result,
)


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
                )
                if result.state is AgentRunSequentialCommandResultState.SUCCEEDED:
                    self.assertEqual(json.loads(stdout.getvalue()), expected_success)
                else:
                    self.assertEqual(json.loads(stdout.getvalue()), _public_unavailable_payload())


if __name__ == "__main__":
    unittest.main()
