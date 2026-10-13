"""Native handles for an attached, visible classic Windows console.

No AttachConsole, AllocConsole, standard-handle redirection or pseudoconsole
fallback is permitted at this trusted local approval boundary.
"""

from __future__ import annotations

import ctypes as c
import os


class KeyEvent(c.Structure):
    _fields_ = [
        ("down", c.c_int32),
        ("repeat", c.c_uint16),
        ("virtual_key", c.c_uint16),
        ("scan", c.c_uint16),
        ("character", c.c_uint16),
        ("control", c.c_uint32),
    ]


class EventData(c.Union):
    _fields_ = [("key", KeyEvent), ("padding", c.c_uint32 * 4)]


class InputRecord(c.Structure):
    _fields_ = [("kind", c.c_uint16), ("event", EventData)]


def _check(value):
    if not value:
        raise OSError("Windows approval console is unavailable.")
    return value


class WindowsConsoleApi:
    def __init__(self):
        if os.name != "nt":
            raise OSError("Windows approval console is unavailable.")
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.user = c.WinDLL("user32", use_last_error=True)
        H, D, P = c.c_void_p, c.c_uint32, c.c_void_p
        signatures = {
            "CreateFileW": (H, [c.c_wchar_p, D, D, P, D, D, H]),
            "CloseHandle": (c.c_int32, [H]),
            "GetStdHandle": (H, [D]),
            "GetFileType": (D, [H]),
            "GetHandleInformation": (c.c_int32, [H, P]),
            "GetConsoleMode": (c.c_int32, [H, P]),
            "SetConsoleMode": (c.c_int32, [H, D]),
            "GetConsoleWindow": (H, []),
            "GetConsoleProcessList": (D, [P, D]),
            "GetConsoleScreenBufferInfo": (c.c_int32, [H, P]),
            "GetNumberOfConsoleInputEvents": (c.c_int32, [H, P]),
            "ReadConsoleInputW": (c.c_int32, [H, P, D, P]),
            "PeekConsoleInputW": (c.c_int32, [H, P, D, P]),
            "FlushConsoleInputBuffer": (c.c_int32, [H]),
            "WriteConsoleW": (c.c_int32, [H, c.c_wchar_p, D, P, P]),
            "WaitForSingleObject": (D, [H, D]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.kernel, name)
            function.restype, function.argtypes = result, args
        self.user.GetForegroundWindow.restype = H
        self.user.GetForegroundWindow.argtypes = []

    def mode(self, handle):
        mode = c.c_uint32()
        _check(self.kernel.GetConsoleMode(handle, c.byref(mode)))
        return mode.value

    def set_mode(self, handle, mode):
        _check(self.kernel.SetConsoleMode(handle, mode))
        if self.mode(handle) != mode:
            raise OSError("Windows approval console mode is uncertain.")

    def identity(self):
        import msvcrt

        window = _check(self.kernel.GetConsoleWindow())
        if window != self.user.GetForegroundWindow():
            raise OSError("Windows approval console must be in the foreground.")
        processes = (c.c_uint32 * 1024)()
        count = self.kernel.GetConsoleProcessList(processes, len(processes))
        if not 0 < count <= len(processes) or os.getpid() not in processes[:count]:
            raise OSError("Windows approval console ownership is unavailable.")
        standard = tuple(self.kernel.GetStdHandle(value) for value in (-10, -11, -12))
        for index, handle in enumerate(standard):
            if handle != msvcrt.get_osfhandle(index) or self.kernel.GetFileType(handle) != 2:
                raise OSError("Redirected approval streams are unavailable.")
            self.mode(handle)
            if index == 0:
                self.queued_count(handle)
            else:
                info = c.create_string_buffer(22)  # CONSOLE_SCREEN_BUFFER_INFO
                _check(self.kernel.GetConsoleScreenBufferInfo(handle, info))
        return window, standard

    def open(self, name):
        handle = self.kernel.CreateFileW(name, 0xC0000000, 3, None, 3, 0, None)
        if handle in (None, c.c_void_p(-1).value):
            raise OSError("Windows approval console could not be opened.")
        try:
            flags = c.c_uint32()
            _check(self.kernel.GetHandleInformation(handle, c.byref(flags)))
            if flags.value & 1 or self.kernel.GetFileType(handle) != 2:
                raise OSError("Windows approval console handle is invalid.")
            self.mode(handle)
            return handle
        except BaseException:
            self.close(handle)
            raise

    def close(self, handle):
        _check(self.kernel.CloseHandle(handle))

    def queued_count(self, handle):
        count = c.c_uint32()
        _check(self.kernel.GetNumberOfConsoleInputEvents(handle, c.byref(count)))
        return count.value

    def records(self, handle, count, *, peek=False):
        if not 1 <= count <= 4096:
            raise OSError("Windows approval console queue is unavailable.")
        records = (InputRecord * count)()
        received = c.c_uint32()
        call = self.kernel.PeekConsoleInputW if peek else self.kernel.ReadConsoleInputW
        _check(call(handle, records, count, c.byref(received)))
        if received.value > count:
            raise OSError("Windows approval console input is unavailable.")
        return tuple(records[: received.value])

    def flush(self, handle):
        _check(self.kernel.FlushConsoleInputBuffer(handle))

    def wait(self, handle):
        result = self.kernel.WaitForSingleObject(handle, 50)
        if result not in (0, 258):
            raise OSError("Windows approval console wait failed.")
        return result == 0

    def write(self, handle, value: str):
        # The trusted renderer permits only ASCII and newline, independent of
        # the process code page. Console mode is never changed for output.
        remaining = value.replace("\n", "\r\n")
        while remaining:
            part = remaining[:4096]
            written = c.c_uint32()
            _check(self.kernel.WriteConsoleW(handle, part, len(part), c.byref(written), None))
            if not 0 < written.value <= len(part):
                raise OSError("Windows approval console output is uncertain.")
            remaining = remaining[written.value :]
