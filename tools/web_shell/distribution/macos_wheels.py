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
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import LockedWheel, locked_wheel_scripts
from tools.web_shell.distribution.macos_python import (
    DeveloperID,
    dependency_names,
    native_images,
    native_search_paths,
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


def _digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _repack(wheel: LockedWheel, changes: dict[str, bytes]) -> LockedWheel:
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(wheel.contents)) as source:
        record = next(name for name in source.namelist() if name.endswith(".dist-info/RECORD"))
        if any(name in source.namelist() for name in (record + ".jws", record + ".p7s")):
            raise ReleaseValidationError("cannot retain a signature over modified wheel bytes")
        rows = list(csv.reader(io.StringIO(source.read(record).decode())))
        for row in rows:
            contents = changes.get(row[0])
            if contents is not None:
                digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
                row[1:] = ["sha256=" + digest.decode(), str(len(contents))]
        text = io.StringIO(newline="")
        csv.writer(text, lineterminator="\n").writerows(rows)
        replacements = {**changes, record: text.getvalue().encode()}
        with zipfile.ZipFile(output, "w") as destination:
            for member in source.infolist():
                destination.writestr(member, replacements.get(member.filename, source.read(member)))
    contents = output.getvalue()
    # Do not attribute derived bytes to an upstream download URL.
    derived = replace(wheel, contents=contents, sha256=_digest(contents), source_url=None)
    locked_wheel_scripts(derived)  # Validate the complete new RECORD, not just changed files.
    return derived


def prepare_native_wheels(
    wheels: Mapping[str, LockedWheel], *, workspace: Path, signing: DeveloperID | None = None
) -> tuple[dict[str, LockedWheel], dict[str, object]]:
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
        changes = {}
        images = {}
        for index, binary in enumerate(native_images(tree)):
            label = f"normalize-{name}-{index}"
            commands = run_step(
                ["/usr/bin/otool", "-l", str(binary)], workspace=workspace, label=label + "-before"
            )
            paths = native_search_paths(commands)
            if not paths and signing is None:
                continue
            relative = binary.relative_to(tree).as_posix()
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
        if signing is not None:
            records[name]["signing"] = {
                "certificate_sha1": signing.certificate_sha1,
                "team_id": signing.team_id,
            }
    return result, records
