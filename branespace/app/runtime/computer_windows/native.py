"""Exact native handles for one Core worker, with atomic parent-owned job custody.

The job is cleanup custody, not a hostile-plugin containment boundary. Numeric
PIDs are descriptive only; no process is reopened or terminated by PID.
"""

from __future__ import annotations

import ctypes as c
import socket
import subprocess
import sys
from contextlib import contextmanager

from branespace.app.runtime.custody.application import windows_application_child

DWORD = c.c_uint32
BOOL = c.c_int32
HANDLE = c.c_void_p
SIZE = c.c_size_t
_FAILURE = "computer supervisor native process custody is unavailable."


class StartupInfo(c.Structure):
    _fields_ = [
        ("size", DWORD),
        ("reserved", HANDLE),
        ("desktop", HANDLE),
        ("title", HANDLE),
        ("x", DWORD),
        ("y", DWORD),
        ("x_size", DWORD),
        ("y_size", DWORD),
        ("x_chars", DWORD),
        ("y_chars", DWORD),
        ("fill", DWORD),
        ("flags", DWORD),
        ("show", c.c_uint16),
        ("reserved_size", c.c_uint16),
        ("reserved_data", HANDLE),
        ("stdin", HANDLE),
        ("stdout", HANDLE),
        ("stderr", HANDLE),
    ]


class StartupInfoEx(c.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", HANDLE)]


class ProcessInfo(c.Structure):
    _fields_ = [("process", HANDLE), ("thread", HANDLE), ("pid", DWORD), ("tid", DWORD)]


class BasicJobLimits(c.Structure):
    _fields_ = [
        ("process_time", c.c_int64),
        ("job_time", c.c_int64),
        ("flags", DWORD),
        ("minimum_working_set", SIZE),
        ("maximum_working_set", SIZE),
        ("active_processes", DWORD),
        ("affinity", SIZE),
        ("priority", DWORD),
        ("scheduling", DWORD),
    ]


class ExtendedJobLimits(c.Structure):
    _fields_ = [
        ("basic", BasicJobLimits),
        ("io", c.c_uint64 * 6),
        ("process_memory", SIZE),
        ("job_memory", SIZE),
        ("peak_process_memory", SIZE),
        ("peak_job_memory", SIZE),
    ]


class WindowsProcessApi:
    def __init__(self):
        if sys.platform != "win32" or c.sizeof(HANDLE) != 8:
            raise RuntimeError(_FAILURE)
        kernel = c.WinDLL("kernel32", use_last_error=True)
        self.last_error = c.get_last_error
        declarations = (
            ("close", "CloseHandle", [HANDLE], BOOL),
            ("create_job", "CreateJobObjectW", [HANDLE, c.c_wchar_p], HANDLE),
            ("set_job", "SetInformationJobObject", [HANDLE, c.c_int32, HANDLE, DWORD], BOOL),
            ("terminate_job", "TerminateJobObject", [HANDLE, DWORD], BOOL),
            (
                "init_attributes",
                "InitializeProcThreadAttributeList",
                [HANDLE, DWORD, DWORD, c.POINTER(SIZE)],
                BOOL,
            ),
            (
                "update_attributes",
                "UpdateProcThreadAttribute",
                [HANDLE, DWORD, SIZE, HANDLE, SIZE, HANDLE, HANDLE],
                BOOL,
            ),
            ("delete_attributes", "DeleteProcThreadAttributeList", [HANDLE], None),
            (
                "create_process",
                "CreateProcessW",
                [
                    c.c_wchar_p,
                    HANDLE,
                    HANDLE,
                    HANDLE,
                    BOOL,
                    DWORD,
                    HANDLE,
                    c.c_wchar_p,
                    c.POINTER(StartupInfoEx),
                    c.POINTER(ProcessInfo),
                ],
                BOOL,
            ),
            ("wait", "WaitForSingleObject", [HANDLE, DWORD], DWORD),
            ("exit_code", "GetExitCodeProcess", [HANDLE, c.POINTER(DWORD)], BOOL),
            ("windows_directory", "GetWindowsDirectoryW", [c.c_wchar_p, DWORD], DWORD),
            ("system_directory", "GetSystemDirectoryW", [c.c_wchar_p, DWORD], DWORD),
        )
        for alias, name, args, result in declarations:
            function = getattr(kernel, name)
            function.argtypes, function.restype = args, result
            setattr(self, alias, function)

    def environment(self):
        values = {}
        for name, function in (
            ("SystemRoot", self.windows_directory),
            ("PATH", self.system_directory),
        ):
            value = c.create_unicode_buffer(4096)
            length = function(value, len(value))
            if not 0 < length < len(value):
                raise RuntimeError(_FAILURE)
            values[name] = value.value
        values["WINDIR"] = values["SystemRoot"]
        return values

    @contextmanager
    def attributes(self, sockets, job):
        size = SIZE()
        if self.init_attributes(None, 2, 0, c.byref(size)):
            raise RuntimeError(_FAILURE)
        if self.last_error() != 122 or not 0 < size.value <= 65_536:
            raise RuntimeError(_FAILURE)
        buffer = c.create_string_buffer(size.value)
        if not self.init_attributes(buffer, 2, 0, c.byref(size)):
            raise RuntimeError(_FAILURE)
        try:
            handles, jobs = (HANDLE * len(sockets))(*sockets), (HANDLE * 1)(job)
            for key, value in ((0x20002, handles), (0x2000D, jobs)):
                if not self.update_attributes(buffer, 0, key, value, c.sizeof(value), None, None):
                    raise RuntimeError(_FAILURE)
            yield buffer
        finally:
            self.delete_attributes(buffer)


class WindowsProcessReceipt:
    """One launch receipt retained monotonically, including interrupted launches."""

    def __init__(self, api):
        self.api = api
        self.info = ProcessInfo()
        self.job = None
        self.launch_succeeded = False

    @property
    def pid(self):
        return self.info.pid

    def close_field(self, name):
        owner = self if name == "job" else self.info
        handle = getattr(owner, name)
        if handle:
            if not self.api.close(handle):
                raise RuntimeError(_FAILURE)
            setattr(owner, name, None)

    def terminate(self):
        if self.job and not self.api.terminate_job(self.job, 72):
            raise RuntimeError(_FAILURE)

    def __repr__(self):
        return "<private Windows worker launch receipt>"


def duplicate_socket_handle(handle):
    # socket.dup uses Winsock's socket duplication, not CRT descriptor copying.
    borrowed = socket.socket(fileno=handle)
    try:
        duplicate = borrowed.dup()
    finally:
        borrowed.detach()
    try:
        duplicate.set_inheritable(False)
        return duplicate.detach()
    finally:
        duplicate.close()


def set_socket_inheritable(handle, value):
    borrowed = socket.socket(fileno=handle)
    try:
        borrowed.set_inheritable(value)
    finally:
        borrowed.detach()


def create_worker(arguments, *, inherited_sockets, before_create, environment=None):
    """Return custody even if Python interrupts after CreateProcessW returns."""
    api = WindowsProcessApi()
    receipt = WindowsProcessReceipt(api)
    try:
        receipt.job = api.create_job(None, None)
        if not receipt.job:
            raise RuntimeError(_FAILURE)
        limits = ExtendedJobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.set_job(receipt.job, 9, c.byref(limits), c.sizeof(limits)):
            raise RuntimeError(_FAILURE)
        command = subprocess.list2cmdline(arguments)
        if len(command.encode("utf-16-le")) // 2 + 1 > 32_767:
            raise RuntimeError(_FAILURE)
        command_buffer = c.create_unicode_buffer(command)
        startup = StartupInfoEx()
        startup.startup.size = c.sizeof(startup)
        for handle in inherited_sockets:
            set_socket_inheritable(handle, True)
        child_environment = {**(environment or {}), **api.environment()}
        with windows_application_child(child_environment) as (values, leases):
            environment_block = c.create_unicode_buffer(
                "\0".join(
                    f"{key}={value}"
                    for key, value in sorted(values.items(), key=lambda item: item[0].upper())
                )
                + "\0\0"
            )
            with api.attributes((*inherited_sockets, *leases), receipt.job) as attributes:
                startup.attributes = c.addressof(attributes)
                before_create()
                result = api.create_process(
                    arguments[0],
                    command_buffer,
                    None,
                    None,
                    True,
                    0x08080400,  # NO_WINDOW | EXTENDED_STARTUPINFO | UNICODE_ENVIRONMENT
                    environment_block,
                    None,
                    c.byref(startup),
                    c.byref(receipt.info),
                )
                receipt.launch_succeeded = bool(
                    result and receipt.info.process and receipt.info.thread and receipt.pid > 0
                )
        receipt.close_field("thread")
    except BaseException:
        receipt.launch_succeeded = False
    if receipt.info.process:
        # The caller must adopt this before rejecting an unsuccessful receipt.
        return receipt
    # No direct child handle was returned. Close the job even on an anomalous
    # native result, so a possibly attached worker cannot outlive this attempt.
    receipt.close_field("job")
    receipt.close_field("thread")
    raise RuntimeError(_FAILURE)
