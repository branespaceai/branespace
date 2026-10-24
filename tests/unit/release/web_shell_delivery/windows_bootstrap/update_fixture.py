"""Inert signed-file inputs for the installed updater's native Windows probe."""

import argparse
import base64
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

from branespace.app.runtime.desktop import files
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.delivery.render import render_updater
from tools.web_shell.windows.preparation.distribution import write_distribution


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True) + "\n").encode()


def prepare(root, source, origin, pin, version, revision, owner="direct", nuget_package=None):
    content = root / "content"
    files.directory(root, private=True, create=True)
    files.directory(content, private=True, create=True)
    for name in ("bin", "runtime", "release", "desktop"):
        files.directory(content / name, private=True, create=True)
    # All three entrypoints are signed inert native executables. No Python,
    # instance, private database or candidate application code is run here.
    entry = (source / "BranespaceInstaller.exe").read_bytes()
    for name in ("bin/Branespace.exe", "bin/BranespaceService.exe", "runtime/python.exe"):
        # Executable fixture bytes are not bounded operational JSON records.
        (content / name).write_bytes(entry)
    lock = encode(
        {
            "schema_id": "branespace.release_compatibility_lock.v1",
            "schema_version": 1,
            "release": {"version": version},
        }
    )
    record = encode(
        {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "core": {"compatibility_lock_sha256": "sha256:" + digest(lock)},
            "envelope": {"operating_system": {"name": "windows", "architecture": "x86_64"}},
        }
    )
    files.write_bytes(content / "release/compatibility-lock.json", lock)
    files.write_bytes(content / "release/shell-compatibility.json", record)
    files.write_bytes(
        content / "desktop.json",
        encode(
            {
                "schema": "branespace.desktop_app.v1",
                "compatibility_sha256": "sha256:" + digest(record),
            }
        ),
    )
    write_distribution(
        content,
        {
            "origin": origin,
            "channel": "staging",
            "track": "preview",
            "installation_owner": owner,
            "revision": revision,
            "signer_sha256": [pin],
        },
    )
    if owner == "chocolatey":
        for name, raw in verifier.capture(nuget_package).items():
            (content / name).write_bytes(raw)
    (content / "release/fixture-version.txt").write_text(version)
    files.write_bytes(content / "desktop/update.ps1", render_updater(content).encode())
    archive = root / "application.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as output:
        for path in sorted(content.rglob("*")):
            if path.is_file():
                output.write(path, path.relative_to(content).as_posix())
    shutil.copyfile(source / "BranespaceInstaller.exe", root / "BranespaceInstaller.exe")
    manifest = {
        "schema": "branespace.windows_download.v1",
        "version": version,
        "architecture": "x86_64",
        "compatibility_sha256": digest(record),
        "archive_sha256": digest(archive.read_bytes()),
        "archive_bytes": archive.stat().st_size,
        "installer_sha256": digest(entry),
        "installer_bytes": len(entry),
    }
    (root / "payload.json").write_bytes(
        (json.dumps(manifest, separators=(",", ":")) + "\n").encode()
    )
    return manifest


def main():
    parser = argparse.ArgumentParser()
    for name in ("work", "source", "origin", "pin"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--single", action="store_true")
    parser.add_argument("--version")
    parser.add_argument("--revision", type=int)
    parser.add_argument("--owner", default="direct")
    parser.add_argument("--nuget-package", type=Path)
    args = parser.parse_args()
    root, source = Path(args.work), Path(args.source)
    if args.single:
        prepare(
            root,
            source,
            args.origin,
            args.pin,
            args.version,
            args.revision,
            args.owner,
            args.nuget_package,
        )
        return
    old = prepare(root / "old", source, args.origin, args.pin, "0.0.1", 1)
    new = prepare(root / "new", source, args.origin, args.pin, "0.1.0rc1", 2)
    raw = (root / "new/payload.json").read_bytes()
    selection = [
        digest((root / "old/content/distribution.json").read_bytes()),
        new["version"],
        2,
        new["compatibility_sha256"],
        digest(raw),
        len(raw),
    ]
    (root / "selection.json").write_bytes(
        encode(
            {
                "qualified": False,
                "old": old,
                "selection": base64.b64encode(
                    json.dumps(selection, separators=(",", ":")).encode()
                ).decode(),
            }
        )
    )


if __name__ == "__main__":
    main()
