"""Extract the pinned PSF installer without running any installation scripts.

This prepares a private R&D runtime, not a signed or qualified distribution.
Copied native load commands/signatures are changed; build-only objects are omitted.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result

PYTHON_URL = "https://www.python.org/ftp/python/3.14.5/python-3.14.5-macos11.pkg"
PYTHON_SHA256 = "b28a8dc33c456dd06c97024697d63ca916cfb494594c06fa3e4ef4d41fa82335"
FRAMEWORK_PREFIX = "/Library/Frameworks/Python.framework/Versions/3.14"
PYTHON_BUILD = ["v3.14.5:5607950ef23", "May 10 2026 07:38:09"]
_MACH_MAGICS = {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}


def run_step(command: list[str], *, workspace: Path, label: str, timeout: float = 180) -> bytes:
    """Bound execution and retain private diagnostics, including failed steps."""
    state = workspace / "progress.json"
    state.write_text(json.dumps({"phase": label, "state": "running"}) + "\n")
    state.chmod(0o600)
    try:
        result = run_captured_process_result(
            command,
            cwd=workspace,
            environment={
                "HOME": str(workspace),
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "LANG": "C",
            },
            timeout_seconds=timeout,
            label=label,
            maximum_stdout_bytes=1024 * 1024,
            maximum_stderr_bytes=1024 * 1024,
            child_umask=0o077,
        )
        log = workspace / (label + ".log")
        log.write_bytes(result.stdout + result.stderr)
        log.chmod(0o600)
        if result.returncode:
            raise ReleaseValidationError(f"{label} failed; see the private preparation log")
    except BaseException:
        state.write_text(json.dumps({"phase": label, "state": "failed"}) + "\n")
        raise
    state.write_text(json.dumps({"phase": label, "state": "passed"}) + "\n")
    return result.stdout


def extract_python(package: Path, *, workspace: Path, runtime: Path) -> None:
    contents = read_regular_input(package, label="PSF Python installer")
    if hashlib.sha256(contents).hexdigest() != PYTHON_SHA256:
        raise ReleaseValidationError("Python installer differs from the pinned PSF archive")
    captured = workspace / "python.pkg"
    captured.write_bytes(contents)
    captured.chmod(0o600)
    signature = run_step(
        ["/usr/sbin/pkgutil", "--check-signature", str(captured)],
        workspace=workspace,
        label="python-signature",
    ).decode("utf-8")
    if "Developer ID Installer: Python Software Foundation (BMM5U3QVKW)" not in signature:
        raise ReleaseValidationError("Python installer signer is not the pinned PSF identity")
    expanded = workspace / "expanded"
    run_step(
        ["/usr/sbin/pkgutil", "--expand-full", str(captured), str(expanded)],
        workspace=workspace,
        label="python-extract",
    )
    source = expanded / "Python_Framework.pkg/Payload/Versions/3.14"
    runtime.mkdir(mode=0o700)
    (runtime / "bin").mkdir(mode=0o700)
    (runtime / "lib").mkdir(mode=0o700)
    for relative in ("Python", "bin/python3.14"):
        shutil.copyfile(source / relative, runtime / relative)
        (runtime / relative).chmod(0o700)
    # The command-line launcher delegates to Python.app. The outer framework's
    # Info.plist and developer SDK are not needed in this standalone layout.
    # In particular, python.o rebuilds the interpreter; this LLVM build object
    # does not belong in the signed standalone runtime.
    for relative in ("lib/python3.14", "Frameworks", "Resources/Python.app"):
        shutil.copytree(
            source / relative,
            runtime / relative,
            symlinks=True,
            ignore=shutil.ignore_patterns(
                "site-packages", "__pycache__", "_CodeSignature", "*.a", "*.o", "*Config.sh"
            ),
        )
    # The PSF archive contains these two dangling development-header aliases.
    # They have no runtime payload; do not carry broken links into an app.
    for framework in ("Tcl", "Tk"):
        alias = runtime / "Frameworks" / f"{framework}.framework/PrivateHeaders"
        if not alias.is_symlink() or os.readlink(alias) != "Versions/Current/PrivateHeaders":
            raise ReleaseValidationError("Python framework header inventory changed")
        alias.unlink()
    for path in sorted((source / "lib").glob("*.dylib")):
        destination = runtime / "lib" / path.name
        if path.is_symlink():
            destination.symlink_to(os.readlink(path))
        else:
            shutil.copyfile(path, destination)
    # Retain the installer's complete license notice as well as stdlib/framework licenses.
    shutil.copyfile(expanded / "Resources/License.rtf", runtime / "PYTHON-INSTALLER-LICENSE.rtf")
    private_tree(runtime)


def private_tree(root: Path) -> None:
    for path in (root, *sorted(root.rglob("*"))):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            target = Path(os.readlink(path))
            if target.is_absolute() or not path.resolve(strict=True).is_relative_to(root):
                raise ReleaseValidationError("runtime link escapes the prepared tree")
        elif stat.S_ISDIR(info.st_mode):
            path.chmod(0o700)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            path.chmod(0o700 if info.st_mode & 0o111 else 0o600)
        else:
            raise ReleaseValidationError("runtime contains an unsupported filesystem entry")


def dependency_names(output: bytes) -> set[str]:
    return {
        line.strip().split(" (", 1)[0]
        for line in output.decode().splitlines()
        if line.startswith("\t")
    }


def native_images(root: Path) -> list[Path]:
    result = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) in _MACH_MAGICS:
                result.append(path)
    return result


def require_closed_search_paths(output: bytes) -> None:
    # The pinned interpreter and selected wheels need no runtime search paths.
    # Supporting another loader policy must be deliberate, not an unchecked pass.
    if any("cmd LC_RPATH\n" in block for block in output.decode().split("Load command")):
        raise ReleaseValidationError("runtime has an unsupported native search path")


def native_search_paths(output: bytes) -> list[str]:
    paths = []
    for block in output.decode().split("Load command"):
        if "cmd LC_RPATH\n" in block:
            match = re.search(r"\bpath (.*?) \(offset \d+\)", block)
            if match is None:
                raise ReleaseValidationError("wheel native search path is malformed")
            paths.append(match[1])
    return sorted(set(paths))


def relocated_reference(reference: str, *, binary: Path, runtime: Path) -> str:
    if reference.startswith(FRAMEWORK_PREFIX + "/"):
        target = runtime / reference.removeprefix(FRAMEWORK_PREFIX + "/")
        if not target.resolve(strict=True).is_relative_to(runtime):
            raise ReleaseValidationError("native library escapes the runtime")
        return "@loader_path/" + os.path.relpath(target, binary.parent)
    return reference


def validate_native_reference(reference: str, *, binary: Path, runtime: Path) -> None:
    if reference.startswith(("/usr/lib/", "/System/Library/")):
        if "/../" in reference or "/./" in reference:
            raise ReleaseValidationError("native system dependency is not canonical")
        return
    if reference.startswith("@loader_path/"):
        target = binary.parent / reference.removeprefix("@loader_path/")
        if target.resolve(strict=True).is_relative_to(runtime):
            return
    raise ReleaseValidationError("native dependency is not contained or supplied by macOS")


def relocate_python(runtime: Path, *, workspace: Path) -> list[str]:
    binaries = native_images(runtime)
    if not binaries:
        raise ReleaseValidationError("Python runtime contains no native binaries")
    for index, binary in enumerate(binaries):
        names = dependency_names(
            run_step(
                ["/usr/bin/otool", "-L", str(binary)],
                workspace=workspace,
                label=f"native-{index}-before",
            )
        )
        changes = []
        for name in sorted(names):
            replacement = relocated_reference(name, binary=binary, runtime=runtime)
            if replacement != name:
                changes.extend(("-change", name, replacement))
        # Shared-library identity is not a dependency. Give it a relative name too.
        ids = run_step(
            ["/usr/bin/otool", "-D", str(binary)], workspace=workspace, label=f"native-{index}-id"
        )
        if any(line.startswith(FRAMEWORK_PREFIX + "/") for line in ids.decode().splitlines()):
            changes.extend(("-id", "@loader_path/" + binary.name))
        load_commands = run_step(
            ["/usr/bin/otool", "-l", str(binary)],
            workspace=workspace,
            label=f"native-{index}-commands",
        )
        require_closed_search_paths(load_commands)
        if changes:
            run_step(
                ["/usr/bin/install_name_tool", *changes, str(binary)],
                workspace=workspace,
                label=f"native-{index}-relocate",
            )
            run_step(
                ["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(binary)],
                workspace=workspace,
                label=f"native-{index}-sign",
            )
        after = run_step(
            ["/usr/bin/otool", "-L", str(binary)],
            workspace=workspace,
            label=f"native-{index}-after",
        )
        for name in dependency_names(after):
            validate_native_reference(name, binary=binary, runtime=runtime)
    return [path.relative_to(runtime).as_posix() for path in binaries]


def inspect_wheel_native_images(runtime: Path, *, workspace: Path) -> dict[str, list[str]]:
    """Check static dependencies without modifying wheel-authenticated bytes."""
    binaries = native_images(runtime / "lib/python3.14/site-packages")
    records = {}
    for index, binary in enumerate(binaries):
        dependencies = dependency_names(
            run_step(
                ["/usr/bin/otool", "-L", str(binary)],
                workspace=workspace,
                label=f"wheel-{index}-libraries",
            )
        )
        ids = run_step(
            ["/usr/bin/otool", "-D", str(binary)], workspace=workspace, label=f"wheel-{index}-id"
        )
        # LC_ID_DYLIB identifies this image; it does not load an external image.
        identities = {line for line in ids.decode().splitlines() if line.startswith(("/", "@"))}
        for reference in dependencies - identities:
            validate_native_reference(reference, binary=binary, runtime=runtime)
        commands = run_step(
            ["/usr/bin/otool", "-l", str(binary)],
            workspace=workspace,
            label=f"wheel-{index}-commands",
        )
        require_closed_search_paths(commands)
        records[binary.relative_to(runtime).as_posix()] = []
    return records


def probe_python(runtime: Path, *, workspace: Path, label: str) -> dict[str, object]:
    source = (
        "import json,sys,sysconfig,platform,ssl,sqlite3,subprocess,tkinter;"
        "print(json.dumps(dict(version=list(sys.version_info),build=list(platform.python_build()),"
        "machine=platform.machine(),soabi=sysconfig.get_config_var('SOABI'),"
        "debug=sysconfig.get_config_var('Py_DEBUG'),prefix=sys.prefix,base_prefix=sys.base_prefix,"
        "executable=sys.executable,search_path=sys.path,tcl_library=tkinter.Tcl().eval('info library'))))"
    )
    result = json.loads(
        run_step(
            [str(runtime / "bin/python3.14"), "-I", "-B", "-c", source],
            workspace=workspace,
            label=label,
        )
    )
    if (
        result["version"] != [3, 14, 5, "final", 0]
        or result["build"] != PYTHON_BUILD
        or result["soabi"] != "cpython-314-darwin"
        or result["debug"] != 0
        or result["prefix"] != str(runtime)
        or result["base_prefix"] != str(runtime)
        or result["executable"] != str(runtime / "bin/python3.14")
        or result["machine"] != platform.machine()
        or any(not Path(path).is_relative_to(runtime) for path in result["search_path"])
        or not Path(result["tcl_library"]).is_relative_to(runtime)
    ):
        raise ReleaseValidationError(
            "prepared Python does not satisfy the supported runtime identity"
        )
    return result
