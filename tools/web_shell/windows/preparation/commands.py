"""Bounded Windows preparation commands using exact process and job handles.

This builder primitive does not authenticate executable inputs, register services
or provide a sandbox. It runs only explicitly selected local executables. Native
execution remains an R&D gate; no caller is silently switched from POSIX custody.
"""

from __future__ import annotations

import ctypes as c
import math
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

from branespace.app.runtime.computer_windows.native import (
    DWORD,
    HANDLE,
    SIZE,
    ExtendedJobLimits,
    StartupInfoEx,
    WindowsProcessApi,
    WindowsProcessReceipt,
)
from branespace.app.runtime.desktop.files import directory, json_bytes, write_bytes
from branespace.bootstrap.windows.custody import private_directory
from tools.release_foundation.errors import ReleaseValidationError

MAX_OUTPUT = 1024 * 1024
_ERROR = "Windows preparation process custody is unavailable"


class _Accounting(c.Structure):
    _fields_ = [
        ("times", c.c_int64 * 4),
        ("page_faults", DWORD),
        ("total", DWORD),
        ("active", DWORD),
        ("terminated", DWORD),
    ]


class BuildApi(WindowsProcessApi):
    """Reuse the current Win32 declarations; add only job accounting."""

    def __init__(self):
        super().__init__()
        function = c.WinDLL("kernel32", use_last_error=True).QueryInformationJobObject
        function.argtypes = [HANDLE, c.c_int32, HANDLE, DWORD, c.POINTER(DWORD)]
        function.restype = c.c_int32
        self.query_job = function

    def active(self, job):
        result, length = _Accounting(), DWORD()
        if not self.query_job(job, 1, c.byref(result), c.sizeof(result), c.byref(length)):
            raise RuntimeError(_ERROR)
        if length.value != c.sizeof(result) or result.active > result.total:
            raise RuntimeError(_ERROR)
        return result.active


def _validate(command, label, timeout):
    if (
        not isinstance(command, (list, tuple))
        or not 1 <= len(command) <= 128
        or any(type(value) is not str or "\0" in value for value in command)
        or type(label) is not str
        or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", label)
        or type(timeout) not in (int, float)
        or not math.isfinite(timeout)
        or not 0 < timeout <= 600
    ):
        raise ReleaseValidationError("Windows preparation command bounds are invalid")
    spelling = command[0]
    if re.match(r"^\\\\\?\\[A-Za-z]:\\", spelling):
        spelling = spelling[4:]
    path = PureWindowsPath(spelling)
    if (
        not path.is_absolute()
        or not re.fullmatch(r"[A-Za-z]:", path.drive)
        or ".." in path.parts
        or path.suffix.lower() != ".exe"
    ):
        raise ReleaseValidationError("Windows preparation requires an absolute local executable")
    encoded = subprocess.list2cmdline(command)
    if len(encoded.encode("utf-16-le")) // 2 + 1 > 32767:
        raise ReleaseValidationError("Windows preparation command exceeds its argument bound")
    return encoded


def _environment(api, temporary):
    values = {"TEMP": str(temporary), "TMP": str(temporary)}
    for name, function in (("SYSTEMROOT", api.windows_directory), ("PATH", api.system_directory)):
        value = c.create_unicode_buffer(4096)
        length = function(value, len(value))
        if not 0 < length < len(value):
            raise RuntimeError(_ERROR)
        values[name] = value.value
    values["WINDIR"] = values["SYSTEMROOT"]
    return c.create_unicode_buffer(
        "\0".join(f"{name}={value}" for name, value in sorted(values.items())) + "\0\0"
    )


def _attempt_directory(workspace, label):
    # Native exclusive creation reserves the attempt even before it emits output.
    # Refuse a prior attempt; a retry must use a fresh, explicitly chosen label.
    with private_directory(workspace) as parent:
        with parent.api.security.descriptor("mutable") as descriptor:
            handle = parent.api.open(
                parent.handle, label, directory=True, create=True, descriptor=descriptor
            )
        try:
            if parent.api.security.inspect(handle) != "mutable":
                raise ReleaseValidationError("Windows preparation attempt is not private")
            parent.api.flush(handle)
            parent.flush()
        finally:
            parent.api.close(handle)
    return workspace / label


def _write_log(path, raw):
    # Operational service records have a 64 KiB limit and forbid empty files.
    # Preparation logs instead use the native writer's explicit capture bound.
    # An empty stream has no log file; progress records its zero byte count.
    if raw:
        with private_directory(path.parent) as parent:
            parent.publish(path.name, raw, MAX_OUTPUT, replace=True)


def _native_handle(descriptor):
    import msvcrt

    return msvcrt.get_osfhandle(descriptor)


@contextmanager
def _attributes(api, handles, job):
    size = SIZE()
    if api.init_attributes(None, 2, 0, c.byref(size)):
        raise RuntimeError(_ERROR)
    if api.last_error() != 122 or not 0 < size.value <= 65536:
        raise RuntimeError(_ERROR)
    buffer = c.create_string_buffer(size.value)
    if not api.init_attributes(buffer, 2, 0, c.byref(size)):
        raise RuntimeError(_ERROR)
    try:
        inherited, jobs = (HANDLE * 3)(*handles), (HANDLE * 1)(job)
        for key, value in ((0x20002, inherited), (0x2000D, jobs)):
            if not api.update_attributes(buffer, 0, key, value, c.sizeof(value), None, None):
                raise RuntimeError(_ERROR)
        yield buffer
    finally:
        api.delete_attributes(buffer)


def _spawn(receipt, encoded, command, workspace, temporary, outputs):
    """Keep the receipt even if a native call returns handles then interrupts."""
    api = receipt.api
    receipt.job = api.create_job(None, None)
    if not receipt.job:
        raise RuntimeError(_ERROR)
    limits = ExtendedJobLimits()
    limits.basic.flags = 0x2000  # KILL_ON_JOB_CLOSE; no breakaway allowance.
    if not api.set_job(receipt.job, 9, c.byref(limits), c.sizeof(limits)):
        raise RuntimeError(_ERROR)
    descriptors = []
    try:
        descriptors.append(os.open(os.devnull, os.O_RDONLY))
        for _ in range(2):
            reader, writer = os.pipe()
            outputs.append(reader)
            descriptors.append(writer)
            os.set_blocking(reader, False)
        for descriptor in descriptors:
            os.set_inheritable(descriptor, True)
        handles = tuple(_native_handle(descriptor) for descriptor in descriptors)
        startup = StartupInfoEx()
        startup.startup.size = c.sizeof(startup)
        startup.startup.flags = 0x100  # STARTF_USESTDHANDLES
        startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = handles
        with _attributes(api, handles, receipt.job) as attributes:
            startup.attributes = c.addressof(attributes)
            environment = _environment(api, temporary)
            succeeded = api.create_process(
                command[0],
                c.create_unicode_buffer(encoded),
                None,
                None,
                True,
                0x08080400,
                environment,
                str(workspace),
                c.byref(startup),
                c.byref(receipt.info),
            )
            receipt.launch_succeeded = bool(
                succeeded and receipt.info.process and receipt.info.thread and receipt.pid
            )
        if not receipt.launch_succeeded:
            raise RuntimeError(_ERROR)
        receipt.close_field("thread")
    finally:
        for descriptor in descriptors:
            os.close(descriptor)


def _collect(receipt, outputs, captured, logs, deadline):
    open_streams = set(range(2))
    code, exited = None, None
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError("Windows preparation command exceeded its deadline")
        changed = False
        for index in tuple(open_streams):
            try:
                raw = os.read(outputs[index], min(65536, MAX_OUTPUT - len(captured[index]) + 1))
            except BlockingIOError:
                continue
            if not raw:
                open_streams.remove(index)
                continue
            available = MAX_OUTPUT - len(captured[index])
            captured[index].extend(raw[:available])
            _write_log(logs[index], bytes(captured[index]))
            if len(raw) > available:
                raise ReleaseValidationError("Windows preparation output exceeded its bound")
            changed = True
        status = receipt.api.wait(receipt.info.process, 0)
        if status == 0 and code is None:
            value = DWORD()
            if not receipt.api.exit_code(receipt.info.process, c.byref(value)):
                raise RuntimeError(_ERROR)
            code, exited = value.value, time.monotonic()
        elif status not in (0, 258):
            raise RuntimeError(_ERROR)
        if code is not None:
            active = receipt.api.active(receipt.job)
            if not active and not open_streams:
                return code
            if active and time.monotonic() - exited >= 1:
                raise ReleaseValidationError("Windows preparation command left a descendant")
        if not changed:
            time.sleep(min(0.01, max(0, deadline - time.monotonic())))


def _cleanup(receipt):
    """Stop only this exact job, confirm emptiness, then close every retained handle."""
    failure = None
    try:
        if receipt.job:
            try:
                active = receipt.api.active(receipt.job)
            except BaseException:
                receipt.terminate()
                raise
            if active:
                receipt.terminate()
            deadline = time.monotonic() + 5
            while receipt.api.active(receipt.job):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Windows preparation cleanup was not confirmed")
                time.sleep(0.01)
        if receipt.info.process and receipt.api.wait(receipt.info.process, 5000) != 0:
            raise RuntimeError("Windows preparation process exit was not confirmed")
    except BaseException as error:
        failure = error
    finally:
        for name in ("job", "thread", "process"):
            try:
                receipt.close_field(name)
            except BaseException as error:
                failure = failure or error
    if failure:
        raise failure


def run_step(command: list[str], *, workspace: Path, label: str, timeout: float = 180) -> bytes:
    """Run one builder command; retain bounded separate logs even on failure."""
    encoded = _validate(command, label, timeout)
    if sys.platform != "win32" or c.sizeof(HANDLE) != 8:
        raise ReleaseValidationError("Run Windows preparation commands on native 64-bit Windows")
    directory(workspace, private=True)
    attempt = _attempt_directory(workspace, label)
    temporary = attempt / "temporary"
    directory(temporary, private=True, create=True)
    logs = (attempt / "stdout.log", attempt / "stderr.log")
    state = workspace / "progress.json"
    write_bytes(state, json_bytes({"phase": label, "state": "running"}), replace=True)
    write_bytes(attempt / "progress.json", json_bytes({"phase": label, "state": "running"}))
    receipt, outputs, captured = None, [], [bytearray(), bytearray()]
    failure, cleanup_confirmed, code = None, False, None
    deadline = time.monotonic() + timeout
    try:
        receipt = WindowsProcessReceipt(BuildApi())
        _spawn(receipt, encoded, command, workspace, temporary, outputs)
        code = _collect(receipt, outputs, captured, logs, deadline)
        if code:
            raise ReleaseValidationError("Windows preparation command returned a failure")
    except BaseException as error:
        failure = error
    finally:
        try:
            if receipt is not None:
                _cleanup(receipt)
            cleanup_confirmed = True
        except BaseException as error:
            failure = failure or error
        for descriptor in outputs:
            try:
                os.close(descriptor)
            except OSError as error:
                failure = failure or error
        record = {
            "phase": label,
            "state": "failed" if failure else "passed",
            "cleanup_confirmed": cleanup_confirmed,
            "returncode": code,
            "stdout_bytes": len(captured[0]),
            "stderr_bytes": len(captured[1]),
        }
        if failure:
            record["error_type"] = type(failure).__name__
        write_bytes(attempt / "progress.json", json_bytes(record), replace=True)
        write_bytes(state, json_bytes(record), replace=True)
    if failure:
        raise failure
    return bytes(captured[0])
