"""Native read-only custody for standalone Shell assets on local NTFS.

Directory handles deny delete sharing and pin every ancestor until close. File
handles also deny write sharing while reading. No Core imports or credentials.
"""

from __future__ import annotations

import ctypes as c
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

_U32, _I32, _PTR = c.c_uint32, c.c_int32, c.c_void_p
_ERROR = "Windows Web Shell asset custody failed closed"
_GUID_ROOT = re.compile(r"\\\\\?\\Volume\{[0-9a-fA-F-]{36}\}\\")
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


class _Basic(c.Structure):
    _fields_ = [
        ("creation", c.c_int64),
        ("access", c.c_int64),
        ("write", c.c_int64),
        ("change", c.c_int64),
        ("attributes", _U32),
    ]


class _Standard(c.Structure):
    _fields_ = [
        ("allocation", c.c_int64),
        ("size", c.c_int64),
        ("links", _U32),
        ("delete_pending", c.c_uint8),
        ("directory", c.c_uint8),
    ]


class _Identity(c.Structure):
    _fields_ = [("volume", c.c_uint64), ("identifier", c.c_ubyte * 16)]


@dataclass(frozen=True)
class Facts:
    identity: tuple[int, bytes]
    size: int
    write: int
    change: int
    attributes: int
    links: int
    directory: bool


def _component(name: str) -> None:
    if (
        not name
        or name in {".", ".."}
        or name[-1] in {".", " "}
        or any(ord(char) < 32 or char in '\\/:*?"<>|' for char in name)
        or name.split(".", 1)[0].upper() in _RESERVED
    ):
        raise OSError(_ERROR)


class _Api:
    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError(_ERROR)
        library = c.WinDLL("kernel32", use_last_error=True)

        def bind(name, args, result):
            fn = getattr(library, name)
            fn.argtypes, fn.restype = args, result
            return fn

        self.create = bind("CreateFileW", [c.c_wchar_p, _U32, _U32, _PTR, _U32, _U32, _PTR], _PTR)
        self.close = bind("CloseHandle", [_PTR], _I32)
        self.file_type = bind("GetFileType", [_PTR], _U32)
        self.info = bind("GetFileInformationByHandleEx", [_PTR, _I32, _PTR, _U32], _I32)
        self.final_path = bind("GetFinalPathNameByHandleW", [_PTR, c.c_wchar_p, _U32, _U32], _U32)
        self.drive_type = bind("GetDriveTypeW", [c.c_wchar_p], _U32)
        self.volume = bind(
            "GetVolumeInformationByHandleW",
            [_PTR, _PTR, _U32, _PTR, _PTR, _PTR, c.c_wchar_p, _U32],
            _I32,
        )
        self.read = bind("ReadFile", [_PTR, _PTR, _U32, c.POINTER(_U32), _PTR], _I32)

    def facts(self, handle: int) -> Facts:
        if self.file_type(handle) != 1:
            raise OSError(_ERROR)
        basic, standard, identity = _Basic(), _Standard(), _Identity()
        for kind, data in ((0, basic), (1, standard), (18, identity)):
            if not self.info(handle, kind, c.byref(data), c.sizeof(data)):
                raise OSError(_ERROR)
        if (
            basic.attributes & (0x400 | 0x40)
            or standard.delete_pending
            or standard.size < 0
            or bool(basic.attributes & 0x10) != bool(standard.directory)
            or (not standard.directory and standard.links != 1)
        ):
            raise OSError(_ERROR)
        return Facts(
            (identity.volume, bytes(identity.identifier)),
            standard.size,
            basic.write,
            basic.change,
            basic.attributes,
            standard.links,
            bool(standard.directory),
        )

    def path(self, handle: int) -> str:
        buffer = c.create_unicode_buffer(32768)
        length = self.final_path(handle, buffer, len(buffer), 1)  # normalized volume GUID
        if not 0 < length < len(buffer):
            raise OSError(_ERROR)
        return buffer.value

    def open(self, path: str, *, directory: bool) -> int:
        # Attribute-only opens do not participate in Windows sharing checks.
        # FILE_LIST_DIRECTORY is required to pin a directory against rename.
        handle = self.create(
            path,
            0x81 if directory else 0x80000000,
            3 if directory else 1,
            None,
            3,
            0x02200000,
            None,  # OPEN_EXISTING, BACKUP_SEMANTICS | OPEN_REPARSE_POINT
        )
        if handle in (None, c.c_void_p(-1).value):
            raise OSError(_ERROR)
        try:
            if self.facts(handle).directory != directory:
                raise OSError(_ERROR)
            # Only the initial drive root may differ from its volume-GUID form.
            if path.startswith("\\\\?\\") and self.path(handle).casefold() != path.casefold():
                raise OSError(_ERROR)
            return handle
        except BaseException:
            self.close(handle)
            raise

    def require_local_ntfs(self, handle: int) -> None:
        match = _GUID_ROOT.match(self.path(handle))
        name = c.create_unicode_buffer(256)
        flags = _U32()
        if (
            match is None
            or self.drive_type(match.group()) != 3
            or not self.volume(handle, None, 0, None, None, c.byref(flags), name, len(name))
            or name.value != "NTFS"
            or not flags.value & 8
        ):
            raise OSError("Windows Web Shell assets require local NTFS")

    def require_unnamed_stream(self, handle: int, facts: Facts) -> None:
        buffer = c.create_string_buffer(65536)
        if not self.info(handle, 7, buffer, len(buffer)):
            if facts.directory and c.get_last_error() == 38:
                return
            raise OSError(_ERROR)
        data = buffer.raw
        if facts.directory and data == bytes(len(data)):
            return
        if (
            facts.directory
            or int.from_bytes(data[:4], "little") != 0
            or int.from_bytes(data[4:8], "little") != 14
            or data[24:38] != "::$DATA".encode("utf-16-le")
            or int.from_bytes(data[8:16], "little", signed=True) != facts.size
        ):
            raise OSError(_ERROR)

    def read_exact(self, handle: int, *, maximum: int) -> bytes:
        before = self.facts(handle)
        if before.directory or before.size > maximum:
            raise OSError(_ERROR)
        self.require_unnamed_stream(handle, before)
        content = bytearray()
        while len(content) <= before.size:
            amount = min(65536, before.size + 1 - len(content))
            buffer, count = c.create_string_buffer(amount), _U32()
            if not self.read(handle, buffer, amount, c.byref(count), None) or count.value > amount:
                raise OSError(_ERROR)
            content.extend(buffer.raw[: count.value])
            if not count.value:
                break
        self.require_unnamed_stream(handle, before)
        if len(content) != before.size or self.facts(handle) != before:
            raise OSError(_ERROR)
        return bytes(content)


class Directory:
    """One pinned directory; child contexts must settle before their parent closes."""

    def __init__(self, api: _Api, handles: list[int], path: str) -> None:
        self._api, self._handles, self.path = api, handles, path

    @classmethod
    def open(cls, root: Path) -> Directory:
        path = PureWindowsPath(root)
        if (
            not path.is_absolute()
            or len(path.drive) != 2
            or path.drive[1] != ":"
            or not path.drive[0].isascii()
            or not path.drive[0].isalpha()
            or len(path.parts) > 256
        ):
            raise OSError(_ERROR)
        for name in path.parts[1:]:
            _component(name)
        api, handles = _Api(), []
        try:
            handle = api.open(path.anchor, directory=True)
            handles.append(handle)
            api.require_local_ntfs(handle)
            canonical = api.path(handle)
            for name in path.parts[1:]:
                canonical = canonical.rstrip("\\") + "\\" + name
                handles.append(api.open(canonical, directory=True))
            return cls(api, handles, canonical)
        except BaseException:
            for handle in reversed(handles):
                api.close(handle)
            raise

    def close(self) -> None:
        handles, self._handles = self._handles, []
        for handle in reversed(handles):
            self._api.close(handle)

    def facts(self) -> Facts:
        if not self._handles:
            raise OSError(_ERROR)
        return self._api.facts(self._handles[-1])

    @contextmanager
    def child(self, name: str):
        _component(name)
        self.facts()
        path = self.path.rstrip("\\") + "\\" + name
        child = Directory(self._api, [self._api.open(path, directory=True)], path)
        try:
            self._api.require_unnamed_stream(child._handles[-1], child.facts())
            yield child
        finally:
            child.close()

    def entries(self, maximum: int) -> tuple[tuple[str, bool], ...]:
        self.facts()
        self._api.require_unnamed_stream(self._handles[-1], self.facts())
        entries: list[tuple[str, bool]] = []
        with os.scandir(self.path) as listing:
            for entry in listing:
                _component(entry.name)
                entries.append((entry.name, entry.is_dir(follow_symlinks=False)))
                if len(entries) > maximum:
                    raise OSError(_ERROR)
        return tuple(sorted(entries))

    def read(self, name: str, *, maximum: int) -> tuple[bytes, Facts]:
        _component(name)
        self.facts()
        handle = self._api.open(self.path.rstrip("\\") + "\\" + name, directory=False)
        try:
            before = self._api.facts(handle)
            content = self._api.read_exact(handle, maximum=maximum)
            if self._api.facts(handle) != before:
                raise OSError(_ERROR)
            return content, before
        finally:
            self._api.close(handle)
