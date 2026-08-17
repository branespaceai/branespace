"""Absolute-deadline process acquisition, bounded capture, and group custody."""

from __future__ import annotations

import os
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError

DEFAULT_MAX_CAPTURE_BYTES = 1024 * 1024
PROCESS_REAP_SECONDS = 10.0
MAX_INPUT_BYTES = 1024 * 1024


@dataclass(slots=True)
class _AcquisitionState:
    lock: threading.Lock = field(default_factory=threading.Lock)
    ready: threading.Event = field(default_factory=threading.Event)
    process: subprocess.Popen[bytes] | None = None
    error: BaseException | None = None
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class CapturedProcessResult:
    """One bounded process result with independently captured output streams."""

    returncode: int
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True, slots=True)
class LoggedProcessResult:
    """One process result whose bounded streams were written incrementally."""

    returncode: int
    stdout_bytes: int
    stderr_bytes: int


def run_captured_process_result(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float,
    label: str,
    maximum_stdout_bytes: int = DEFAULT_MAX_CAPTURE_BYTES,
    maximum_stderr_bytes: int = DEFAULT_MAX_CAPTURE_BYTES,
    input_bytes: bytes | None = None,
    child_umask: int | None = None,
    forward_output: bool = False,
) -> CapturedProcessResult:
    """Capture both streams under one deadline and retain no unbounded output."""

    if (
        timeout_seconds <= 0
        or not 0 < maximum_stdout_bytes <= 64 * 1024 * 1024
        or not 0 < maximum_stderr_bytes <= 64 * 1024 * 1024
        or (input_bytes is not None and type(input_bytes) is not bytes)
        or (input_bytes is not None and len(input_bytes) > MAX_INPUT_BYTES)
        or type(forward_output) is not bool
        or (
            child_umask is not None
            and (type(child_umask) is not int or not 0 <= child_umask <= 0o777)
        )
    ):
        raise ReleaseValidationError(f"{label} process bounds are invalid")
    _validate_process_request(arguments, cwd=cwd, label=label)
    deadline = time.monotonic() + timeout_seconds
    try:
        with ExitStack() as stack:
            input_descriptor: int | None = None
            if input_bytes is not None:
                input_stream = stack.enter_context(tempfile.TemporaryFile())
                input_stream.write(input_bytes)
                input_stream.seek(0)
                input_descriptor = os.dup(input_stream.fileno())
            process = _acquire_process(
                arguments,
                cwd=cwd,
                environment=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=(subprocess.DEVNULL if input_descriptor is None else input_descriptor),
                owned_stdin=input_descriptor,
                deadline=deadline,
                label=label,
                child_umask=child_umask,
            )
    except TimeoutError as exc:
        raise ReleaseValidationError(f"{label} timed out") from exc
    if process.stdout is None or process.stderr is None:
        _terminate_process_group(process, leader_reaped=False, label=label)
        raise ReleaseValidationError(f"{label} output custody failed")
    try:
        return_code, stdout, stderr = _bounded_streams(
            process,
            deadline=deadline,
            maximum_stdout_bytes=maximum_stdout_bytes,
            maximum_stderr_bytes=maximum_stderr_bytes,
            label=label,
            forward_output=forward_output,
        )
    except BaseException:
        if process.poll() is None:
            _terminate_process_group(process, leader_reaped=False, label=label)
        elif _process_group_exists(process.pid, label=label):
            _terminate_process_group(process, leader_reaped=True, label=label)
        raise
    finally:
        process.stdout.close()
        process.stderr.close()
    if _process_group_exists(process.pid, label=label):
        _terminate_process_group(process, leader_reaped=True, label=label)
        raise ReleaseValidationError(f"{label} left a descendant process")
    return CapturedProcessResult(return_code, stdout, stderr)


def run_captured_process_bytes(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float,
    label: str,
    maximum_bytes: int = DEFAULT_MAX_CAPTURE_BYTES,
    capture_stderr: bool = False,
    input_bytes: bytes | None = None,
    child_umask: int | None = None,
) -> bytes:
    """Capture stdout under one deadline without retaining unbounded child output."""

    if (
        timeout_seconds <= 0
        or not 0 < maximum_bytes <= 64 * 1024 * 1024
        or (input_bytes is not None and type(input_bytes) is not bytes)
        or (input_bytes is not None and len(input_bytes) > MAX_INPUT_BYTES)
        or (
            child_umask is not None
            and (type(child_umask) is not int or not 0 <= child_umask <= 0o777)
        )
    ):
        raise ReleaseValidationError(f"{label} process bounds are invalid")
    _validate_process_request(arguments, cwd=cwd, label=label)
    deadline = time.monotonic() + timeout_seconds
    try:
        with ExitStack() as stack:
            input_descriptor: int | None = None
            if input_bytes is not None:
                input_stream = stack.enter_context(tempfile.TemporaryFile())
                input_stream.write(input_bytes)
                input_stream.seek(0)
                input_descriptor = os.dup(input_stream.fileno())
            process = _acquire_process(
                arguments,
                cwd=cwd,
                environment=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if capture_stderr else subprocess.DEVNULL,
                stdin=(subprocess.DEVNULL if input_descriptor is None else input_descriptor),
                owned_stdin=input_descriptor,
                deadline=deadline,
                label=label,
                child_umask=child_umask,
            )
    except TimeoutError as exc:
        raise ReleaseValidationError(f"{label} timed out") from exc
    if process.stdout is None:
        _terminate_process_group(process, leader_reaped=False, label=label)
        raise ReleaseValidationError(f"{label} output custody failed")
    try:
        return_code, captured = _bounded_stdout(
            process,
            deadline=deadline,
            maximum_bytes=maximum_bytes,
            label=label,
        )
    except BaseException:
        if process.poll() is None:
            _terminate_process_group(process, leader_reaped=False, label=label)
        elif _process_group_exists(process.pid, label=label):
            _terminate_process_group(process, leader_reaped=True, label=label)
        raise
    finally:
        process.stdout.close()
    if return_code != 0:
        if _process_group_exists(process.pid, label=label):
            _terminate_process_group(process, leader_reaped=True, label=label)
        raise ReleaseValidationError(f"{label} failed")
    if _process_group_exists(process.pid, label=label):
        _terminate_process_group(process, leader_reaped=True, label=label)
        raise ReleaseValidationError(f"{label} left a descendant process")
    return captured


def run_captured_process_text(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float,
    label: str,
    maximum_bytes: int = DEFAULT_MAX_CAPTURE_BYTES,
    capture_stderr: bool = False,
    input_bytes: bytes | None = None,
    child_umask: int | None = None,
) -> str:
    """Return strict UTF-8 stdout from one bounded captured process."""

    raw = run_captured_process_bytes(
        arguments,
        cwd=cwd,
        environment=environment,
        timeout_seconds=timeout_seconds,
        label=label,
        maximum_bytes=maximum_bytes,
        capture_stderr=capture_stderr,
        input_bytes=input_bytes,
        child_umask=child_umask,
    )
    try:
        return raw.decode("utf-8").strip()
    except UnicodeError as exc:
        raise ReleaseValidationError(f"{label} output is invalid") from exc


def run_process_no_output(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float,
    label: str,
) -> None:
    """Run an exact argv under one deadline while discarding both output streams."""

    deadline = time.monotonic() + timeout_seconds
    try:
        process = _acquire_process(
            arguments,
            cwd=cwd,
            environment=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            owned_stdin=None,
            deadline=deadline,
            label=label,
        )
    except TimeoutError as exc:
        raise ReleaseValidationError(f"{label} timed out") from exc
    try:
        return_code = process.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired as exc:
        _terminate_process_group(process, leader_reaped=False, label=label)
        raise ReleaseValidationError(f"{label} timed out") from exc
    except BaseException:
        _terminate_process_group(process, leader_reaped=False, label=label)
        raise
    if return_code != 0:
        if _process_group_exists(process.pid, label=label):
            _terminate_process_group(process, leader_reaped=True, label=label)
        raise ReleaseValidationError(f"{label} failed")
    if _process_group_exists(process.pid, label=label):
        _terminate_process_group(process, leader_reaped=True, label=label)
        raise ReleaseValidationError(f"{label} left a descendant process")


def run_process_with_logged_output(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float,
    label: str,
    log_descriptor: int,
    maximum_stdout_bytes: int,
    maximum_stderr_bytes: int,
    heartbeat_seconds: float,
    heartbeat: Callable[[float, int, int, float], None],
) -> LoggedProcessResult:
    """Write both bounded child streams to one retained log under one deadline."""

    if (
        timeout_seconds <= 0
        or type(log_descriptor) is not int
        or log_descriptor < 0
        or not 0 < maximum_stdout_bytes <= 64 * 1024 * 1024
        or not 0 < maximum_stderr_bytes <= 64 * 1024 * 1024
        or heartbeat_seconds <= 0
        or not callable(heartbeat)
    ):
        raise ReleaseValidationError(f"{label} process bounds are invalid")
    _validate_process_request(arguments, cwd=cwd, label=label)
    started = time.monotonic()
    deadline = started + timeout_seconds
    try:
        process = _acquire_process(
            arguments,
            cwd=cwd,
            environment=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            owned_stdin=None,
            deadline=deadline,
            label=label,
        )
    except TimeoutError as exc:
        raise ReleaseValidationError(f"{label} timed out") from exc
    if process.stdout is None or process.stderr is None:
        _terminate_process_group(process, leader_reaped=False, label=label)
        raise ReleaseValidationError(f"{label} output custody failed")
    try:
        return_code, stdout_bytes, stderr_bytes = _bounded_streams_to_log(
            process,
            deadline=deadline,
            started=started,
            log_descriptor=log_descriptor,
            maximum_stdout_bytes=maximum_stdout_bytes,
            maximum_stderr_bytes=maximum_stderr_bytes,
            heartbeat_seconds=heartbeat_seconds,
            heartbeat=heartbeat,
            label=label,
        )
    except BaseException:
        if process.poll() is None:
            _terminate_process_group(process, leader_reaped=False, label=label)
        elif _process_group_exists(process.pid, label=label):
            _terminate_process_group(process, leader_reaped=True, label=label)
        raise
    finally:
        process.stdout.close()
        process.stderr.close()
    if _process_group_exists(process.pid, label=label):
        _terminate_process_group(process, leader_reaped=True, label=label)
        raise ReleaseValidationError(f"{label} left a descendant process")
    return LoggedProcessResult(return_code, stdout_bytes, stderr_bytes)


def _bounded_stdout(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
    maximum_bytes: int,
    label: str,
) -> tuple[int, bytes]:
    stream = process.stdout
    if stream is None:
        raise ReleaseValidationError(f"{label} output custody failed")
    descriptor = stream.fileno()
    os.set_blocking(descriptor, False)
    selector = selectors.DefaultSelector()
    selector.register(descriptor, selectors.EVENT_READ)
    captured = bytearray()
    eof = False
    return_code: int | None = None
    try:
        while not eof or return_code is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_process_group(
                    process,
                    leader_reaped=return_code is not None,
                    label=label,
                )
                raise ReleaseValidationError(f"{label} timed out")
            for _key, _events in selector.select(timeout=min(remaining, 0.05)):
                while True:
                    try:
                        chunk = os.read(descriptor, 64 * 1024)
                    except BlockingIOError:
                        break
                    if not chunk:
                        eof = True
                        selector.unregister(descriptor)
                        break
                    captured.extend(chunk)
                    if len(captured) > maximum_bytes:
                        _terminate_process_group(
                            process,
                            leader_reaped=return_code is not None,
                            label=label,
                        )
                        raise ReleaseValidationError(f"{label} output exceeded its bound")
            if return_code is None:
                return_code = process.poll()
            if (
                return_code is not None
                and not eof
                and _process_group_exists(process.pid, label=label)
            ):
                _terminate_process_group(process, leader_reaped=True, label=label)
                raise ReleaseValidationError(f"{label} left a descendant process")
    finally:
        selector.close()
    return return_code, bytes(captured)


def _bounded_streams(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
    maximum_stdout_bytes: int,
    maximum_stderr_bytes: int,
    label: str,
    forward_output: bool = False,
) -> tuple[int, bytes, bytes]:
    streams = {"stdout": process.stdout, "stderr": process.stderr}
    if any(stream is None for stream in streams.values()):
        raise ReleaseValidationError(f"{label} output custody failed")
    selector = selectors.DefaultSelector()
    captures = {"stdout": bytearray(), "stderr": bytearray()}
    bounds = {
        "stdout": maximum_stdout_bytes,
        "stderr": maximum_stderr_bytes,
    }
    open_streams: set[str] = set()
    for name, stream in streams.items():
        if stream is None:  # pragma: no cover - narrowed above
            continue
        descriptor = stream.fileno()
        os.set_blocking(descriptor, False)
        selector.register(descriptor, selectors.EVENT_READ, name)
        open_streams.add(name)
    return_code: int | None = None
    try:
        while open_streams or return_code is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_process_group(
                    process,
                    leader_reaped=return_code is not None,
                    label=label,
                )
                raise ReleaseValidationError(f"{label} timed out")
            for key, _events in selector.select(timeout=min(remaining, 0.05)):
                name = key.data
                while True:
                    try:
                        chunk = os.read(key.fd, 64 * 1024)
                    except BlockingIOError:
                        break
                    if not chunk:
                        selector.unregister(key.fd)
                        open_streams.remove(name)
                        break
                    if forward_output and len(captures[name]) + len(chunk) > bounds[name]:
                        allowed = bounds[name] - len(captures[name])
                        if allowed:
                            forwarded = chunk[:allowed]
                            _write_all(1 if name == "stdout" else 2, forwarded, label=label)
                            captures[name].extend(forwarded)
                        _terminate_process_group(
                            process,
                            leader_reaped=return_code is not None,
                            label=label,
                        )
                        raise ReleaseValidationError(f"{label} {name} exceeded its bound")
                    captures[name].extend(chunk)
                    if len(captures[name]) > bounds[name]:
                        _terminate_process_group(
                            process,
                            leader_reaped=return_code is not None,
                            label=label,
                        )
                        raise ReleaseValidationError(f"{label} {name} exceeded its bound")
                    if forward_output:
                        _write_all(1 if name == "stdout" else 2, chunk, label=label)
            if return_code is None:
                return_code = process.poll()
            if (
                return_code is not None
                and open_streams
                and _process_group_exists(process.pid, label=label)
            ):
                _terminate_process_group(process, leader_reaped=True, label=label)
                raise ReleaseValidationError(f"{label} left a descendant process")
    finally:
        selector.close()
    return return_code, bytes(captures["stdout"]), bytes(captures["stderr"])


def _bounded_streams_to_log(
    process: subprocess.Popen[bytes],
    *,
    deadline: float,
    started: float,
    log_descriptor: int,
    maximum_stdout_bytes: int,
    maximum_stderr_bytes: int,
    heartbeat_seconds: float,
    heartbeat: Callable[[float, int, int, float], None],
    label: str,
) -> tuple[int, int, int]:
    streams = {"stdout": process.stdout, "stderr": process.stderr}
    if any(stream is None for stream in streams.values()):
        raise ReleaseValidationError(f"{label} output custody failed")
    selector = selectors.DefaultSelector()
    counts = {"stdout": 0, "stderr": 0}
    bounds = {
        "stdout": maximum_stdout_bytes,
        "stderr": maximum_stderr_bytes,
    }
    open_streams: set[str] = set()
    for name, stream in streams.items():
        if stream is None:  # pragma: no cover - narrowed above
            continue
        descriptor = stream.fileno()
        os.set_blocking(descriptor, False)
        selector.register(descriptor, selectors.EVENT_READ, name)
        open_streams.add(name)
    return_code: int | None = None
    last_output_at = started
    next_heartbeat = started + heartbeat_seconds
    try:
        while open_streams or return_code is None:
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                _terminate_process_group(
                    process,
                    leader_reaped=return_code is not None,
                    label=label,
                )
                raise ReleaseValidationError(f"{label} timed out")
            wait = min(remaining, max(0.0, next_heartbeat - now), 0.05)
            for key, _events in selector.select(timeout=wait):
                name = key.data
                while True:
                    try:
                        chunk = os.read(key.fd, 64 * 1024)
                    except BlockingIOError:
                        break
                    if not chunk:
                        selector.unregister(key.fd)
                        open_streams.remove(name)
                        break
                    allowed = bounds[name] - counts[name]
                    if len(chunk) > allowed:
                        if allowed:
                            _write_all(log_descriptor, chunk[:allowed], label=label)
                            counts[name] += allowed
                        _terminate_process_group(
                            process,
                            leader_reaped=return_code is not None,
                            label=label,
                        )
                        raise ReleaseValidationError(f"{label} {name} exceeded its bound")
                    _write_all(log_descriptor, chunk, label=label)
                    counts[name] += len(chunk)
                    last_output_at = time.monotonic()
            now = time.monotonic()
            if now >= next_heartbeat:
                heartbeat(
                    now - started,
                    counts["stdout"],
                    counts["stderr"],
                    max(0.0, now - last_output_at),
                )
                next_heartbeat = now + heartbeat_seconds
            if return_code is None:
                return_code = process.poll()
            if (
                return_code is not None
                and open_streams
                and _process_group_exists(process.pid, label=label)
            ):
                _terminate_process_group(process, leader_reaped=True, label=label)
                raise ReleaseValidationError(f"{label} left a descendant process")
    finally:
        selector.close()
    return return_code, counts["stdout"], counts["stderr"]


def _write_all(descriptor: int, contents: bytes, *, label: str) -> None:
    remaining = memoryview(contents)
    try:
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise OSError("short diagnostic write")
            remaining = remaining[written:]
    except OSError as exc:
        raise ReleaseValidationError(f"{label} diagnostic output failed") from exc


def _acquire_process(
    arguments: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    stdout: int,
    stderr: int,
    stdin: int,
    owned_stdin: int | None,
    deadline: float,
    label: str,
    child_umask: int | None = None,
) -> subprocess.Popen[bytes]:
    _validate_process_request(arguments, cwd=cwd, label=label)
    if child_umask is not None and (type(child_umask) is not int or not 0 <= child_umask <= 0o777):
        raise ReleaseValidationError(f"{label} child umask is invalid")
    state = _AcquisitionState()

    def acquire() -> None:
        process: subprocess.Popen[bytes] | None = None
        error: BaseException | None = None
        try:
            process = subprocess.Popen(
                tuple(arguments),
                cwd=cwd,
                env=dict(environment),
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                **({"umask": child_umask} if child_umask is not None else {}),
            )
        except BaseException as exc:
            error = exc
        finally:
            if owned_stdin is not None:
                with suppress(OSError):
                    os.close(owned_stdin)
        with state.lock:
            late = state.cancelled
            if not late:
                state.process = process
                state.error = error
        state.ready.set()
        if late and process is not None:
            with suppress(BaseException):
                _terminate_process_group(process, leader_reaped=False, label=label)

    thread = threading.Thread(
        target=acquire,
        name="branespace-release-popen",
        daemon=True,
    )
    try:
        thread.start()
    except BaseException:
        if owned_stdin is not None:
            with suppress(OSError):
                os.close(owned_stdin)
        raise
    try:
        state.ready.wait(timeout=max(0.0, deadline - time.monotonic()))
    except BaseException:
        process = _cancel_acquisition(state)
        if process is not None:
            _terminate_process_group(process, leader_reaped=False, label=label)
        raise
    expired_process: subprocess.Popen[bytes] | None = None
    with state.lock:
        expired = time.monotonic() >= deadline
        if state.process is not None and not expired:
            return state.process
        if state.process is not None:
            expired_process = state.process
            state.process = None
            state.cancelled = True
            error = None
        elif state.error is not None and not expired:
            error = state.error
        else:
            state.cancelled = True
            error = None
    if expired_process is not None:
        _terminate_process_group(expired_process, leader_reaped=False, label=label)
    if error is None:
        raise TimeoutError("process acquisition exceeded its deadline")
    if isinstance(error, OSError):
        raise ReleaseValidationError(f"{label} process could not start") from error
    raise ReleaseValidationError(f"{label} process acquisition failed") from error


def _cancel_acquisition(state: _AcquisitionState) -> subprocess.Popen[bytes] | None:
    with state.lock:
        if state.process is not None:
            return state.process
        state.cancelled = True
        return None


def _validate_process_request(
    arguments: Sequence[str],
    *,
    cwd: Path,
    label: str,
) -> None:
    if (
        not arguments
        or any(type(argument) is not str or "\0" in argument for argument in arguments)
        or not cwd.is_absolute()
    ):
        raise ReleaseValidationError(f"{label} process arguments are invalid")


def _terminate_process_group(
    process: subprocess.Popen[bytes],
    *,
    leader_reaped: bool,
    label: str,
) -> None:
    signalled = False
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        raise ReleaseValidationError(f"{label} process group custody was lost") from exc
    else:
        signalled = True
    if not leader_reaped:
        try:
            process.wait(timeout=PROCESS_REAP_SECONDS)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReleaseValidationError(f"{label} process leader could not be reaped") from exc
    if not signalled:
        return
    deadline = time.monotonic() + PROCESS_REAP_SECONDS
    while _signalled_process_group_may_remain(process.pid, label=label):
        if time.monotonic() >= deadline:
            raise ReleaseValidationError(f"{label} descendant process group did not drain")
        time.sleep(0.01)


def _signalled_process_group_may_remain(
    process_group_id: int,
    *,
    label: str,
) -> bool:
    """Poll a numeric group coordinate after its SIGKILL call succeeded."""

    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError as exc:
        if sys.platform != "darwin":
            raise ReleaseValidationError(f"{label} process group custody was lost") from exc
        # Darwin rejects the preceding group SIGKILL if any then-current member
        # is foreign.  Its success committed every original member to termination;
        # EPERM at this later coordinate is not evidence of an unsignalled original
        # descendant and may be immediate numeric-PGID reuse.
        return False
    return True


def _process_group_exists(process_group_id: int, *, label: str) -> bool:
    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError as exc:
        raise ReleaseValidationError(f"{label} process group custody was lost") from exc
    return True


__all__ = (
    "CapturedProcessResult",
    "LoggedProcessResult",
    "run_captured_process_bytes",
    "run_captured_process_result",
    "run_captured_process_text",
    "run_process_no_output",
    "run_process_with_logged_output",
)
