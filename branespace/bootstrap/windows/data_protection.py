"""Current-user Windows DPAPI for bounded vault values. Importing loads no DLLs."""

from __future__ import annotations

import ctypes as c
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from uuid import UUID

_PLAINTEXT_LIMIT = 1024 * 1024
_CIPHERTEXT_LIMIT = 2 * _PLAINTEXT_LIMIT
_UI_FORBIDDEN = 0x01
_SEARCH_SYSTEM32 = 0x0800
_LOCAL_APP_DATA = UUID("f1b32785-6fba-4fcf-9d55-7b8e7f157091")
_UNAVAILABLE = "Windows current-user data protection is unavailable."


class _Blob(c.Structure):
    _fields_ = [("size", c.c_uint32), ("data", c.c_void_p)]


def _system_dll(name: str):
    return c.WinDLL(name, winmode=_SEARCH_SYSTEM32)


@contextmanager
def _input_blob(value: bytes):
    buffer = (c.c_ubyte * max(1, len(value)))()
    try:
        c.memmove(buffer, value, len(value))
        yield _Blob(len(value), c.addressof(buffer))
    finally:
        c.memset(buffer, 0, c.sizeof(buffer))


class WindowsDataProtection:
    """Protect bytes for this Windows user. The caller owns its immutable bytes."""

    def __init__(self) -> None:
        try:
            crypt = _system_dll("crypt32.dll")
            kernel = _system_dll("kernel32.dll")
            blob = c.POINTER(_Blob)
            self._protect = crypt.CryptProtectData
            self._unprotect = crypt.CryptUnprotectData
            # The optional input description or output description pointer is always NULL.
            for operation, description in (
                (self._protect, c.c_wchar_p),
                (self._unprotect, c.POINTER(c.c_wchar_p)),
            ):
                operation.argtypes = [
                    blob,
                    description,
                    blob,
                    c.c_void_p,
                    c.c_void_p,
                    c.c_uint32,
                    blob,
                ]
                operation.restype = c.c_int32
            self._size = kernel.LocalSize
            self._size.argtypes = [c.c_void_p]
            self._size.restype = c.c_size_t
            self._free = kernel.LocalFree
            self._free.argtypes = [c.c_void_p]
            self._free.restype = c.c_void_p
            return
        except AttributeError, OSError:
            pass
        raise OSError(_UNAVAILABLE)

    def protect(self, plaintext: bytes, purpose: bytes) -> bytes:
        result = self._convert(plaintext, purpose, decrypt=False)
        del plaintext, purpose
        if result is None:
            raise OSError(_UNAVAILABLE)
        return result

    def unprotect(self, ciphertext: bytes, purpose: bytes) -> bytes:
        result = self._convert(ciphertext, purpose, decrypt=True)
        del ciphertext, purpose
        if result is None:
            raise OSError(_UNAVAILABLE)
        return result

    def _convert(self, value: bytes, purpose: bytes, *, decrypt: bool) -> bytes | None:
        input_limit = _CIPHERTEXT_LIMIT if decrypt else _PLAINTEXT_LIMIT
        output_limit = _PLAINTEXT_LIMIT if decrypt else _CIPHERTEXT_LIMIT
        if (
            type(value) is not bytes
            or len(value) > input_limit
            or (decrypt and not value)
            or type(purpose) is not bytes
            or not 0 < len(purpose) <= _PLAINTEXT_LIMIT
        ):
            return None
        operation = self._unprotect if decrypt else self._protect
        try:
            with _input_blob(value) as source, _input_blob(purpose) as entropy:
                return self._call(operation, source, entropy, output_limit, allow_empty=decrypt)
        except Exception:
            # Native exceptions and their frames can hold the input or decrypted bytes.
            return None

    def _call(self, operation, source, entropy, limit: int, *, allow_empty: bool) -> bytes | None:
        output = _Blob()
        allocated = 0
        try:
            try:
                ok = operation(
                    c.byref(source),
                    None,
                    c.byref(entropy),
                    None,
                    None,
                    _UI_FORBIDDEN,
                    c.byref(output),
                )
            finally:
                if output.data:
                    allocated = self._size(output.data)
            if not ok or output.size > min(allocated, limit):
                return None
            if output.size == 0:
                return b"" if allow_empty else None
            return c.string_at(output.data, output.size)
        finally:
            if output.data:
                try:
                    # LocalSize is the allocator's size, including a rejected oversized plaintext.
                    c.memset(output.data, 0, allocated)
                finally:
                    if self._free(output.data):
                        raise OSError(_UNAVAILABLE)


def local_app_data() -> Path:
    """Resolve the current user's local known folder without creating it."""
    try:
        shell = _system_dll("shell32.dll")
        ole = _system_dll("ole32.dll")
        folder = shell.SHGetKnownFolderPath
        folder.argtypes = [c.c_void_p, c.c_uint32, c.c_void_p, c.POINTER(c.c_void_p)]
        folder.restype = c.c_int32
        free = ole.CoTaskMemFree
        free.argtypes = [c.c_void_p]
        free.restype = None
        guid = (c.c_ubyte * 16).from_buffer_copy(_LOCAL_APP_DATA.bytes_le)
        value = c.c_void_p()
        try:
            if folder(c.byref(guid), 0, None, c.byref(value)) == 0 and value:
                wide = c.cast(value, c.POINTER(c.c_wchar))
                for length in range(32768):
                    if wide[length] == "\0":
                        text = c.wstring_at(value, length)
                        path = PureWindowsPath(text)
                        if path.is_absolute() and len(path.drive) == 2:
                            return Path(text)
                        break
        finally:
            if value:
                free(value)
    except AttributeError, OSError, ValueError:
        pass
    raise OSError("Windows local application data is unavailable.")
