"""Derive auditable macOS wheels after native relocation and optional owner signing.

The original lock and archives are unchanged. Pip installs hash-pinned derived
archives, whose RECORD and installed payloads receive the usual strict checks.
This preparation is not upstream publication or release qualification.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import platform
import re
import shutil
import stat
import tarfile
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts
from tools.web_shell.distribution.macos_python import (
    DeveloperID,
    dependency_names,
    native_images,
    native_search_paths,
    private_tree,
    require_closed_search_paths,
    run_step,
)

# One examined upstream artifact, not permission to rewrite arbitrary native
# wheels. A changed input, platform or search path requires a new disposition.
SEARCH_PATH_REMOVALS = {
    "e158cb00350dc278f3b91551101aa7d12415a66ebf2c91d8d5ac14e56ddd3ad0": {
        "PIL/.dylibs/libjpeg.62.4.0.dylib": [
            "/Users/runner/work/Pillow/Pillow/build/deps/darwin/lib"
        ],
    },
}

UNIXODBC_VERSION = "2.3.14"
UNIXODBC_URL = "https://www.unixodbc.org/unixODBC-2.3.14.tar.gz"
UNIXODBC_SHA256 = "4e2814de3e01fc30b0b9f75e83bb5aba91ab0384ee951286504bb70205524771"
# Each inspected upstream wheel has a different native load path. The build
# targets its declared minimum OS and preserves that platform's ODBC registration
# convention. These are preparation inputs, not qualified platform claims.
PYODBC_INPUTS = {
    "arm64": {
        "filename": "pyodbc-5.3.0-cp314-cp314-macosx_11_0_arm64.whl",
        "sha256": "7713c740a10f33df3cb08f49a023b7e1e25de0c7c99650876bbe717bc95ee780",
        "load": "/opt/homebrew/opt/unixodbc/lib/libodbc.2.dylib",
        "configuration": "/opt/homebrew/etc",
        "minimum_macos": "11.0",
    },
    "x86_64": {
        "filename": "pyodbc-5.3.0-cp314-cp314-macosx_10_15_x86_64.whl",
        "sha256": "3f1bdb3ce6480a17afaaef4b5242b356d4997a872f39e96f015cabef00613797",
        "load": "/usr/local/opt/unixodbc/lib/libodbc.2.dylib",
        "configuration": "/usr/local/etc",
        "minimum_macos": "10.15",
    },
}
_PYODBC_INFO = "pyodbc-5.3.0.dist-info"
_ODBC_LIBRARY = ".dylibs/libodbc.2.dylib"
_ODBC_EXTENSION = "pyodbc.cpython-314-darwin.so"


def _odbc_source(wheels: Mapping[str, LockedWheel], source: Path | None) -> bytes | None:
    wheel = wheels.get("pyodbc")
    if wheel is None:
        if source is not None:
            raise ReleaseValidationError("unixODBC source has no pyodbc consumer")
        return None
    reviewed = PYODBC_INPUTS.get(platform.machine())
    if (
        platform.system() != "Darwin"
        or reviewed is None
        or wheel.filename != reviewed["filename"]
        or wheel.sha256 != reviewed["sha256"]
        or wheel.version != "5.3.0"
    ):
        raise ReleaseValidationError("pyodbc requires a reviewed matching native macOS wheel")
    locked_wheel_scripts(wheel)
    if source is None:
        raise ReleaseValidationError(
            "pyodbc preparation requires the pinned unixODBC source archive"
        )
    contents = read_regular_input(source, label="unixODBC source")
    if _digest(contents) != UNIXODBC_SHA256:
        raise ReleaseValidationError("unixODBC source differs from the pinned upstream archive")
    return contents


def _extract_odbc_source(contents: bytes, destination: Path) -> Path:
    prefix = f"unixODBC-{UNIXODBC_VERSION}"
    with tarfile.open(fileobj=io.BytesIO(contents), mode="r:gz") as archive:
        members = archive.getmembers()
        names = [member.name.rstrip("/") for member in members]
        if (
            not members
            or len(members) > 2_000
            or sum(member.size for member in members) > 32 * 1024 * 1024
            or len({name.casefold() for name in names}) != len(names)
        ):
            raise ReleaseValidationError("unixODBC source archive inventory is invalid")
        for member, name in zip(members, names, strict=True):
            path = PurePosixPath(name)
            if (
                not (member.isfile() or member.isdir())
                or path.is_absolute()
                or path.as_posix() != name
                or ".." in path.parts
                or "\\" in name
                or not path.parts
                or path.parts[0] != prefix
            ):
                raise ReleaseValidationError("unixODBC source contains an unsafe archive member")
        destination.mkdir(mode=0o700)
        archive.extractall(destination, filter="data")
    private_tree(destination)
    return destination / prefix


def _bundle_odbc(
    contents: bytes, *, wheel_tree: Path, workspace: Path
) -> tuple[dict[str, bytes], dict[str, object]]:
    architecture = platform.machine()
    reviewed = PYODBC_INPUTS[architecture]
    source = _extract_odbc_source(contents, workspace / "unixodbc-source")
    build = workspace / "unixodbc-build"
    build.mkdir(mode=0o700)
    target = f"-arch {architecture} -mmacosx-version-min={reviewed['minimum_macos']}"
    options = [
        "--prefix=/branespace-native",
        f"--sysconfdir={reviewed['configuration']}",
        "--with-included-ltdl",
        "--disable-static",
        "--disable-readline",
        "--disable-drivers",
        "--disable-gui",
        "CC=/usr/bin/clang",
        "CXX=/usr/bin/clang++",
        f"CFLAGS=-O2 {target}",
        f"CXXFLAGS=-O2 {target}",
        f"LDFLAGS={target}",
    ]
    compiler = (
        run_step(["/usr/bin/clang", "--version"], workspace=build, label="compiler")
        .decode()
        .strip()
    )
    sdk = (
        run_step(["/usr/bin/xcrun", "--show-sdk-version"], workspace=build, label="sdk")
        .decode()
        .strip()
    )
    run_step([str(source / "configure"), *options], workspace=build, label="configure", timeout=120)
    run_step(["/usr/bin/make", "-j4"], workspace=build, label="make", timeout=240)
    library = wheel_tree / _ODBC_LIBRARY
    if library.exists() or library.parent.exists():
        raise ReleaseValidationError(
            "pyodbc already contains an unexpected native-library directory"
        )
    library.parent.mkdir(mode=0o700)
    built = build / "DriverManager/.libs/libodbc.2.dylib"
    # libtool creates this exact local alias; never follow an arbitrary output link.
    target_library = built.resolve(strict=True)
    if not target_library.is_relative_to(build):
        raise ReleaseValidationError("unixODBC build output escapes its private workspace")
    shutil.copyfile(target_library, library)
    native_arch = (
        run_step(
            ["/usr/bin/lipo", "-archs", str(library)], workspace=build, label="library-architecture"
        )
        .decode()
        .strip()
    )
    if native_arch != architecture:
        raise ReleaseValidationError("unixODBC library does not match the native target")
    commands = run_step(
        ["/usr/bin/otool", "-l", str(library)], workspace=build, label="library-deployment-target"
    ).decode()
    minima = []
    for block in commands.split("Load command"):
        if "cmd LC_BUILD_VERSION\n" in block:
            minima.extend(re.findall(r"\bminos ([0-9.]+)\n", block))
        elif "cmd LC_VERSION_MIN_MACOSX\n" in block:
            minima.extend(re.findall(r"\bversion ([0-9.]+)\n", block))
    if len(minima) != 1 or minima[0] != reviewed["minimum_macos"]:
        raise ReleaseValidationError("unixODBC library changed the wheel's deployment target")
    library_before = _digest(library.read_bytes())
    extension = wheel_tree / _ODBC_EXTENSION
    original_loads = dependency_names(
        run_step(["/usr/bin/otool", "-L", str(extension)], workspace=build, label="pyodbc-loads")
    )
    if original_loads != {
        reviewed["load"],
        "/usr/lib/libSystem.B.dylib",
        "/usr/lib/libc++.1.dylib",
    }:
        raise ReleaseValidationError("pyodbc has unexpected native dependencies")
    run_step(
        ["/usr/bin/install_name_tool", "-id", "@loader_path/libodbc.2.dylib", str(library)],
        workspace=build,
        label="library-identity",
    )
    run_step(
        [
            "/usr/bin/install_name_tool",
            "-change",
            reviewed["load"],
            "@loader_path/" + _ODBC_LIBRARY,
            str(extension),
        ],
        workspace=build,
        label="pyodbc-relocation",
    )
    recipe = {
        "source": {"url": UNIXODBC_URL, "sha256": UNIXODBC_SHA256, "version": UNIXODBC_VERSION},
        "architecture": architecture,
        "minimum_macos": reviewed["minimum_macos"],
        "system_configuration": reviewed["configuration"],
        "compiler": compiler,
        "sdk": sdk,
        "host_macos": platform.mac_ver()[0],
        "build": {"configure_options": options, "make_arguments": ["-j4"], "out_of_tree": True},
        "built_library_sha256": library_before,
        "native_load_replacement": {
            "from": reviewed["load"],
            "to": "@loader_path/" + _ODBC_LIBRARY,
        },
        "library_identity": "@loader_path/libodbc.2.dylib",
        "signing": "The enclosing preparation record binds the final native signatures and hashes.",
        "release_qualified": False,
    }
    changes = {_ODBC_LIBRARY: library.read_bytes(), _ODBC_EXTENSION: extension.read_bytes()}
    for name in ("COPYING", "AUTHORS", "README", "libltdl/COPYING.LIB", "libltdl/README"):
        changes[f"{_PYODBC_INFO}/licenses/vendor/unixodbc/{name}"] = (source / name).read_bytes()
    changes[f"{_PYODBC_INFO}/native/unixODBC-{UNIXODBC_VERSION}.tar.gz"] = contents
    changes[f"{_PYODBC_INFO}/native/unixodbc-build.json"] = (
        json.dumps(recipe, indent=2, sort_keys=True) + "\n"
    ).encode()
    metadata = BytesParser(policy=policy.default).parsebytes(
        (wheel_tree / _PYODBC_INFO / "METADATA").read_bytes()
    )
    if metadata.get_all("License") != ["MIT"] or metadata.get("License-Expression") is not None:
        raise ReleaseValidationError(
            "pyodbc upstream license metadata differs from the reviewed input"
        )
    del metadata["License"]
    metadata.replace_header("Metadata-Version", "2.4")
    # The complete upstream source also contains GPL tools. Do not label the
    # enlarged derivative MIT-only or bypass the separate public legal review.
    metadata["License-Expression"] = "MIT AND LGPL-2.1-or-later AND GPL-2.0-or-later"
    for name in ("COPYING", "libltdl/COPYING.LIB"):
        metadata["License-File"] = f"vendor/unixodbc/{name}"
    changes[f"{_PYODBC_INFO}/METADATA"] = metadata.as_bytes(
        policy=policy.default.clone(max_line_length=0, utf8=True)
    )
    return changes, recipe


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _repack(wheel: LockedWheel, changes: dict[str, bytes]) -> LockedWheel:
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as source:
        record = next(name for name in source.namelist() if name.endswith(".dist-info/RECORD"))
        if record in changes:
            raise ReleaseValidationError("derived RECORD must be constructed from final payloads")
        if any(name in source.namelist() for name in (record + ".jws", record + ".p7s")):
            raise ReleaseValidationError("cannot retain a signature over modified wheel bytes")
        rows = list(csv.reader(io.StringIO(source.read(record).decode())))
        for row in rows:
            contents = changes.get(row[0])
            if contents is not None:
                digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
                row[1:] = ["sha256=" + digest.decode(), str(len(contents))]
        additions = sorted(set(changes) - set(source.namelist()))
        for name in additions:
            contents = changes[name]
            digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
            rows.append([name, "sha256=" + digest.decode(), str(len(contents))])
        text = io.StringIO(newline="")
        csv.writer(text, lineterminator="\n").writerows(rows)
        replacements = {**changes, record: text.getvalue().encode()}
        with zipfile.ZipFile(output, "w") as destination:
            for member in source.infolist():
                destination.writestr(member, replacements.get(member.filename, source.read(member)))
            for name in additions:
                member = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                member.create_system = 3
                member.external_attr = (stat.S_IFREG | 0o644) << 16
                member.compress_type = zipfile.ZIP_DEFLATED
                destination.writestr(member, replacements[name])
    contents = output.getvalue()
    # Do not attribute derived bytes to an upstream download URL.
    derived = replace(wheel, contents=contents, sha256=_digest(contents), source_url=None)
    locked_wheel_scripts(derived)  # Validate the complete new RECORD, not just changed files.
    return derived


def prepare_native_wheels(
    wheels: Mapping[str, LockedWheel],
    *,
    workspace: Path,
    signing: DeveloperID | None = None,
    unixodbc_source: Path | None = None,
) -> tuple[dict[str, LockedWheel], dict[str, object]]:
    source_contents = _odbc_source(wheels, unixodbc_source)
    result = dict(wheels)
    records = {}
    root = workspace / "native-wheels"
    root.mkdir(mode=0o700)
    for name, wheel in sorted(wheels.items()):
        locked_wheel_scripts(wheel)  # Authenticate all archive paths and bytes before extraction.
        tree = root / name
        tree.mkdir(mode=0o700)
        with zipfile.ZipFile(io.BytesIO(wheel.contents)) as archive:
            archive.extractall(tree)
        changes, native_source = (
            _bundle_odbc(source_contents, wheel_tree=tree, workspace=workspace)
            if name == "pyodbc"
            else ({}, None)
        )
        images = {}
        for index, binary in enumerate(native_images(tree)):
            label = f"normalize-{name}-{index}"
            commands = run_step(
                ["/usr/bin/otool", "-l", str(binary)], workspace=workspace, label=label + "-before"
            )
            paths = native_search_paths(commands)
            relative = binary.relative_to(tree).as_posix()
            if not paths and signing is None and relative not in changes:
                continue
            if paths and SEARCH_PATH_REMOVALS.get(wheel.sha256, {}).get(relative) != paths:
                raise ReleaseValidationError(
                    "native wheel search path has no reviewed transformation"
                )
            dependencies = dependency_names(
                run_step(
                    ["/usr/bin/otool", "-L", str(binary)],
                    workspace=workspace,
                    label=label + "-loads",
                )
            )
            ids = run_step(
                ["/usr/bin/otool", "-D", str(binary)], workspace=workspace, label=label + "-id"
            )
            identities = {line for line in ids.decode().splitlines() if line.startswith(("/", "@"))}
            if any(item.startswith("@rpath/") for item in dependencies - identities):
                raise ReleaseValidationError("cannot remove a used native wheel search path")
            before = binary.read_bytes()
            if paths:
                run_step(
                    [
                        "/usr/bin/install_name_tool",
                        *(item for path in paths for item in ("-delete_rpath", path)),
                        str(binary),
                    ],
                    workspace=workspace,
                    label=label + "-remove",
                )
            if signing is None:
                run_step(
                    [
                        "/usr/bin/codesign",
                        "--force",
                        "--sign",
                        "-",
                        "--timestamp=none",
                        str(binary),
                    ],
                    workspace=workspace,
                    label=label + "-sign",
                )
            else:
                signing.sign(binary, workspace=workspace, label=label)
            after = run_step(
                ["/usr/bin/otool", "-l", str(binary)], workspace=workspace, label=label + "-after"
            )
            require_closed_search_paths(after)
            repeated = dependency_names(
                run_step(
                    ["/usr/bin/otool", "-L", str(binary)],
                    workspace=workspace,
                    label=label + "-recheck",
                )
            )
            if dependencies != repeated:
                raise ReleaseValidationError("wheel normalization changed native dependencies")
            changes[relative] = binary.read_bytes()
            images[relative] = {
                "removed_rpaths": paths,
                "original_sha256": _digest(before),
                "derived_sha256": _digest(changes[relative]),
            }
        if not changes:
            continue
        result[name] = _repack(wheel, changes)
        # Retain the exact install input beside diagnostics, with no mutation of source wheels.
        archive = root / result[name].filename
        archive.write_bytes(result[name].contents)
        archive.chmod(0o600)
        records[name] = {
            "operation": (
                "prepare-native-images-and-developer-id-sign"
                if signing is not None
                else "remove-unused-rpaths-and-adhoc-sign"
            ),
            "original_wheel_sha256": wheel.sha256,
            "derived_wheel_sha256": result[name].sha256,
            "images": images,
        }
        if native_source is not None:
            records[name]["bundled_unixodbc"] = native_source
        if signing is not None:
            records[name]["signing"] = {
                "certificate_sha1": signing.certificate_sha1,
                "team_id": signing.team_id,
            }
    return result, records
