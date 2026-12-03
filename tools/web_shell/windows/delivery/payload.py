"""Prepare a Windows application archive and manifest for separate catalog signing.

Only already assembled, locally selected application inputs are accepted. This
offline step neither signs nor installs anything and supplies no qualification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import zipfile
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.desktop.application import APP_SCHEMA, RELEASE_FILES
from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.preparation import (
    application_bundle,
    python_input,
    python_runtime,
    tree,
)
from tools.web_shell.windows.preparation.application_runtime import _fresh_paths


def validate_application(
    contents: dict[str, bytes | None], expected_digest: str, *, architecture: str = "x86_64"
) -> str:
    """Bind the captured runtime and complete release to the caller's selection."""
    if re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest) is None:
        raise ReleaseValidationError("An explicit compatibility SHA-256 is required")
    try:
        release = {name: contents["release/" + name] for name in RELEASE_FILES.values()}
        desktop = json.loads(contents["desktop.json"])
        if desktop != {"schema": APP_SCHEMA, "compatibility_sha256": expected_digest}:
            raise ValueError
        if (
            "sha256:" + hashlib.sha256(release["shell-compatibility.json"]).hexdigest()
            != expected_digest
        ):
            raise ValueError
        assembled = {
            "desktop.json",
            "application-assembly.json",
            "distribution.json",
            "desktop/update.ps1",
            "release",
            *("release/" + name for name in RELEASE_FILES.values()),
        }
        distribution = json.loads(contents.get("distribution.json", b"{}"))
        if distribution and distribution["architecture"] != architecture:
            raise ValueError
        if distribution.get("installation_owner") == "chocolatey":
            if architecture != "x86_64":
                raise ValueError
            verifier.validate(contents)
            assembled.update(verifier.FILES)
        prepared = {name: raw for name, raw in contents.items() if name not in assembled}
        application_bundle.validate_prepared_release(prepared, release, architecture=architecture)
        version = json.loads(release["compatibility-lock.json"])["release"]["version"]
        if not re.fullmatch(
            r"(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})(?:(?:a|b|rc)[1-9][0-9]{0,3})?",
            version,
        ):
            raise ValueError
        return version
    except KeyError, TypeError, ValueError:
        raise ReleaseValidationError("Application differs from the selected release") from None


def write_archive(contents: dict[str, bytes | None], output: Path) -> dict:
    """Preserve all directories, including the runtime's empty TLS directory."""
    directories = tree.tree_paths(contents)
    files = {name: raw for name, raw in contents.items() if raw is not None}
    if not files:
        raise ReleaseValidationError("An application archive must contain files")
    with output.open("xb") as stream:
        with zipfile.ZipFile(
            stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for name in sorted(directories | files.keys()):
                directory = name in directories
                info = zipfile.ZipInfo(name + "/" if directory else name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (
                    ((stat.S_IFDIR | 0o755) << 16) | 0x10
                    if directory
                    else (stat.S_IFREG | 0o644) << 16
                )
                archive.writestr(
                    info,
                    b"" if directory else files[name],
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=6,
                )
        stream.flush()
        os.fsync(stream.fileno())
    # Read back the actual archive rather than trusting a successful write call.
    with zipfile.ZipFile(output) as archive:
        expected = {name + "/" for name in directories} | files.keys()
        if set(archive.namelist()) != expected or len(archive.infolist()) != len(expected):
            raise ReleaseValidationError("Application archive inventory differs")
        for name, raw in files.items():
            with archive.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").digest() != hashlib.sha256(raw).digest():
                    raise ReleaseValidationError("Application archive readback differs")
    with output.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "sha256": digest,
        "bytes": output.stat().st_size,
        "files": len(files),
        "directories": len(directories),
    }


def prepare_payload(
    *,
    application: Path,
    installer: Path,
    installer_sha256: str,
    expected_digest: str,
    workspace: Path,
    output: Path,
    architecture: str = "x86_64",
) -> dict:
    target = python_runtime.require_native_target(architecture)
    _fresh_paths(workspace, output, (application, installer))
    if re.fullmatch(r"[0-9a-f]{64}", installer_sha256) is None:
        raise ReleaseValidationError("An explicit installer SHA-256 is required")
    image = read_regular_input(installer, label="selected signed installer")
    if (
        not 256 <= len(image) <= 4 * 1024 * 1024
        or not image.startswith(b"MZ")
        or hashlib.sha256(image).hexdigest() != installer_sha256
    ):
        raise ReleaseValidationError("Installer differs from its selected bytes")
    python_input.require_pe_image(image, machine=target.machine, executable=True)
    create_private_directory(workspace)
    try:
        application_bundle.verify_application(application, workspace, "payload-application")
        contents = tree.read_tree(application)
        version = validate_application(contents, expected_digest, architecture=architecture)
        create_private_directory(output)
        archive = write_archive(contents, output / "application.zip")
        with private_directory(output) as retained:
            tree.write_file(retained.api, retained.handle, "BranespaceInstaller.exe", image)
        document = {
            "schema": "branespace.windows_download.v1",
            "version": version,
            "architecture": architecture,
            "compatibility_sha256": expected_digest.removeprefix("sha256:"),
            "archive_sha256": archive["sha256"],
            "archive_bytes": archive["bytes"],
            "installer_sha256": installer_sha256,
            "installer_bytes": len(image),
        }
        raw = (json.dumps(document, separators=(",", ":")) + "\n").encode("ascii")
        # The manifest appears only after archive and installer are complete.
        write_bytes(output / "payload.json", raw)
        report = {
            "qualified": False,
            "publication_eligible": False,
            "instance_created": False,
            "catalog_signature_required": True,
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "archive": archive,
            "manifest": document,
        }
        write_bytes(workspace / "result.json", json_bytes(report))
        return report
    except BaseException as error:
        with suppress(Exception):
            write_bytes(
                workspace / "failure.json",
                json_bytes(
                    {"qualified": False, "error_type": type(error).__name__, "files_retained": True}
                ),
            )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    for name in ("application", "installer", "workspace", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--installer-sha256", required=True)
    parser.add_argument("--expected-compatibility-sha256", dest="expected_digest", required=True)
    args = parser.parse_args()
    try:
        result = prepare_payload(**vars(args))
    except OSError, RuntimeError, ValueError:
        parser.exit(1, "Windows payload preparation failed; partial files are retained.\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
