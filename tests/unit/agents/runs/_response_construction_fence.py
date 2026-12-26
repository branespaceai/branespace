"""Shared mounted runtime for the local CLI response construction fence tests."""

from __future__ import annotations

import asyncio
import os
import select
import signal
import threading
import unittest
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path

from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
    _require_local_cli_sequential_response_construction_runtime_scope,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)


class FirstReturnLoss:
    """Drop the first successful return, then pass replayed results through unchanged."""

    def __init__(self) -> None:
        self.completed = 0

    def after[T](self, result: T) -> T:
        self.completed += 1
        if self.completed == 1:
            raise KeyboardInterrupt
        return result


def mount_runtime(test: unittest.TestCase, home: Path) -> MountedPluginRuntime:
    home = home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    runtime = mount_plugin_runtime(
        home=home,
        loading_result=PluginRuntimeLoadingResult.empty(),
        source_roots=(),
    )
    test.addCleanup(lambda: asyncio.run(runtime.stop()))
    return runtime


class RuntimeFence:
    def __init__(self, test: unittest.TestCase, home: Path) -> None:
        self.runtime = mount_runtime(test, home)
        self.gates = ComputerExecutionProcessGates()
        self.owner = _open_local_cli_sequential_response_construction_runtime_fence()
        self.binding = self.owner._bind(mounted_runtime=self.runtime, process_gates=self.gates)

    def bind_scope(self, destination_binding) -> None:
        self.destination_binding = destination_binding
        self.scope = _require_local_cli_sequential_response_construction_runtime_scope(
            self.binding,
            destination_binding=destination_binding,
            mounted_runtime=self.runtime,
            process_gates=self.gates,
        )


def assert_foreign_thread_rejected(
    test: unittest.TestCase, operation: Callable[[], object], *, timeout: float | None = None
) -> None:
    errors: list[BaseException] = []

    def attempt() -> None:
        try:
            operation()
        except BaseException as exception:
            errors.append(exception)

    thread = threading.Thread(target=attempt)
    thread.start()
    thread.join(timeout)
    test.assertEqual(len(errors), 1)
    test.assertIs(type(errors[0]), RuntimeError)


def assert_fork_rejected(
    test: unittest.TestCase, owner_lock, operation: Callable[[], object]
) -> None:
    lock_held = threading.Event()
    release_lock = threading.Event()

    def hold_lock() -> None:
        with owner_lock:
            lock_held.set()
            release_lock.wait(5)

    thread = threading.Thread(target=hold_lock, daemon=True)
    with ExitStack() as cleanup:
        thread.start()
        cleanup.callback(thread.join, 2)
        cleanup.callback(release_lock.set)
        test.assertTrue(lock_held.wait(2), "owner lock was not acquired")
        read_fd, write_fd = os.pipe()
        cleanup.callback(os.close, read_fd)
        try:
            child = os.fork()
        except BaseException:
            os.close(write_fd)
            raise
        if child == 0:
            try:
                os.close(read_fd)
                try:
                    operation()
                except RuntimeError:
                    os.write(write_fd, b"rejected")
                except BaseException:
                    os.write(write_fd, b"wrong")
                else:
                    os.write(write_fd, b"accepted")
            finally:
                os._exit(0)
        try:
            os.close(write_fd)
            readable, _, _ = select.select([read_fd], [], [], 2)
            if not readable:
                raise AssertionError("child blocked on the inherited owner lock")
            outcome = os.read(read_fd, 16)
        except BaseException:
            with suppress(ProcessLookupError):
                os.kill(child, signal.SIGKILL)
            raise
        finally:
            _, status = os.waitpid(child, 0)
    test.assertEqual(status, 0)
    test.assertEqual(outcome, b"rejected")
