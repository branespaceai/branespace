"""Inspect the pinned official Windows CPython ZIP without executing its contents."""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError

PYTHON_VERSION = "3.14.8"
SOURCE_URL = "https://www.python.org/ftp/python/3.14.8/python-3.14.8-amd64.zip"
# Python.org's index-windows.json, PythonCore / pythoncore-3.14-64 / 3.14.8.
# This is the full runtime ZIP, not the embeddable package (which omits Tcl/Tk).
SOURCE_SHA256 = "4873947a8afc037846b180312b83c744a4146a851cfd316a75c3125a4d8299da"
ARM64_SOURCE_URL = "https://www.python.org/ftp/python/3.14.8/python-3.14.8-arm64.zip"
ARM64_SOURCE_SHA256 = "b147a5719d871f5b16b18a7da8533db1926f06018c2b00f1ecd20444f7a40057"
# The PSF's ARM distribution includes this exact Microsoft hybrid CRT companion.
# Its on-disk COFF machine is AMD64. It is not the interpreter or a plugin image.
_ARM64_CRT_SHA256 = "60c70e34e2e156f8bd214b92c2125c252e17d86ac8a25799ea1a4ecabde1d97c"
MAX_MEMBERS = 8192
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_MEMBER_BYTES = 32 * 1024 * 1024
_INVALID = re.compile(r'[\x00-\x1f\x7f<>:"\\|?*]')
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9]|LPT[1-9])(?:\.|\Z)", re.I)
_REQUIRED = {
    "python.exe",
    "pythonw.exe",
    "python314.dll",
    "python3.dll",
    "LICENSE.txt",
    "__install__.json",
    "Lib/os.py",
    "Lib/encodings/__init__.py",
    "Lib/tkinter/__init__.py",
    "DLLs/_tkinter.pyd",
    "DLLs/tcl90.dll",
    "DLLs/tcl9tk90.dll",
    "DLLs/_sqlite3.pyd",
    "DLLs/sqlite3.dll",
    "DLLs/_ssl.pyd",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
}


@dataclass(frozen=True)
class PythonTarget:
    tag: str
    abi: str
    machine: int
    url: str
    sha256: str


def python_target(architecture: str) -> PythonTarget:
    if architecture == "x86_64":
        return PythonTarget("3.14-64", "win-amd64", 0x8664, SOURCE_URL, SOURCE_SHA256)
    if architecture == "arm64":
        return PythonTarget(
            "3.14-arm64", "win-arm64", 0xAA64, ARM64_SOURCE_URL, ARM64_SOURCE_SHA256
        )
    raise ReleaseValidationError("Select an exact native Windows Python architecture")


@dataclass(frozen=True)
class PythonInput:
    contents: bytes
    files: dict[str, dict[str, int | str]]
    directories: tuple[str, ...]
    native_images: tuple[str, ...]


def _path(name: str) -> str:
    value = PurePosixPath(name)
    if (
        not name
        or not name.isascii()
        or value.as_posix() != name
        or value.is_absolute()
        or not 1 <= len(value.parts) <= 32
        or len(name) > 2048
        or _INVALID.search(name)
        or any(
            part in {".", ".."}
            or part.endswith((".", " "))
            or len(part) > 255
            or _RESERVED.match(part)
            for part in value.parts
        )
    ):
        raise ReleaseValidationError("Windows Python archive has a noncanonical path")
    return name


def _register_path(name: str, aliases: dict[str, str], directories: set[str], label: str) -> None:
    """Check a canonical entry and its parents, including implicit directories."""
    while True:
        if aliases.setdefault(name.casefold(), name) != name:
            raise ReleaseValidationError(f"{label} aliases a path")
        name = name.rpartition("/")[0]
        if not name or name in directories:
            return  # Known directories already have every parent checked.
        directories.add(name)


def require_pe_image(
    raw: bytes, *, machine: int, magic: int = 0x20B, executable: bool = False
) -> None:
    """Read the selected machine from the image, independently of its path or archive name."""
    if len(raw) < 64 or raw[:2] != b"MZ":
        raise ReleaseValidationError("Windows runtime input is not a PE image")
    offset = struct.unpack_from("<I", raw, 60)[0]
    if (
        not 64 <= offset <= len(raw) - 26
        or raw[offset : offset + 4] != b"PE\0\0"
        or struct.unpack_from("<H", raw, offset + 4)[0] != machine
        or struct.unpack_from("<H", raw, offset + 24)[0] != magic
        or (executable and (struct.unpack_from("<H", raw, offset + 22)[0] & 0x2002) != 0x0002)
    ):
        raise ReleaseValidationError("Windows image differs from the selected PE machine or format")


def _native(name: str, raw: bytes, target: PythonTarget) -> bool:
    if PurePosixPath(name).suffix.lower() not in {".exe", ".dll", ".pyd"}:
        return False
    # pip carries inert launch templates for all three Windows CPUs.
    template = re.fullmatch(r"Lib/site-packages/pip/_vendor/distlib/[tw](32|64|64-arm)\.exe", name)
    machine, magic = target.machine, 0x20B
    if template:
        machine, magic = {"32": (0x14C, 0x10B), "64": (0x8664, 0x20B), "64-arm": (0xAA64, 0x20B)}[
            template[1]
        ]
    elif target.machine == 0xAA64 and name == "vcruntime140_1.dll":
        if hashlib.sha256(raw).hexdigest() != _ARM64_CRT_SHA256:
            raise ReleaseValidationError("Windows ARM64 Python CRT differs from its pinned image")
        machine = 0x8664
    require_pe_image(raw, machine=machine, magic=magic, executable=name.lower().endswith(".exe"))
    return True


def inspect_python_input(path: Path, *, architecture: str = "x86_64") -> PythonInput:
    """Capture once; hash, CRC, layout and identity checks precede any extraction."""
    target = python_target(architecture)
    contents = read_regular_input(path, label="official Windows CPython ZIP")
    if hashlib.sha256(contents).hexdigest() != target.sha256:
        raise ReleaseValidationError("Windows CPython archive digest differs from its pin")
    files, aliases, names, directories, images = {}, {}, set(), set(), []
    expanded = 0
    metadata = None
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            entries = archive.infolist()
            if not 1 <= len(entries) <= MAX_MEMBERS:
                raise ReleaseValidationError("Windows Python archive exceeds its entry bound")
            for entry in entries:
                name = _path(entry.filename[:-1] if entry.is_dir() else entry.filename)
                expanded += entry.file_size
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (
                    name in names
                    or entry.orig_filename != entry.filename
                    or entry.flag_bits & 1
                    or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                    or mode not in {0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG}
                    or not 0 <= entry.file_size <= MAX_MEMBER_BYTES
                    or expanded > MAX_EXPANDED_BYTES
                    or (entry.is_dir() and entry.file_size)
                ):
                    raise ReleaseValidationError("Windows Python archive entry is unsupported")
                names.add(name)
                _register_path(name, aliases, directories, "Windows Python archive")
                if entry.is_dir():
                    directories.add(name)
                    continue
                if name.lower().endswith((".pth", "._pth")) or name.rpartition("/")[2].lower() in {
                    "sitecustomize.py",
                    "usercustomize.py",
                    "pyvenv.cfg",
                }:
                    raise ReleaseValidationError("Windows Python archive has a startup override")
                raw = archive.read(entry)
                if len(raw) != entry.file_size:
                    raise ReleaseValidationError("Windows Python archive entry is truncated")
                files[name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
                if _native(name, raw, target):
                    images.append(name)
                if name == "__install__.json":
                    metadata = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
            expected = {
                "schema": 1,
                "id": f"pythoncore-{target.tag}",
                "company": "PythonCore",
                "sort-version": PYTHON_VERSION,
                "tag": target.tag,
                "url": target.url,
                "executable": ".\\python.exe",
            }
            if (
                not files.keys() >= _REQUIRED
                or directories & files.keys()
                or not isinstance(metadata, dict)
                or any(metadata.get(k) != v for k, v in expected.items())
                or not archive.read("LICENSE.txt").strip()
            ):
                raise ReleaseValidationError("Windows Python archive identity or layout differs")
    except (zipfile.BadZipFile, OSError, ValueError, KeyError, NotImplementedError) as error:
        raise ReleaseValidationError("Windows Python archive is unreadable") from error
    return PythonInput(
        contents,
        files,
        tuple(sorted(directories, key=lambda p: (p.count("/"), p))),
        tuple(sorted(images)),
    )
