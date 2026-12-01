"""Exact child-process identification for destructive Web Shell recovery probes."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass

from tools.release_foundation import _process_custody as _custody
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

PROCESS_QUERY_SECONDS = 3.0
PROCESS_SETTLE_SECONDS = 15.0
PROCESS_FENCE_SECONDS = 3.0
MAX_PROCESS_QUERY_BYTES = 16 * 1024

_CORE_MARKER = "-m branespace.app.runtime.web_shell.supervisor --core-child"
_SHELL_MARKER = "".join(
    (
        "-I -S -B -c import runpy,sys;",
        "root=sys.argv.pop(1);",
        "sys.path.insert(0,root);",
        "runpy.run_path(root+'/server.py',run_name='__main__')",
    )
)
_PID = re.compile(r"[1-9][0-9]{0,9}")


class ProcessLossOutcomeUnknown(WebShellAcceptanceError):
    """A destructive process-loss signal produced an unknowable outcome."""


class CoreLossOutcomeUnknown(ProcessLossOutcomeUnknown):
    """The single Core-loss signal did not produce a knowable outcome."""


class ShellLossOutcomeUnknown(ProcessLossOutcomeUnknown):
    """The single Shell-loss signal did not produce a knowable outcome."""


class ParentLossOutcomeUnknown(ProcessLossOutcomeUnknown):
    """The single launcher-loss signal did not produce a knowable outcome."""


def raise_process_loss_failure(failure: BaseException | None, *, role: str) -> None:
    if failure is not None and not isinstance(failure, Exception):
        raise failure
    if isinstance(failure, ProcessLossOutcomeUnknown):
        raise type(failure)(f"installed Web Shell {role} loss outcome is unknown") from None
    raise WebShellAcceptanceError(f"installed Web Shell {role}-loss probe failed") from None


@dataclass(frozen=True, slots=True, repr=False)
class SupervisedProcessSet:
    launcher_pid: int
    core_process_group: int
    shell_process_group: int

    def __post_init__(self) -> None:
        values = (self.launcher_pid, self.core_process_group, self.shell_process_group)
        if any(type(value) is not int or value <= 1 for value in values):
            raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
        if len(set(values)) != len(values):
            raise WebShellAcceptanceError("installed Web Shell process identity is invalid")

    def __repr__(self) -> str:
        return "SupervisedProcessSet(identities=<private>)"


def capture_supervised_processes(launcher_pid: int) -> SupervisedProcessSet:
    """Resolve the exact two direct children without retaining foreign process data."""

    if type(launcher_pid) is not int or launcher_pid <= 1:
        raise WebShellAcceptanceError("installed Web Shell launcher identity is invalid")
    listed = _command_output(("/usr/bin/pgrep", "-P", str(launcher_pid)))
    try:
        child_pids = tuple(int(line) for line in listed.decode("ascii").splitlines())
    except (UnicodeDecodeError, ValueError) as exc:
        raise WebShellAcceptanceError("installed Web Shell child inventory is invalid") from exc
    if (
        len(child_pids) != 2
        or len(set(child_pids)) != 2
        or any(_PID.fullmatch(str(pid)) is None for pid in child_pids)
    ):
        raise WebShellAcceptanceError("installed Web Shell child inventory is invalid")

    records = tuple(_process_record(pid, launcher_pid=launcher_pid) for pid in child_pids)
    core = tuple(record for record in records if _CORE_MARKER in record[2])
    shell = tuple(record for record in records if _SHELL_MARKER in record[2])
    if len(core) != 1 or len(shell) != 1 or core[0] == shell[0]:
        raise WebShellAcceptanceError("installed Web Shell child roles are invalid")
    return SupervisedProcessSet(
        launcher_pid=launcher_pid,
        core_process_group=core[0][1],
        shell_process_group=shell[0][1],
    )


def force_core_process_loss(
    launcher: subprocess.Popen[bytes],
    expected: SupervisedProcessSet,
) -> None:
    """Fence the launcher, then SIGKILL one pinned and revalidated Core group."""

    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    _force_child_process_loss(
        launcher,
        expected,
        process_group=expected.core_process_group,
        role="Core",
        unknown_type=CoreLossOutcomeUnknown,
    )


def force_shell_process_loss(
    launcher: subprocess.Popen[bytes],
    expected: SupervisedProcessSet,
) -> None:
    """Fence the launcher, then SIGKILL one pinned and revalidated Shell group."""

    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    _force_child_process_loss(
        launcher,
        expected,
        process_group=expected.shell_process_group,
        role="Shell",
        unknown_type=ShellLossOutcomeUnknown,
    )


def force_parent_process_loss(
    launcher: subprocess.Popen[bytes],
    expected: SupervisedProcessSet,
) -> None:
    """Fence/revalidate the product pair, then SIGKILL the retained launcher."""

    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    if launcher.pid != expected.launcher_pid or launcher.returncode is not None:
        raise WebShellAcceptanceError("installed Web Shell launcher identity changed")
    suspended = False
    committed = False
    failure: BaseException | None = None
    try:
        _custody.suspend_process_leader(
            launcher,
            deadline=time.monotonic() + PROCESS_FENCE_SECONDS,
            label="installed Web Shell launcher",
        )
        suspended = True
        if capture_supervised_processes(expected.launcher_pid) != expected:
            raise WebShellAcceptanceError("installed Web Shell child inventory changed")
        try:
            os.killpg(expected.launcher_pid, signal.SIGKILL)
            committed = True
        except OSError as exc:
            raise ParentLossOutcomeUnknown(
                "installed Web Shell parent loss outcome is unknown"
            ) from exc
    except BaseException as exc:
        failure = exc
    if suspended and not committed:
        try:
            _custody.resume_process_leader(launcher, label="installed Web Shell launcher")
        except BaseException as exc:
            if failure is None:
                failure = exc
    if failure is not None:
        if not isinstance(failure, Exception):
            raise failure
        if isinstance(failure, WebShellAcceptanceError):
            raise failure
        if isinstance(failure, ReleaseValidationError):
            raise WebShellAcceptanceError("installed Web Shell launcher fence failed") from None
        raise WebShellAcceptanceError("installed Web Shell parent loss failed") from None


def _force_child_process_loss(
    launcher: subprocess.Popen[bytes],
    expected: SupervisedProcessSet,
    *,
    process_group: int,
    role: str,
    unknown_type: type[ProcessLossOutcomeUnknown],
) -> None:
    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    if launcher.pid != expected.launcher_pid or launcher.returncode is not None:
        raise WebShellAcceptanceError("installed Web Shell launcher identity changed")
    suspended = False
    failure: BaseException | None = None
    try:
        _custody.suspend_process_leader(
            launcher,
            deadline=time.monotonic() + PROCESS_FENCE_SECONDS,
            label="installed Web Shell launcher",
        )
        suspended = True
        if capture_supervised_processes(expected.launcher_pid) != expected:
            raise WebShellAcceptanceError("installed Web Shell child inventory changed")
        try:
            os.killpg(process_group, signal.SIGKILL)
        except OSError as exc:
            raise unknown_type(f"installed Web Shell {role} loss outcome is unknown") from exc
    except BaseException as exc:
        failure = exc
    if suspended:
        try:
            _custody.resume_process_leader(
                launcher,
                label="installed Web Shell launcher",
            )
        except BaseException as exc:
            if failure is None:
                failure = exc
            try:
                _custody.abort_process(launcher, label="installed Web Shell launcher")
            except BaseException as cleanup_exc:
                if not isinstance(cleanup_exc, Exception) or failure is None:
                    failure = cleanup_exc
    elif failure is not None:
        try:
            _custody.abort_process(launcher, label="installed Web Shell launcher")
        except BaseException as cleanup_exc:
            if not isinstance(cleanup_exc, Exception):
                failure = cleanup_exc
    if failure is not None:
        if not isinstance(failure, Exception):
            raise failure
        if isinstance(failure, WebShellAcceptanceError):
            raise failure
        if isinstance(failure, ReleaseValidationError):
            raise WebShellAcceptanceError("installed Web Shell launcher fence failed") from None
        raise WebShellAcceptanceError(f"installed Web Shell {role} loss failed") from None


def wait_for_restarted_children(
    launcher: subprocess.Popen[bytes],
    previous: SupervisedProcessSet,
    *,
    origin: str,
    deadline: float,
) -> SupervisedProcessSet:
    """Observe the retained launcher serving with a disjoint, verified child pair."""
    from tools.web_shell.runtime_harness.http import request

    previous_groups = {previous.core_process_group, previous.shell_process_group}
    while time.monotonic() < deadline:
        if (
            launcher.pid != previous.launcher_pid
            or _custody.observe_leader(launcher, label="installed Web Shell launcher") is not None
        ):
            raise WebShellAcceptanceError("installed Web Shell launcher did not survive child loss")
        try:
            current = capture_supervised_processes(launcher.pid)
            if previous_groups.isdisjoint(
                (current.core_process_group, current.shell_process_group)
            ):
                require_supervised_processes_closed(previous)
                if request(origin, "GET", "/").status == 200:
                    require_supervised_processes_current(current)
                    return current
        except WebShellAcceptanceError:
            # A normal restart passes through zero and then one child before the
            # Core-ready handshake admits the replacement Shell to the listener.
            pass
        time.sleep(0.1)
    raise WebShellAcceptanceError("replacement Web Shell generation was not observed")


def require_supervised_processes_current(expected: SupervisedProcessSet) -> None:
    """Revalidate the exact supervised child pair without performing an effect."""

    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    if capture_supervised_processes(expected.launcher_pid) != expected:
        raise WebShellAcceptanceError("installed Web Shell child inventory changed")


def require_supervised_processes_closed(expected: SupervisedProcessSet) -> None:
    """Prove both previously captured process groups are absent without killing them."""

    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    if any(
        _process_group_exists(group)
        for group in (expected.core_process_group, expected.shell_process_group)
    ):
        raise WebShellAcceptanceError("installed Web Shell child survived cleanup")


def settle_supervised_processes(expected: SupervisedProcessSet) -> None:
    """Observe both stored groups gone; never signal an unpinned numeric coordinate."""

    if type(expected) is not SupervisedProcessSet:
        raise WebShellAcceptanceError("installed Web Shell process identity is invalid")
    deadline = time.monotonic() + PROCESS_SETTLE_SECONDS
    while True:
        live = tuple(
            group
            for group in (expected.core_process_group, expected.shell_process_group)
            if _process_group_exists(group)
        )
        if not live:
            return
        if time.monotonic() >= deadline:
            raise WebShellAcceptanceError("installed Web Shell child cleanup is unproven")
        time.sleep(0.05)


def _process_record(pid: int, *, launcher_pid: int) -> tuple[int, int, str]:
    value = _command_output(("/bin/ps", "-p", str(pid), "-o", "pid=,ppid=,pgid=,args="))
    try:
        text = value.decode("utf-8").strip()
        raw_pid, raw_parent, raw_group, arguments = text.split(maxsplit=3)
        observed = int(raw_pid)
        parent = int(raw_parent)
        group = int(raw_group)
    except (UnicodeDecodeError, ValueError) as exc:
        raise WebShellAcceptanceError("installed Web Shell child identity is invalid") from exc
    if observed != pid or parent != launcher_pid or group != pid or not arguments:
        raise WebShellAcceptanceError("installed Web Shell child identity is invalid")
    return observed, group, arguments


def _command_output(command: tuple[str, ...]) -> bytes:
    try:
        result = subprocess.run(
            command,
            check=False,
            close_fds=True,
            cwd="/",
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=PROCESS_QUERY_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WebShellAcceptanceError("installed Web Shell process query failed") from exc
    if result.returncode != 0 or not result.stdout or len(result.stdout) > MAX_PROCESS_QUERY_BYTES:
        raise WebShellAcceptanceError("installed Web Shell process query failed")
    return result.stdout


def _process_group_exists(process_group: int) -> bool:
    try:
        os.killpg(process_group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # A denied signal-zero probe cannot prove absence. Keep the group
        # outstanding until ESRCH or the existing settlement deadline.
        return True
    return True


__all__ = (
    "CoreLossOutcomeUnknown",
    "ParentLossOutcomeUnknown",
    "ProcessLossOutcomeUnknown",
    "ShellLossOutcomeUnknown",
    "SupervisedProcessSet",
    "capture_supervised_processes",
    "force_core_process_loss",
    "force_parent_process_loss",
    "force_shell_process_loss",
    "require_supervised_processes_closed",
    "require_supervised_processes_current",
    "settle_supervised_processes",
)
