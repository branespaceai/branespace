"""Windows process ownership for one sequential Agent worker."""

from __future__ import annotations

import os
import socket
import subprocess


class WindowsAgentProcess:
    __slots__ = ("_custody", "_liveness", "_receipt")

    def __init__(self, liveness: socket.socket):
        if os.name != "nt":
            raise OSError("sequential Agent worker requires native Windows custody.")
        from branespace.app.runtime.computer.process import _ExactChildCustody

        self._custody = _ExactChildCustody()
        self._liveness = liveness
        self._receipt = None

    def launch(
        self,
        *,
        arguments: tuple[str, ...],
        control: socket.socket,
        liveness: socket.socket,
        parent_pid: int,
        environment: dict[str, str],
        timeout: float,
    ) -> None:
        from branespace.app.runtime.computer.process import _bounded_spawn_and_adopt_exact_process

        _bounded_spawn_and_adopt_exact_process(
            custody=self._custody,
            executable_arguments=arguments,
            control_descriptor=control.fileno(),
            liveness_descriptor=liveness.fileno(),
            expected_parent_pid=parent_pid,
            process_factory=subprocess.Popen,
            retain_spawned_process=self._retain,
            cancellation_requested=lambda: False,
            timeout_seconds=timeout,
            windows_environment=environment,
        )

    def _retain(self, receipt):
        self._receipt = receipt

    @property
    def owns_child(self) -> bool:
        return self._receipt is not None

    @property
    def pid(self) -> int:
        return self._custody.exact_pid

    @property
    def returncode(self) -> int | None:
        return self.poll()

    def poll(self) -> int | None:
        observation = self._custody.observe_nohang()
        if observation.is_observed_alive:
            return None
        return self._exit_code(observation)

    def wait(self, *, timeout: float) -> int:
        from branespace.app.runtime.computer.process import _wait_for_exact_terminal

        observation = _wait_for_exact_terminal(self._custody, timeout_seconds=timeout)
        if observation.is_observed_alive:
            raise subprocess.TimeoutExpired("sequential Agent worker", timeout)
        return self._exit_code(observation)

    @staticmethod
    def _exit_code(observation) -> int:
        if not observation.was_host_reaped or type(observation.windows_exit_code) is not int:
            raise OSError("sequential Agent worker termination is unproven.")
        return observation.windows_exit_code

    def terminate(self) -> None:
        # A closed parent channel gives the worker its bounded chance to leave.
        self._liveness.shutdown(socket.SHUT_WR)

    def kill(self) -> None:
        self._custody.terminate_exact(force=True)

    @staticmethod
    def control_closed(control: socket.socket, timeout: float) -> bool:
        from branespace.app.runtime.computer.process import _require_exact_control_eof

        return _require_exact_control_eof(
            control, cancellation_requested=lambda: False, timeout_seconds=max(0.0, timeout)
        )
