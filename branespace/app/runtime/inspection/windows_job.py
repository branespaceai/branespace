"""Read-only process membership of the current native desktop launcher's job."""

import ctypes
import os
from ctypes import wintypes

_JOB_PROCESS_IDS = 3
_SYNCHRONIZE = 0x00100000
_WAIT_TIMEOUT = 258
_ERROR_MORE_DATA = 234
_ERROR_INVALID_PARAMETER = 87
_ERROR_NOT_SAME_OBJECT = 1656


def _process_ids(kernel):
    query = kernel.QueryInformationJobObject
    query.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    query.restype = wintypes.BOOL
    for capacity in (16, 128, 1024, 8192):

        class ProcessList(ctypes.Structure):
            _fields_ = [
                ("assigned", wintypes.DWORD),
                ("listed", wintypes.DWORD),
                ("ids", ctypes.c_size_t * capacity),
            ]

        members = ProcessList()
        # A null job identifies the caller's immediate job, including its children.
        if not query(None, _JOB_PROCESS_IDS, ctypes.byref(members), ctypes.sizeof(members), None):
            if ctypes.get_last_error() == _ERROR_MORE_DATA:
                continue
            break
        if members.listed == members.assigned and 0 < members.listed <= capacity:
            ids = members.ids[: members.listed]
            if os.getpid() in ids:
                return ids
            break
    raise OSError("Desktop process membership could not be verified")


def updater_is_independent(process: int | None) -> bool | None:
    """Return whether a live broker handle refers to a process outside our launcher's job.

    The broker may return only synchronization rights across UAC. Compare kernel
    objects against our own members when the handle doesn't disclose a PID.
    None means unknown. A known member or a terminated process returns False.
    """
    if not process:
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    wait = kernel.WaitForSingleObject(process, 0)
    if wait != _WAIT_TIMEOUT:
        return False if wait == 0 else None
    members = _process_ids(kernel)
    kernel.GetProcessId.argtypes = [wintypes.HANDLE]
    kernel.GetProcessId.restype = wintypes.DWORD
    pid = kernel.GetProcessId(process)
    if pid:
        return pid not in members

    compare = ctypes.WinDLL("kernelbase", use_last_error=True).CompareObjectHandles
    compare.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    compare.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    for pid in members:
        member = kernel.OpenProcess(_SYNCHRONIZE, False, pid)
        if not member:
            if ctypes.get_last_error() == _ERROR_INVALID_PARAMETER:
                continue  # This member exited. The retained target handle pins its identity.
            return None
        try:
            ctypes.set_last_error(0)
            if compare(process, member):
                return False
            if ctypes.get_last_error() != _ERROR_NOT_SAME_OBJECT:
                return None
        finally:
            kernel.CloseHandle(member)
    return True
