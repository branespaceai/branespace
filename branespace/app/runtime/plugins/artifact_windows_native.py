"""Windows-only handle operations for ADR-118 artifact custody.

Importing this module performs no native call. Fixed-width layouts also permit
portable parser/ABI tests; those tests do not establish Windows conformance.
"""

from __future__ import annotations

import ctypes as c
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PureWindowsPath

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactIntegrityError
from branespace.kernel.domain.extensions.runtime_artifacts import MAX_RUNTIME_ARTIFACT_PATHS

_U32 = c.c_uint32
_I32 = c.c_int32
_U64 = c.c_uint64
_PTR = c.c_void_p
_ALL = 0x1F01FF
_READ = 0x120089
_DIRECTORY_READ = 0x1200A9
_READ_ATTRIBUTES = 0x100080
_REPARSE = 0x400
_DIRECTORY = 0x10
_ERROR = "Windows runtime artifact filesystem operation failed closed."
_MAX_ENTRIES = MAX_RUNTIME_ARTIFACT_PATHS * 16
_GUID_ROOT = re.compile(
    r"\\\\\?\\Volume\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
    r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}\\"
)


class _UnicodeString(c.Structure):
    _fields_ = [("length", c.c_uint16), ("maximum_length", c.c_uint16), ("buffer", _PTR)]


class _ObjectAttributes(c.Structure):
    _fields_ = [
        ("length", _U32),
        ("root", _PTR),
        ("name", c.POINTER(_UnicodeString)),
        ("attributes", _U32),
        ("security", _PTR),
        ("quality", _PTR),
    ]


class _IoStatus(c.Structure):
    _fields_ = [("status", _PTR), ("information", c.c_size_t)]


class _BasicInfo(c.Structure):
    _fields_ = [
        ("creation", c.c_int64),
        ("access", c.c_int64),
        ("write", c.c_int64),
        ("change", c.c_int64),
        ("attributes", _U32),
    ]


class _StandardInfo(c.Structure):
    _fields_ = [
        ("allocation", c.c_int64),
        ("size", c.c_int64),
        ("links", _U32),
        ("delete_pending", c.c_uint8),
        ("directory", c.c_uint8),
    ]


class _IdInfo(c.Structure):
    _fields_ = [("volume", _U64), ("identifier", c.c_ubyte * 16)]


class _RenameInfo(c.Structure):
    _fields_ = [
        ("replace", c.c_uint8),
        ("root", _PTR),
        ("name_length", _U32),
        ("name", c.c_uint16 * 1),
    ]


@dataclass(frozen=True, slots=True)
class FileFacts:
    volume: int
    identifier: bytes
    attributes: int
    links: int
    size: int
    write_time: int
    change_time: int
    directory: bool

    @property
    def identity(self) -> tuple[int, bytes]:
        return self.volume, self.identifier


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    name: str
    identifier: bytes
    attributes: int

    @property
    def directory(self) -> bool:
        return bool(self.attributes & _DIRECTORY)


def _wide(value: str):
    return c.create_string_buffer(value.encode("utf-16-le") + b"\x00\x00")


def _decode_name(data: bytes) -> str:
    try:
        return data.decode("utf-16-le", errors="strict")
    except UnicodeError as exc:
        raise OSError(_ERROR) from exc


def parse_directory_page(data: bytes) -> tuple[DirectoryEntry, ...]:
    """Parse bounded FILE_ID_EXTD_DIR_INFO records, rejecting malformed offsets."""
    entries: list[DirectoryEntry] = []
    offset = 0
    while True:
        if offset + 88 > len(data):
            raise OSError(_ERROR)
        next_offset = int.from_bytes(data[offset : offset + 4], "little")
        name_length = int.from_bytes(data[offset + 60 : offset + 64], "little")
        record_end = offset + next_offset if next_offset else len(data)
        if (
            name_length == 0
            or name_length % 2
            or name_length > 510
            or record_end > len(data)
            or offset + 88 + name_length > record_end
            or (next_offset and (next_offset % 8 or next_offset < 88))
        ):
            raise OSError(_ERROR)
        name = _decode_name(data[offset + 88 : offset + 88 + name_length])
        attributes = int.from_bytes(data[offset + 56 : offset + 60], "little")
        entries.append(DirectoryEntry(name, data[offset + 72 : offset + 88], attributes))
        if not next_offset:
            return tuple(entries)
        offset += next_offset


def require_unnamed_stream_page(data: bytes, *, directory: bool, size: int) -> None:
    """A regular artifact has exactly its unnamed data stream, never an ADS."""
    if len(data) < 24:
        raise OSError(_ERROR)
    next_offset = int.from_bytes(data[:4], "little")
    name_length = int.from_bytes(data[4:8], "little")
    stream_size = int.from_bytes(data[8:16], "little", signed=True)
    if (
        directory
        or next_offset
        or name_length != 14
        or len(data) < 38
        or _decode_name(data[24:38]) != "::$DATA"
        or stream_size != size
    ):
        raise OSError(_ERROR)


class WindowsArtifactApi:
    def __init__(self) -> None:
        if os.name != "nt" or c.sizeof(_PTR) != 8:
            raise OSError("Windows artifact custody requires native 64-bit Windows.")
        from branespace.app.runtime.plugins.artifact_windows_security import WindowsArtifactSecurity

        kernel = c.WinDLL("kernel32", use_last_error=True)
        native = c.WinDLL("ntdll", use_last_error=True)
        security = c.WinDLL("advapi32", use_last_error=True)
        self.security = WindowsArtifactSecurity(kernel, security)
        self._last_error = c.get_last_error
        self._close = self._bind(kernel, "CloseHandle", [_PTR], _I32)
        self._file_type = self._bind(kernel, "GetFileType", [_PTR], _U32)
        self._create = self._bind(
            native,
            "NtCreateFile",
            [
                c.POINTER(_PTR),
                _U32,
                c.POINTER(_ObjectAttributes),
                c.POINTER(_IoStatus),
                _PTR,
                _U32,
                _U32,
                _U32,
                _U32,
                _PTR,
                _U32,
            ],
            _I32,
        )
        self._dos_error = self._bind(native, "RtlNtStatusToDosError", [_I32], _U32)
        self._info = self._bind(
            kernel, "GetFileInformationByHandleEx", [_PTR, _I32, _PTR, _U32], _I32
        )
        self._set_info = self._bind(
            kernel, "SetFileInformationByHandle", [_PTR, _I32, _PTR, _U32], _I32
        )
        self._rename = self._bind(
            native, "NtSetInformationFile", [_PTR, c.POINTER(_IoStatus), _PTR, _U32, _I32], _I32
        )
        self._read = self._bind(kernel, "ReadFile", [_PTR, _PTR, _U32, c.POINTER(_U32), _PTR], _I32)
        self._write = self._bind(
            kernel, "WriteFile", [_PTR, _PTR, _U32, c.POINTER(_U32), _PTR], _I32
        )
        self._seek = self._bind(kernel, "SetFilePointerEx", [_PTR, c.c_int64, _PTR, _U32], _I32)
        self._flush = self._bind(kernel, "FlushFileBuffers", [_PTR], _I32)
        self._final_path = self._bind(
            kernel, "GetFinalPathNameByHandleW", [_PTR, _PTR, _U32, _U32], _U32
        )
        self._drive_type = self._bind(kernel, "GetDriveTypeW", [_PTR], _U32)
        self._volume = self._bind(
            kernel,
            "GetVolumeInformationByHandleW",
            [_PTR, _PTR, _U32, _PTR, _PTR, c.POINTER(_U32), _PTR, _U32],
            _I32,
        )

    @staticmethod
    def _bind(library, name: str, arguments, result):
        try:
            function = getattr(library, name)
        except AttributeError as exc:
            raise OSError(_ERROR) from exc
        function.argtypes = arguments
        function.restype = result
        return function

    @staticmethod
    def _raise(error: int) -> None:
        if error in {2, 3}:
            raise FileNotFoundError(error, _ERROR)
        if error in {80, 183}:
            raise FileExistsError(error, _ERROR)
        raise OSError(error, _ERROR)

    def close(self, handle: int) -> None:
        if not self._close(handle):
            self._raise(self._last_error())

    def open(
        self,
        parent: int | None,
        name: str,
        *,
        directory: bool,
        create: bool = False,
        metadata_only: bool = False,
        descriptor=None,
    ) -> int:
        raw_name = name.encode("utf-16-le")
        if not raw_name or len(raw_name) > 65532:
            raise OSError(_ERROR)
        name_buffer = _wide(name)
        unicode_name = _UnicodeString(len(raw_name), len(raw_name) + 2, c.addressof(name_buffer))
        attributes = _ObjectAttributes(
            c.sizeof(_ObjectAttributes),
            parent,
            c.pointer(unicode_name),
            0,
            descriptor.pointer if descriptor else None,
            None,
        )
        result = _PTR()
        status = _IoStatus()
        access = _ALL if create else (_DIRECTORY_READ if directory else _READ)
        if metadata_only:
            access = _READ_ATTRIBUTES
        sharing = 7 if directory or create or metadata_only else 1
        code = self._create(
            c.byref(result),
            access,
            c.byref(attributes),
            c.byref(status),
            None,
            0,
            sharing,
            2 if create else 1,
            0x200000 | 0x20 | (1 if directory else 0x40),
            None,
            0,
        )
        if code != 0 or not result.value:
            if result.value:
                self.close(result.value)
            self._raise(self._dos_error(code))
        try:
            facts = self.facts(result.value)
            if facts.directory != directory:
                raise OSError(_ERROR)
        except BaseException:
            self.close(result.value)
            raise
        return result.value

    def facts(self, handle: int) -> FileFacts:
        if self._file_type(handle) != 1:
            raise OSError(_ERROR)
        basic, standard, identity = _BasicInfo(), _StandardInfo(), _IdInfo()
        for info_class, value in ((0, basic), (1, standard), (18, identity)):
            if not self._info(handle, info_class, c.byref(value), c.sizeof(value)):
                self._raise(self._last_error())
        if (
            basic.attributes & _REPARSE
            or basic.attributes & 0x40
            or standard.delete_pending
            or standard.size < 0
            or bool(basic.attributes & _DIRECTORY) != bool(standard.directory)
            or (not standard.directory and standard.links != 1)
        ):
            raise OSError(_ERROR)
        return FileFacts(
            identity.volume,
            bytes(identity.identifier),
            basic.attributes,
            standard.links,
            standard.size,
            basic.write,
            basic.change,
            bool(standard.directory),
        )

    def local_volume(self, handle: int) -> int:
        """Check the local NTFS volume and return its UTF-16 component limit."""
        buffer = c.create_string_buffer(65536)
        length = self._final_path(handle, buffer, 32768, 1)
        if not 0 < length < 32768:
            raise OSError(_ERROR)
        resolved = _decode_name(buffer.raw[: length * 2])
        match = _GUID_ROOT.match(resolved)
        if match is None or self._drive_type(_wide(match.group())) != 3:
            raise OSError("Windows artifact custody requires a fixed local volume.")
        name, flags, maximum = c.create_string_buffer(512), _U32(), _U32()
        if not self._volume(handle, None, 0, None, c.byref(maximum), c.byref(flags), name, 256):
            self._raise(self._last_error())
        filesystem = _decode_name(name.raw).split("\x00", 1)[0]
        if filesystem != "NTFS" or not flags.value & 8 or not maximum.value:
            raise OSError("Windows artifact custody requires NTFS with persistent ACLs.")
        return maximum.value

    def entries(self, handle: int) -> tuple[DirectoryEntry, ...]:
        collected: list[DirectoryEntry] = []
        restart = True
        while True:
            buffer = c.create_string_buffer(65536)
            if not self._info(handle, 20 if restart else 19, buffer, len(buffer)):
                error = self._last_error()
                if error == 18:
                    return tuple(collected)
                self._raise(error)
            restart = False
            for entry in parse_directory_page(buffer.raw):
                if entry.name not in {".", ".."}:
                    collected.append(entry)
                    if len(collected) > _MAX_ENTRIES:
                        raise OSError(_ERROR)

    def no_named_streams(self, handle: int, facts: FileFacts) -> None:
        buffer = c.create_string_buffer(65536)
        if not self._info(handle, 7, buffer, len(buffer)):
            error = self._last_error()
            if facts.directory and error == 38:
                return
            self._raise(error)
        # Empty directories may report no stream records at all.
        if facts.directory and buffer.raw == bytes(len(buffer)):
            return
        require_unnamed_stream_page(buffer.raw, directory=facts.directory, size=facts.size)

    def read(self, handle: int, maximum: int) -> bytes:
        if not self._seek(handle, 0, None, 0):
            self._raise(self._last_error())
        result = bytearray()
        while len(result) <= maximum:
            amount = min(65536, maximum + 1 - len(result))
            buffer, consumed = c.create_string_buffer(amount), _U32()
            if not self._read(handle, buffer, amount, c.byref(consumed), None):
                self._raise(self._last_error())
            if consumed.value > amount:
                raise OSError(_ERROR)
            result.extend(buffer.raw[: consumed.value])
            if not consumed.value:
                return bytes(result)
        raise OSError("Windows artifact read exceeds its byte limit.")

    def write(self, handle: int, content: bytes) -> None:
        offset = 0
        while offset < len(content):
            piece = content[offset : offset + 65536]
            buffer, consumed = c.create_string_buffer(piece), _U32()
            if not self._write(handle, buffer, len(piece), c.byref(consumed), None):
                self._raise(self._last_error())
            if not 0 < consumed.value <= len(piece):
                raise OSError(_ERROR)
            offset += consumed.value

    def flush(self, handle: int) -> None:
        if not self._flush(handle):
            self._raise(self._last_error())

    def publish(self, handle: int, parent: int, name: str) -> bool:
        encoded = name.encode("utf-16-le")
        buffer = c.create_string_buffer(
            max(c.sizeof(_RenameInfo), _RenameInfo.name.offset + len(encoded))
        )
        info = _RenameInfo.from_buffer(buffer)
        info.replace, info.root, info.name_length = 0, parent, len(encoded)
        c.memmove(c.addressof(buffer) + _RenameInfo.name.offset, encoded, len(encoded))
        # The Win32 wrapper expands relative names before passing RootDirectory
        # through, producing ERROR_INVALID_PARAMETER. Keep the admitted parent
        # handle and relative name together at the native boundary instead.
        status = _IoStatus()
        code = self._rename(handle, c.byref(status), buffer, len(buffer), 10)
        if code != 0:
            error = self._dos_error(code)
            if error in {80, 183}:
                return False
            self._raise(error)
        return True

    def delete(self, handle: int) -> None:
        delete = c.c_uint8(1)  # FILE_DISPOSITION_INFO contains BOOLEAN, not BOOL.
        if not self._set_info(handle, 4, c.byref(delete), c.sizeof(delete)):
            self._raise(self._last_error())

    @contextmanager
    def opened(self, *args, **kwargs):
        handle = self.open(*args, **kwargs)
        try:
            yield handle
        finally:
            self.close(handle)

    @contextmanager
    def root(self, path):
        with self.root_chain(path) as handles:
            yield handles[-1]

    @contextmanager
    def root_chain(self, path):
        """Reject root-path reparses too; keep every ancestor handle alive."""
        parsed = PureWindowsPath(str(path))
        if (
            not parsed.is_absolute()
            or not re.fullmatch(r"[A-Za-z]:", parsed.drive)
            or len(parsed.parts) > 256
        ):
            raise PluginRuntimeArtifactIntegrityError("Windows artifact root is not a local path.")
        from branespace.app.runtime.plugins.artifact_windows import validate_windows_component

        for component in parsed.parts[1:]:
            validate_windows_component(component)
        handles: list[int] = []
        try:
            current = self.open(None, "\\??\\" + parsed.anchor, directory=True)
            handles.append(current)
            self.local_volume(current)
            for component in parsed.parts[1:]:
                current = self.open(current, component, directory=True)
                handles.append(current)
            self.local_volume(current)
            yield tuple(handles)
        finally:
            for handle in reversed(handles):
                self.close(handle)
