"""Assemble exact hosted inputs into an unsigned-catalog Windows R&D payload."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
import zipfile
from pathlib import Path

from branespace.app.runtime.desktop.application import RELEASE_FILES
from branespace.app.runtime.web_shell.runtime_support import current_host
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.delivery.payload import prepare_payload
from tools.web_shell.windows.pipeline import production_target
from tools.web_shell.windows.pipeline.inputs import (
    HERE,
    NUGET_INPUT,
    build_selection,
    native_selection,
)
from tools.web_shell.windows.pipeline.native import capture_inputs
from tools.web_shell.windows.preparation import application_bundle, tree


def capture_archive(path: Path, expected_sha256: str) -> dict[str, bytes | None]:
    """Read only the selected bytes; retain empty directories and reject aliases."""
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise ReleaseValidationError("An exact archive SHA-256 is required")
    with path.open("rb") as source:
        if (
            os.fstat(source.fileno()).st_size > tree.MAX_TREE_BYTES
            or hashlib.file_digest(source, "sha256").hexdigest() != expected_sha256
        ):
            raise ReleaseValidationError("Assembly archive differs from its selected job output")
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            entries = archive.infolist()
            if not 1 <= len(entries) <= tree.MAX_ENTRIES:
                raise ReleaseValidationError("Assembly archive inventory exceeds its bound")
            names, size = {}, 0
            for entry in entries:
                directory = entry.is_dir()
                name = entry.filename[:-1] if directory else entry.filename
                kind = stat.S_IFMT(entry.external_attr >> 16)
                size += entry.file_size
                if (
                    name in names
                    or kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                    or entry.flag_bits & 1
                    or entry.file_size > tree.MAX_FILE_BYTES
                    or size > tree.MAX_TREE_BYTES
                    or (directory and entry.file_size)
                ):
                    raise ReleaseValidationError("Assembly archive contains an invalid entry")
                names[name] = None if directory else b""
            tree.tree_paths(names)
            return {
                entry.filename[:-1] if entry.is_dir() else entry.filename: (
                    None if entry.is_dir() else archive.read(entry)
                )
                for entry in entries
            }


def prepare(
    *,
    repository: Path,
    core_commit: str,
    source_archive: Path,
    source_sha256: str,
    prepared_archive: Path,
    prepared_sha256: str,
    release_archive: Path,
    release_sha256: str,
    compatibility_sha256: str,
    output: Path,
    installation_owner: str = "direct",
    revision: int = 1,
    architecture: str = "x86_64",
    production_target_path: Path | None = None,
    production_target_sha256: str | None = None,
    staging_target_path: Path | None = None,
    staging_target_sha256: str | None = None,
) -> dict:
    selected_target = production_target.select(
        production_target_path,
        production_target_sha256,
        core_commit,
        revision,
        staging_path=staging_target_path,
        staging_sha=staging_target_sha256,
    )
    selected = build_selection(installation_owner, revision, architecture)
    if selected_target is not None and selected_target["profile"]["architecture"] != architecture:
        raise ReleaseValidationError("Selected Windows build and release architectures differ")
    if architecture == "arm64" and selected_target is None:
        raise ReleaseValidationError("Native ARM64 assembly requires its own observed target")
    prepared = capture_archive(prepared_archive, prepared_sha256)
    release = capture_archive(release_archive, release_sha256)
    if set(release) != set(RELEASE_FILES.values()) or any(v is None for v in release.values()):
        raise ReleaseValidationError("Assembly requires the complete closed release inventory")
    if (
        "sha256:" + hashlib.sha256(release["shell-compatibility.json"]).hexdigest()
        != compatibility_sha256
    ):
        raise ReleaseValidationError("Assembly release differs from its selected compatibility")
    application_bundle.validate_prepared_release(prepared, release, architecture=architecture)
    sources, source_record = capture_inputs(
        source_archive,
        source_sha256,
        core_commit,
        installation_owner=installation_owner,
        revision=revision,
        architecture=architecture,
    )
    selection = native_selection(repository, architecture)
    if selected_target is not None:
        from tools.web_shell.windows.preparation.starter import INVENTORY, read_starter_bytes

        starter, _ = read_starter_bytes(
            sources["windows-starter.zip"], source_record["starter_sha256"]
        )
        lock = json.loads(release["compatibility-lock.json"])
        production_target.verify_binding(selected_target, source_record, lock, starter[INVENTORY])
        envelope = json.loads(release["shell-compatibility.json"])["envelope"]
        production_target.verify_assembly(
            selected_target, envelope, selection["signer_sha256"], current_host()
        )
        if prepared[INVENTORY] != starter[INVENTORY]:
            raise ReleaseValidationError(
                "The production release contains another Starter inventory"
            )
    if release["core.whl"] != sources["wheels/" + source_record["core_wheel"]]:
        raise ReleaseValidationError("Assembly Core differs from its selected source job")
    for name, claim in selection["entries"].items():
        if hashlib.sha256(sources["native/" + name]).hexdigest() != claim["sha256"]:
            raise ReleaseValidationError(
                "Assembly installer differs from its selected signed input"
            )
        if (
            name != "BranespaceInstaller.exe"
            and prepared["bin/" + name] != sources["native/" + name]
        ):
            raise ReleaseValidationError("Assembly launcher differs from its selected signed input")
    target = selected_target or json.loads((HERE / "rnd-target.json").read_bytes())
    if target["qualified"] is not False or (
        selected_target is None and target["distribution"]["channel"] != "staging"
    ):
        raise ReleaseValidationError(
            "Production assembly requires its own explicitly selected target"
        )
    distribution = {
        **target["distribution"],
        "installation_owner": installation_owner,
        "revision": revision,
        "signer_sha256": [selection["signer_sha256"]],
    }
    tree.write_tree(output, {})
    for name, contents in (("prepared", prepared), ("release", release)):
        tree.write_tree(output / name, contents)
    native_files = {"BranespaceInstaller.exe": sources["native/BranespaceInstaller.exe"]}
    nuget_package = None
    if installation_owner == "chocolatey":
        native_files[NUGET_INPUT] = sources[NUGET_INPUT]
        nuget_package = output / "native" / NUGET_INPUT
    tree.write_tree(output / "native", native_files)
    del prepared, release, sources
    assembly = application_bundle.assemble_application(
        prepared=output / "prepared",
        release=output / "release",
        expected_digest=compatibility_sha256,
        workspace=output / "assembly-check",
        output=output / "application",
        distribution=distribution,
        nuget_package=nuget_package,
        architecture=architecture,
    )
    print("ASSEMBLED_APPLICATION_AND_RELOCATION_VERIFIED", flush=True)
    payload = prepare_payload(
        application=output / "application",
        installer=output / "native/BranespaceInstaller.exe",
        installer_sha256=selection["entries"]["BranespaceInstaller.exe"]["sha256"],
        expected_digest=compatibility_sha256,
        workspace=output / "payload-check",
        output=output / "payload",
        architecture=architecture,
    )
    result = {
        "qualified": False,
        **selected,
        "passed": True,
        "source_commit": core_commit,
        "instance_created": False,
        "application_installed": False,
        "new_signatures": 0,
        "catalog_signature_required": True,
        "assembly": assembly,
        "payload": payload,
    }
    if selected_target is not None:
        result["target_sha256"] = production_target_sha256 or staging_target_sha256
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def signing_outputs(raw: bytes, expected_sha256: str) -> dict[str, str]:
    """Carry the exact bounded manifest through text job outputs, including LF."""
    if (
        type(raw) is not bytes
        or not 0 < len(raw) <= 4096
        or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None
        or hashlib.sha256(raw).hexdigest() != expected_sha256
    ):
        raise ReleaseValidationError("Signing input differs from the completed payload")
    return {
        "manifest_base64": base64.b64encode(raw).decode("ascii"),
        "manifest_sha256": expected_sha256,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-owner", choices=("direct", "chocolatey"), required=True)
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    parser.add_argument("--production-target-path", type=Path)
    parser.add_argument("--production-target-sha256")
    parser.add_argument("--staging-target-path", type=Path)
    parser.add_argument("--staging-target-sha256")
    for name in ("repository", "source-archive", "prepared-archive", "release-archive", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in (
        "core-commit",
        "source-sha256",
        "prepared-sha256",
        "release-sha256",
        "compatibility-sha256",
    ):
        parser.add_argument("--" + name, required=True)
    if sys.platform != "win32":
        parser.error("Native Windows assembly is required")
    args = parser.parse_args()
    result = prepare(**vars(args))
    if os.environ.get("GITHUB_OUTPUT"):
        with (args.output / "payload/payload.json").open("rb") as source:
            outputs = signing_outputs(source.read(4097), result["payload"]["manifest_sha256"])
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8", newline="\n") as sink:
            for name, value in outputs.items():
                sink.write(name + "=" + value + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
