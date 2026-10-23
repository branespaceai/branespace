"""Prepare and relocate an offline Windows x64 Python base from its pinned ZIP.

Run on native Windows with a fresh output path. No host Python registration,
installer, network access, application signing or release qualification occurs.
This base still needs the exact Core/plugin wheel closure and prepared TLS roots.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import sys
import zipfile
from contextlib import ExitStack, suppress
from pathlib import Path, PurePosixPath

from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import commands, python_input

_PROBE = r"""
import bz2, compression.zstd, ctypes, json, lzma, platform, sqlite3, ssl, sys, tkinter, zlib
from pathlib import Path
root = Path(sys.argv[1])
assert sys.platform == 'win32' and platform.machine() == 'AMD64'
assert sys.version_info[:3] == (3, 14, 8) and ctypes.sizeof(ctypes.c_void_p) == 8
assert sys.flags.isolated and sys.flags.dont_write_bytecode
assert Path(sys.executable) == root / 'python.exe'
assert Path(sys.prefix) == root and sys.prefix == sys.base_prefix
assert all(Path(p).is_relative_to(root) for p in sys.path)
for module in (bz2, lzma, zlib, compression.zstd):
    assert module.decompress(module.compress(b'Branespace Python probe')) == b'Branespace Python probe'
with sqlite3.connect(':memory:') as db:
    assert db.execute('select 42').fetchone() == (42,)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
window = tkinter.Tk()
try:
    window.withdraw()
    window.update_idletasks()
    assert window.tk.eval('expr {6 * 7}') == '42'
    assert window.tk.call('tk', 'windowingsystem') == 'win32'
    tcl = window.tk.eval('info patchlevel')
    tk = window.tk.call('package', 'provide', 'Tk')
finally:
    window.destroy()
for module in tuple(sys.modules.values()):
    origin = getattr(module, '__file__', None)
    if origin and not origin.startswith('<'):
        assert Path(origin).is_relative_to(root), origin
print(json.dumps({'python': platform.python_version(), 'machine': platform.machine(),
    'prefix': str(root), 'openssl': ssl.OPENSSL_VERSION, 'sqlite': sqlite3.sqlite_version,
    'tcl': tcl, 'tk': tk, 'isolated': True, 'module_origins_inside_runtime': True}))
"""


def _checked(api, handle):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    if api.security.inspect(handle) != "mutable":
        raise ReleaseValidationError("Windows Python preparation lost private file custody")
    return facts


def _write_file(api, parent, name: str, raw: bytes) -> None:
    """Exclusive handle-relative creation also supports legitimate empty modules."""
    with api.security.descriptor("mutable") as security:
        handle = api.open(parent, name, directory=False, create=True, descriptor=security)
    try:
        api.write(handle, raw)
        api.flush(handle)
        facts = _checked(api, handle)
        if facts.size != len(raw) or api.read(handle, len(raw)) != raw:
            raise ReleaseValidationError("Windows Python preparation file readback differs")
    finally:
        api.close(handle)


def extract_runtime(captured: python_input.PythonInput, runtime: Path) -> None:
    """Materialize captured bytes only; no existing directory or file is adopted."""
    create_private_directory(runtime)
    with private_directory(runtime) as root, ExitStack() as stack:
        api, handles = root.api, {".": root.handle}
        with api.security.descriptor("mutable") as security:
            for name in captured.directories:
                path = PurePosixPath(name)
                handle = api.open(
                    handles[path.parent.as_posix()],
                    path.name,
                    directory=True,
                    create=True,
                    descriptor=security,
                )
                stack.callback(api.close, handle)
                _checked(api, handle)
                handles[name] = handle
        with zipfile.ZipFile(io.BytesIO(captured.contents)) as archive:
            for name in captured.files:
                path = PurePosixPath(name)
                _write_file(api, handles[path.parent.as_posix()], path.name, archive.read(name))
        for handle in reversed(tuple(handles.values())):
            api.flush(handle)


def runtime_inventory(runtime: Path) -> dict:
    """Inspect every retained native object, including zero-byte files and directories."""
    records = {}
    with private_directory(runtime) as root:
        api = root.api

        def visit(parent, prefix):
            # Enumeration selects only the required open kind. The native open
            # below rejects changed types, reparse objects and unsafe custody.
            current = runtime / prefix if prefix else runtime
            with os.scandir("\\\\?\\" + str(current)) as entries:
                kinds = {entry.name: entry.is_dir(follow_symlinks=False) for entry in entries}
            if set(kinds) != set(api.names(parent)):
                raise ReleaseValidationError("Windows Python runtime directory changed")
            for name, directory in kinds.items():
                relative = f"{prefix}/{name}" if prefix else name
                python_input._path(relative)
                with api.opened(parent, name, directory=directory) as handle:
                    before = _checked(api, handle)
                    if directory:
                        records[relative] = {"directory": True}
                        visit(handle, relative)
                    else:
                        if before.size > python_input.MAX_MEMBER_BYTES:
                            raise ReleaseValidationError(
                                "Windows Python runtime file exceeds bound"
                            )
                        raw = api.read(handle, python_input.MAX_MEMBER_BYTES)
                        if len(raw) != before.size or _checked(api, handle) != before:
                            raise ReleaseValidationError(
                                "Windows Python runtime changed during read"
                            )
                        records[relative] = {
                            "bytes": len(raw),
                            "sha256": hashlib.sha256(raw).hexdigest(),
                        }

        visit(root.handle, "")
    return records


def prepare_runtime(*, archive: Path, output: Path) -> Path:
    if sys.platform != "win32" or platform.machine() != "AMD64":
        raise ReleaseValidationError("Prepare the Windows Python base on native x64 Windows")
    if not output.is_absolute() or output.parent.resolve(strict=True) != output.parent:
        raise ReleaseValidationError("Windows Python output must have a canonical absolute parent")
    if output.exists() or output.is_symlink():
        raise ReleaseValidationError("Windows Python preparation requires a fresh output")
    captured = python_input.inspect_python_input(archive)
    create_private_directory(output)
    try:
        original = output / "extracted"
        extract_runtime(captured, original)
        inventory = {**captured.files, **{p: {"directory": True} for p in captured.directories}}
        if runtime_inventory(original) != inventory:
            raise ReleaseValidationError("Extracted Windows Python differs from captured input")
        before = json.loads(
            commands.run_step(
                [str(original / "python.exe"), "-I", "-B", "-c", _PROBE, str(original)],
                workspace=output,
                label="python-before-relocation",
                timeout=60,
            )
        )
        runtime = output / "prepared runtime"
        original.rename(runtime)
        after = json.loads(
            commands.run_step(
                [str(runtime / "python.exe"), "-I", "-B", "-c", _PROBE, str(runtime)],
                workspace=output,
                label="python-after-relocation",
                timeout=60,
            )
        )
        if runtime_inventory(runtime) != inventory:
            raise ReleaseValidationError("Windows Python runtime changed during relocation")
        if {**before, "prefix": str(runtime)} != after:
            raise ReleaseValidationError("Windows Python runtime behavior changed after relocation")
        payload = (json.dumps(inventory, sort_keys=True, separators=(",", ":")) + "\n").encode()
        with private_directory(output) as root:
            _write_file(root.api, root.handle, "python-files.json", payload)
        report = {
            "schema": "branespace.windows_python_preparation.v1",
            "qualified": False,
            "publication_eligible": False,
            "python": {
                "version": python_input.PYTHON_VERSION,
                "url": python_input.SOURCE_URL,
                "sha256": python_input.SOURCE_SHA256,
            },
            "architecture": "x64",
            "files": len(captured.files),
            "directories": len(captured.directories),
            "native_images": len(captured.native_images),
            "inventory_sha256": hashlib.sha256(payload).hexdigest(),
            "runtime": runtime.name,
            "before": before,
            "after": after,
            "dependency_closure_prepared": False,
            "application_tls_prepared": False,
        }
        write_bytes(output / "python-base.json", json_bytes(report))
        return runtime
    except BaseException as error:
        with suppress(Exception):
            write_bytes(
                output / "stopped.json",
                json_bytes(
                    {
                        "qualified": False,
                        "error_type": type(error).__name__,
                        "files_retained": True,
                    }
                ),
            )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        runtime = prepare_runtime(archive=args.python_archive, output=args.output)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Windows Python preparation failed: {error}\n")
    print(json.dumps({"qualified": False, "runtime": str(runtime)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
