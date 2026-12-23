"""Private retained POSIX process-leader and exact process-group custody."""

from __future__ import annotations

import errno
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError

PROCESS_REAP_SECONDS = 10.0
PROCESS_GROUP_QUERY_SECONDS = 2.0
MAX_PROCESS_GROUP_QUERY_BYTES = 4 * 1024 * 1024
PROCESS_CUSTODY_POLL_SECONDS = 0.01


@dataclass(frozen=True, slots=True)
class RetainedLeader:
    returncode: int
    group_only_leader: bool = False


@dataclass(frozen=True, slots=True)
class ProcessGroupMember:
    pid: int
    state: str
    uid: int


class DescendantProcess(RuntimeError):
    def __init__(self, leader: RetainedLeader) -> None:
        super().__init__("retained process group has a descendant")
        self.leader = leader


def require_support(*, label: str) -> None:
    constants = (
        "P_PID",
        "WEXITED",
        "WNOHANG",
        "WNOWAIT",
    )
    functions = (
        "killpg",
        "waitid",
        "waitpid",
        "waitstatus_to_exitcode",
    )
    process_query = Path("/bin/ps")
    if (
        any(not hasattr(os, name) for name in constants)
        or any(not callable(getattr(os, name, None)) for name in functions)
        or not process_query.is_file()
        or not os.access(process_query, os.X_OK)
    ):
        raise ReleaseValidationError(f"{label} retained process custody is unavailable")


def require_suspension_support(*, label: str) -> None:
    require_support(label=label)
    if (
        not hasattr(os, "WSTOPPED")
        or not hasattr(os, "CLD_STOPPED")
        or not callable(getattr(os, "kill", None))
    ):
        raise ReleaseValidationError(f"{label} process suspension custody is unavailable")


def suspend_process_leader(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
    label: str,
) -> None:
    """Stop an exact retained child and confirm it cannot reap its children."""

    require_suspension_support(label=label)
    pid = _process_pid(process, label=label)
    if process.returncode is not None:
        raise ReleaseValidationError(f"{label} process leader custody was lost")
    if observe_leader(process, label=label) is not None:
        raise ReleaseValidationError(f"{label} process leader exited before suspension")
    try:
        os.kill(pid, signal.SIGSTOP)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} process leader suspension failed") from exc
    while True:
        result = _observe_stopped_or_exited(pid, label=label)
        if result is not None:
            code = getattr(result, "si_code", None)
            status = getattr(result, "si_status", None)
            if code == getattr(os, "CLD_STOPPED", 5) and status == signal.SIGSTOP:
                return
            if code in {
                getattr(os, "CLD_EXITED", 1),
                getattr(os, "CLD_KILLED", 2),
                getattr(os, "CLD_DUMPED", 3),
            }:
                raise ReleaseValidationError(f"{label} process leader exited before suspension")
            raise ReleaseValidationError(f"{label} process suspension status was invalid")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReleaseValidationError(f"{label} process leader suspension timed out")
        time.sleep(min(PROCESS_CUSTODY_POLL_SECONDS, remaining))


def resume_process_leader(process: subprocess.Popen[bytes], *, label: str) -> None:
    """Resume an exact retained child without releasing its PID custody."""

    if process.returncode is not None:
        raise ReleaseValidationError(f"{label} process leader custody was lost")
    try:
        os.kill(_process_pid(process, label=label), signal.SIGCONT)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} process leader resume failed") from exc


def wait_for_leader(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
    label: str,
) -> RetainedLeader:
    while True:
        leader = observe_leader(process, label=label)
        if leader is not None:
            return leader
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReleaseValidationError(f"{label} timed out")
        time.sleep(min(PROCESS_CUSTODY_POLL_SECONDS, remaining))


def observe_leader(
    process: subprocess.Popen[bytes],
    *,
    label: str,
) -> RetainedLeader | None:
    """Observe exit without reaping, so the owned PID/PGID cannot be recycled."""

    pid = _process_pid(process, label=label)
    if process.returncode is not None:
        raise ReleaseValidationError(f"{label} process leader custody was lost")
    try:
        while True:
            try:
                result = os.waitid(
                    os.P_PID,
                    pid,
                    os.WEXITED | os.WNOHANG | os.WNOWAIT,
                )
            except InterruptedError:
                continue
            break
    except AttributeError as exc:
        raise ReleaseValidationError(f"{label} retained process inspection is unavailable") from exc
    except ChildProcessError as exc:
        raise ReleaseValidationError(f"{label} process leader custody was lost") from exc
    except OSError as exc:
        if exc.errno == errno.ECHILD:
            raise ReleaseValidationError(f"{label} process leader custody was lost") from exc
        raise ReleaseValidationError(f"{label} retained process inspection failed") from exc
    if result is None:
        return None
    if result.si_pid != pid:
        raise ReleaseValidationError(f"{label} process leader custody was lost")
    return RetainedLeader(_waitid_returncode(result, label=label))


def complete_process(
    process: subprocess.Popen[bytes],
    *,
    leader: RetainedLeader,
    label: str,
) -> tuple[int, bool]:
    try:
        if leader.group_only_leader or freeze_and_require_only_leader(
            process,
            leader=leader,
            label=label,
        ):
            return _reap_retained_leader(process, leader=leader, label=label), False
        abort_process(process, label=label)
        return _reaped_returncode(process, label=label), True
    except BaseException:
        if process.returncode is None:
            abort_process(process, label=label)
        raise


def freeze_and_require_only_leader(
    process: subprocess.Popen[bytes],
    *,
    leader: RetainedLeader,
    label: str,
) -> bool:
    """Fence the retained session, then inspect its exact bounded membership."""

    pid = _process_pid(process, label=label)
    fence_succeeded = False
    try:
        os.killpg(pid, signal.SIGSTOP)
    except ProcessLookupError, PermissionError:
        pass
    except OSError as exc:
        raise ReleaseValidationError(f"{label} process group fence failed") from exc
    else:
        fence_succeeded = True
    deadline = time.monotonic() + PROCESS_REAP_SECONDS
    while True:
        members = _retained_process_group_members(pid, label=label)
        _require_retained_leader_member(members, pid=pid, leader=leader, label=label)
        descendants = tuple(member for member in members if member.pid != pid)
        if not descendants:
            return True
        if not fence_succeeded or any(member.uid != os.geteuid() for member in descendants):
            raise ReleaseValidationError(f"{label} process group custody was lost")
        if all(member.state[:1] in {"T", "Z"} for member in descendants):
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReleaseValidationError(f"{label} process group fence timed out")
        time.sleep(min(PROCESS_CUSTODY_POLL_SECONDS, remaining))
        try:
            os.killpg(pid, signal.SIGSTOP)
        except (ProcessLookupError, PermissionError) as exc:
            raise ReleaseValidationError(f"{label} process group custody was lost") from exc
        except OSError as exc:
            raise ReleaseValidationError(f"{label} process group fence failed") from exc


def abort_process(process: subprocess.Popen[bytes], *, label: str) -> None:
    """Hard-settle an owned group before the exact leader is reaped."""

    if process.returncode is not None:
        return
    leader = observe_leader(process, label=label)
    signal_failure: ReleaseValidationError | None = None
    custody_failure: BaseException | None = None
    group_signalled = False
    try:
        os.killpg(_process_pid(process, label=label), signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        # The retained child may have exited between waitid and killpg.
        leader = leader or observe_leader(process, label=label)
        if leader is None:
            signal_failure = ReleaseValidationError(f"{label} process group custody was lost")
            _kill_retained_leader_exact(process, label=label)
        else:
            try:
                members = _retained_process_group_members(process.pid, label=label)
                _require_retained_leader_member(
                    members,
                    pid=process.pid,
                    leader=leader,
                    label=label,
                )
            except BaseException as exc:
                custody_failure = exc
            else:
                if any(member.pid != process.pid for member in members):
                    signal_failure = ReleaseValidationError(
                        f"{label} process group custody was lost"
                    )
    except OSError as exc:
        signal_failure = ReleaseValidationError(f"{label} process group cleanup failed")
        if leader is None:
            _kill_retained_leader_exact(process, label=label)
        signal_failure.__cause__ = exc
    else:
        group_signalled = True

    if leader is None:
        leader = wait_for_leader(
            process,
            deadline=time.monotonic() + PROCESS_REAP_SECONDS,
            label=label,
        )
    try:
        if group_signalled:
            _wait_for_only_retained_leader(process, leader=leader, label=label)
    finally:
        _reap_retained_leader(process, leader=leader, label=label)
    if custody_failure is not None:
        raise custody_failure
    if signal_failure is not None:
        raise signal_failure


def _waitid_returncode(result: object, *, label: str) -> int:
    code = getattr(result, "si_code", None)
    status = getattr(result, "si_status", None)
    if type(status) is not int or status < 0:
        raise ReleaseValidationError(f"{label} process exit status was invalid")
    if code == getattr(os, "CLD_EXITED", 1):
        return status
    if (
        code
        in {
            getattr(os, "CLD_KILLED", 2),
            getattr(os, "CLD_DUMPED", 3),
        }
        and status > 0
    ):
        return -status
    raise ReleaseValidationError(f"{label} process exit status was invalid")


def _observe_stopped_or_exited(pid: int, *, label: str) -> object | None:
    try:
        while True:
            try:
                result = os.waitid(
                    os.P_PID,
                    pid,
                    os.WEXITED | os.WSTOPPED | os.WNOHANG | os.WNOWAIT,
                )
            except InterruptedError:
                continue
            break
    except (ChildProcessError, OSError) as exc:
        raise ReleaseValidationError(f"{label} process leader custody was lost") from exc
    if result is not None and getattr(result, "si_pid", None) != pid:
        raise ReleaseValidationError(f"{label} process leader custody was lost")
    return result


def _kill_retained_leader_exact(process: subprocess.Popen[bytes], *, label: str) -> None:
    try:
        os.kill(_process_pid(process, label=label), signal.SIGKILL)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} process leader cleanup failed") from exc


def _wait_for_only_retained_leader(
    process: subprocess.Popen[bytes],
    *,
    leader: RetainedLeader,
    label: str,
) -> None:
    deadline = time.monotonic() + PROCESS_REAP_SECONDS
    while True:
        members = _retained_process_group_members(process.pid, label=label)
        _require_retained_leader_member(
            members,
            pid=process.pid,
            leader=leader,
            label=label,
        )
        if all(member.pid == process.pid for member in members):
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReleaseValidationError(f"{label} descendant process group did not drain")
        time.sleep(min(PROCESS_CUSTODY_POLL_SECONDS, remaining))


def _retained_process_group_members(
    process_group_id: int,
    *,
    label: str,
) -> tuple[ProcessGroupMember, ...]:
    try:
        result = subprocess.run(
            (
                "/bin/ps",
                "-g",
                str(process_group_id),
                "-o",
                "pid=,pgid=,state=,uid=",
            ),
            check=False,
            close_fds=True,
            cwd="/",
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=PROCESS_GROUP_QUERY_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReleaseValidationError(f"{label} process group inspection failed") from exc
    if result.returncode != 0 or len(result.stdout) > MAX_PROCESS_GROUP_QUERY_BYTES:
        raise ReleaseValidationError(f"{label} process group inspection failed")
    members: list[ProcessGroupMember] = []
    seen: set[int] = set()
    try:
        lines = result.stdout.decode("ascii").splitlines()
        for line in lines:
            fields = line.split()
            if len(fields) != 4:
                raise ValueError("invalid ps record")
            raw_pid, raw_group, state, raw_uid = fields
            pid = int(raw_pid)
            group = int(raw_group)
            uid = int(raw_uid)
            if pid <= 0 or group < 0 or uid < 0 or not state or len(state) > 16 or pid in seen:
                raise ValueError("invalid ps record")
            seen.add(pid)
            if group == process_group_id:
                members.append(ProcessGroupMember(pid=pid, state=state, uid=uid))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ReleaseValidationError(f"{label} process group inspection failed") from exc
    return tuple(members)


def _require_retained_leader_member(
    members: tuple[ProcessGroupMember, ...],
    *,
    pid: int,
    leader: RetainedLeader,
    label: str,
) -> None:
    del leader
    found = tuple(member for member in members if member.pid == pid)
    if len(found) != 1 or found[0].uid != os.geteuid() or not found[0].state.startswith("Z"):
        raise ReleaseValidationError(f"{label} process leader custody was lost")


def _reap_retained_leader(
    process: subprocess.Popen[bytes],
    *,
    leader: RetainedLeader,
    label: str,
) -> int:
    pid = _process_pid(process, label=label)
    while True:
        try:
            waited, status = os.waitpid(pid, 0)
        except InterruptedError:
            continue
        except (ChildProcessError, OSError) as exc:
            raise ReleaseValidationError(f"{label} process leader could not be reaped") from exc
        break
    if waited != pid:
        raise ReleaseValidationError(f"{label} process leader custody was lost")
    # The exact waitpid above released the numeric coordinate.  Mark the Popen
    # reaped before any status conversion can fail, so no recovery path can
    # subsequently signal a recycled PID/PGID.
    process.returncode = leader.returncode
    try:
        returncode = os.waitstatus_to_exitcode(status)
    except ValueError as exc:
        raise ReleaseValidationError(f"{label} process exit status was invalid") from exc
    if returncode != leader.returncode:
        raise ReleaseValidationError(f"{label} process exit status changed")
    return returncode


def _reaped_returncode(process: subprocess.Popen[bytes], *, label: str) -> int:
    value = process.returncode
    if type(value) is not int:
        raise ReleaseValidationError(f"{label} process leader could not be reaped")
    return value


def _process_pid(process: subprocess.Popen[bytes], *, label: str) -> int:
    value = process.pid
    if type(value) is not int or value <= 1:
        raise ReleaseValidationError(f"{label} process identity was invalid")
    return value


__all__ = (
    "DescendantProcess",
    "RetainedLeader",
    "abort_process",
    "complete_process",
    "freeze_and_require_only_leader",
    "observe_leader",
    "require_support",
    "require_suspension_support",
    "resume_process_leader",
    "suspend_process_leader",
    "wait_for_leader",
)
