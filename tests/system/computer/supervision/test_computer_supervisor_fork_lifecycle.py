from __future__ import annotations

import gc
import os
import select
import signal
import socket
import struct
import sys
import time
import unittest
import warnings
from contextlib import suppress

from branespace.app.runtime import computer_supervisor_worker as worker_module
from branespace.app.runtime.computer_supervisor import (
    ComputerProviderSupervisorManager,
)
from tests.support.computer.supervision.supervisor import _SupervisorFixture

_FORK_RESULT_SECONDS = 3.0
_PARENT_LOSS_STATUS = 72


def _read_exact_with_timeout(
    descriptor: int,
    byte_count: int,
    *,
    timeout_seconds: float = _FORK_RESULT_SECONDS,
) -> bytes:
    deadline = time.monotonic() + timeout_seconds
    chunks: list[bytes] = []
    remaining_bytes = byte_count
    while remaining_bytes:
        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            raise AssertionError("fork lifecycle result timed out")
        readable, _, _ = select.select(
            (descriptor,),
            (),
            (),
            remaining_seconds,
        )
        if not readable:
            raise AssertionError("fork lifecycle result timed out")
        chunk = os.read(descriptor, remaining_bytes)
        if not chunk:
            raise AssertionError("fork lifecycle result ended early")
        chunks.append(chunk)
        remaining_bytes -= len(chunk)
    return b"".join(chunks)


def _wait_for_direct_child(
    process_id: int,
    *,
    timeout_seconds: float = _FORK_RESULT_SECONDS,
) -> int:
    deadline = time.monotonic() + timeout_seconds
    while True:
        observed_id, status = os.waitpid(process_id, os.WNOHANG)
        if observed_id == process_id:
            return status
        if time.monotonic() >= deadline:
            raise AssertionError("fork lifecycle child did not exit")
        time.sleep(0.01)


def _kill_and_reap_direct_child(process_id: int) -> None:
    with suppress(ProcessLookupError):
        os.kill(process_id, signal.SIGKILL)
    with suppress(ChildProcessError):
        os.waitpid(process_id, 0)


@unittest.skipUnless(os.name == "posix" and hasattr(os, "fork"), "requires POSIX fork")
class ComputerSupervisorForkLifecycleTests(unittest.TestCase):
    def test_real_parent_loss_wins_while_fork_holder_keeps_liveness_writer_open(
        self,
    ) -> None:
        liveness_reader, liveness_writer = os.pipe()
        holder_release_reader, holder_release_writer = os.pipe()
        holder_ready_reader, holder_ready_writer = os.pipe()
        worker_ready_reader, worker_ready_writer = os.pipe()
        worker_exit_reader, worker_exit_writer = os.pipe()
        holder_pid: int | None = None
        provider_parent_pid: int | None = None
        worker_pid: int | None = None
        worker_exit_observed = False
        try:
            holder_pid = os.fork()
            if holder_pid == 0:
                try:
                    os.close(liveness_reader)
                    os.close(holder_release_writer)
                    os.close(holder_ready_reader)
                    os.close(worker_ready_reader)
                    os.close(worker_ready_writer)
                    os.close(worker_exit_reader)
                    os.close(worker_exit_writer)
                    os.write(holder_ready_writer, b"R")
                    os.close(holder_ready_writer)
                    while os.read(holder_release_reader, 1):
                        pass
                    os.close(holder_release_reader)
                    os.close(liveness_writer)
                    os._exit(0)
                except BaseException:
                    os._exit(91)

            os.close(holder_release_reader)
            holder_release_reader = -1
            os.close(holder_ready_writer)
            holder_ready_writer = -1

            provider_parent_pid = os.fork()
            if provider_parent_pid == 0:
                try:
                    os.close(holder_release_writer)
                    os.close(holder_ready_reader)
                    os.close(worker_ready_reader)
                    os.close(worker_exit_reader)
                    parent_control, worker_control = socket.socketpair()
                    expected_parent_pid = os.getpid()
                    provider_worker_pid = os.fork()
                    if provider_worker_pid == 0:
                        try:
                            os.close(liveness_writer)
                            parent_control.close()
                            worker_module._PARENT_LOSS_EXIT_SECONDS = 0.01
                            worker_module._PARENT_LIVENESS_POLL_SECONDS = 0.01

                            def report_process_exit(status: int) -> None:
                                with suppress(OSError):
                                    os.write(worker_exit_writer, bytes((status,)))
                                os._exit(status)

                            worker_module._PROCESS_EXIT = report_process_exit
                            monitor = worker_module._ParentLivenessMonitor(
                                liveness_reader=liveness_reader,
                                control=worker_control,
                                expected_parent_pid=expected_parent_pid,
                            )
                            monitor.start()
                            os.write(
                                worker_ready_writer,
                                struct.pack("!Q", os.getpid()),
                            )
                            os.close(worker_ready_writer)
                            while True:
                                signal.pause()
                        except BaseException:
                            with suppress(OSError):
                                os.write(worker_exit_writer, b"\xff")
                            os._exit(92)

                    os.close(liveness_reader)
                    worker_control.close()
                    os.close(worker_ready_writer)
                    os.close(worker_exit_writer)
                    while True:
                        signal.pause()
                except BaseException:
                    os._exit(93)

            os.close(liveness_reader)
            liveness_reader = -1
            os.close(liveness_writer)
            liveness_writer = -1
            os.close(worker_ready_writer)
            worker_ready_writer = -1
            os.close(worker_exit_writer)
            worker_exit_writer = -1

            self.assertEqual(_read_exact_with_timeout(holder_ready_reader, 1), b"R")
            worker_pid = struct.unpack(
                "!Q",
                _read_exact_with_timeout(worker_ready_reader, 8),
            )[0]
            self.assertGreater(worker_pid, 0)
            os.kill(holder_pid, 0)

            os.kill(provider_parent_pid, signal.SIGKILL)
            _, parent_status = os.waitpid(provider_parent_pid, 0)
            provider_parent_pid = None
            self.assertTrue(os.WIFSIGNALED(parent_status))
            self.assertEqual(os.WTERMSIG(parent_status), signal.SIGKILL)

            self.assertEqual(
                _read_exact_with_timeout(worker_exit_reader, 1),
                bytes((_PARENT_LOSS_STATUS,)),
            )
            worker_exit_observed = True
            os.kill(holder_pid, 0)
        finally:
            if provider_parent_pid is not None:
                _kill_and_reap_direct_child(provider_parent_pid)
            if holder_release_writer >= 0:
                with suppress(OSError):
                    os.write(holder_release_writer, b"X")
                with suppress(OSError):
                    os.close(holder_release_writer)
                holder_release_writer = -1
            if holder_pid is not None:
                try:
                    holder_status = _wait_for_direct_child(holder_pid)
                except AssertionError, ChildProcessError:
                    _kill_and_reap_direct_child(holder_pid)
                else:
                    if not os.WIFEXITED(holder_status) or os.WEXITSTATUS(holder_status) != 0:
                        raise AssertionError("forked liveness holder did not exit cleanly")
            if worker_pid is not None and not worker_exit_observed:
                with suppress(ProcessLookupError):
                    os.kill(worker_pid, signal.SIGKILL)
            for descriptor in (
                liveness_reader,
                liveness_writer,
                holder_release_reader,
                holder_release_writer,
                holder_ready_reader,
                holder_ready_writer,
                worker_ready_reader,
                worker_ready_writer,
                worker_exit_reader,
                worker_exit_writer,
            ):
                if descriptor >= 0:
                    with suppress(OSError):
                        os.close(descriptor)

    def test_fork_child_gc_of_manager_proxy_cycle_emits_no_resource_warning(
        self,
    ) -> None:
        fixture = _SupervisorFixture()
        manager: ComputerProviderSupervisorManager | None = None
        child_pid: int | None = None
        result_reader: int | None = None
        result_writer: int | None = None
        try:
            manager = ComputerProviderSupervisorManager(app_home=fixture.app_home)
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
            result_reader, result_writer = os.pipe()
            child_pid = os.fork()
            if child_pid == 0:
                try:
                    os.close(result_reader)
                    unraisable: list[str] = []

                    def record_unraisable(value: object) -> None:
                        exception = getattr(value, "exc_value", None)
                        unraisable.append(type(exception).__name__)

                    sys.unraisablehook = record_unraisable
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", ResourceWarning)
                        del proxy
                        del manager
                        gc.collect()
                        gc.collect()
                    result = b"ok" if not unraisable else b"unraisable"
                    os.write(result_writer, result)
                    os.close(result_writer)
                    os._exit(0)
                except BaseException:
                    with suppress(OSError):
                        os.write(result_writer, b"er")
                    os._exit(94)

            os.close(result_writer)
            result_writer = None
            self.assertEqual(
                _read_exact_with_timeout(result_reader, 2),
                b"ok",
            )
            child_status = _wait_for_direct_child(child_pid)
            child_pid = None
            self.assertTrue(os.WIFEXITED(child_status))
            self.assertEqual(os.WEXITSTATUS(child_status), 0)
            self.assertTrue(
                manager.recognizes_exact_ready_proxy(
                    proxy,
                    recipe=fixture.recipe,
                    mounted_resource=fixture.mounted,
                    binding=fixture.binding,
                    declaration=fixture.declaration,
                )
            )
        finally:
            if child_pid is not None:
                _kill_and_reap_direct_child(child_pid)
            for descriptor in (result_reader, result_writer):
                if descriptor is not None:
                    with suppress(OSError):
                        os.close(descriptor)
            if manager is not None:
                manager.close()
            fixture.close()


if __name__ == "__main__":
    unittest.main()
