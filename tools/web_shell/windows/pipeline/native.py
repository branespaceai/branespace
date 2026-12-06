"""Consume one exact CI input archive through the native Windows preparer."""

from __future__ import annotations

import argparse
import ctypes as c
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path, PureWindowsPath

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.delivery.payload import write_archive
from tools.web_shell.windows.pipeline.inputs import (
    NUGET_INPUT,
    build_selection,
    digest,
    native_selection,
)
from tools.web_shell.windows.preparation import (
    application_bundle,
    application_runtime,
    commands,
    tree,
)


def capture_inputs(
    archive: Path,
    expected_sha256: str,
    core_commit: str,
    *,
    installation_owner: str = "direct",
    revision: int = 1,
    architecture: str = "x86_64",
) -> tuple[dict, dict]:
    selected = build_selection(installation_owner, revision, architecture)
    if digest(archive) != expected_sha256:
        raise ReleaseValidationError("Hosted inputs differ from the source job output")
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if not 1 <= len(names) <= 128 or len(set(names)) != len(names):
            raise ReleaseValidationError("Hosted input inventory is invalid")
        if (
            any(entry.file_size > tree.MAX_FILE_BYTES for entry in bundle.infolist())
            or sum(entry.file_size for entry in bundle.infolist()) > tree.MAX_TREE_BYTES
        ):
            raise ReleaseValidationError("Hosted input exceeds its file bound")
        files = {name: bundle.read(name) for name in names}
    tree.tree_paths(files)
    record = json.loads(files.pop("inputs.json"))
    if (
        set(record)
        != {
            "qualified",
            "core_commit",
            "plugins_commit",
            "starter_sha256",
            "core_wheel",
            "files",
            *selected,
        }
        or record["qualified"] is not False
        or record["core_commit"] != core_commit
        or type(record["revision"]) is not int
        or any(record[key] != value for key, value in selected.items())
        or record["files"] != {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}
        or set(files)
        != {
            "python.zip",
            "pylock.toml",
            "windows-starter.zip",
            "native/Branespace.exe",
            "native/BranespaceService.exe",
            "native/BranespaceInstaller.exe",
        }
        | {name for name in files if name.startswith("wheels/") and name.endswith(".whl")}
        | ({NUGET_INPUT} if installation_owner == "chocolatey" else set())
        or "wheels/" + record["core_wheel"] not in files
        or hashlib.sha256(files["windows-starter.zip"]).hexdigest() != record["starter_sha256"]
    ):
        raise ReleaseValidationError("Hosted input record differs from its complete payload")
    if (
        installation_owner == "chocolatey"
        and hashlib.sha256(files[NUGET_INPUT]).hexdigest() != verifier.PACKAGE_SHA256
    ):
        raise ReleaseValidationError("Hosted NuGet verifier differs from its fixed input")
    return files, record


def _powershell() -> Path:
    """Resolve the builder tool without requiring an unelevated desktop owner."""
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.GetSystemDirectoryW.argtypes = [c.c_wchar_p, c.c_uint32]
    kernel.GetSystemDirectoryW.restype = c.c_uint32
    value = c.create_unicode_buffer(32768)
    length = kernel.GetSystemDirectoryW(value, len(value))
    if not 0 < length < len(value) or not PureWindowsPath(value.value).is_absolute():
        raise ReleaseValidationError("Windows system directory is unavailable")
    return Path(str(PureWindowsPath(value.value) / "WindowsPowerShell/v1.0/powershell.exe"))


def _verifier_command(workspace: Path) -> list[str]:
    command = [str(_powershell()), "-NoProfile", "-NonInteractive"]
    # A clean client defaults to Restricted. Only the known local build script
    # needs a process policy. Preserve every explicitly configured policy.
    policy = commands.run_step(
        command
        + [
            "-Command",
            "$ErrorActionPreference='Stop'; "
            "$policies=@(Microsoft.PowerShell.Security\\Get-ExecutionPolicy -List); "
            "if ($policies.Count -ne 5) { exit 1 }; "
            "if (@($policies | Where-Object ExecutionPolicy -ne Undefined).Count) "
            "{ 'CONFIGURED' } else { 'DEFAULT' }",
        ],
        workspace=workspace,
        label="powershell-policy",
        timeout=30,
    ).strip()
    if policy == b"DEFAULT":
        return command + ["-ExecutionPolicy", "RemoteSigned"]
    if policy == b"CONFIGURED":
        return command
    raise ReleaseValidationError("Windows preparation could not determine PowerShell policy")


def prepare(
    *,
    repository: Path,
    archive: Path,
    expected_sha256: str,
    core_commit: str,
    output: Path,
    installation_owner: str = "direct",
    revision: int = 1,
    architecture: str = "x86_64",
) -> dict:
    files, record = capture_inputs(
        archive,
        expected_sha256,
        core_commit,
        installation_owner=installation_owner,
        revision=revision,
        architecture=architecture,
    )
    selection = native_selection(repository, architecture)
    for name, claim in selection["entries"].items():
        if hashlib.sha256(files["native/" + name]).hexdigest() != claim["sha256"]:
            raise ReleaseValidationError("Hosted launcher differs from its selected signed input")
    tree.write_tree(output, {})
    inputs = output / "inputs"
    tree.write_tree(inputs, files)
    verify = repository / "tools/web_shell/windows/pipeline/verify_native.ps1"
    commands.run_step(
        [
            *_verifier_command(output),
            "-File",
            str(verify),
            "-Directory",
            str(inputs / "native"),
            "-SignerSha256",
            selection["signer_sha256"],
        ],
        workspace=output,
        label="native-signatures",
        timeout=60,
    )
    prepared = output / "application"
    runtime_record = application_runtime.prepare_runtime(
        python_archive=inputs / "python.zip",
        wheelhouse=inputs / "wheels",
        dependency_lock=inputs / "pylock.toml",
        starter_archive=inputs / "windows-starter.zip",
        expected_starter_sha256=record["starter_sha256"],
        launchers={
            name: (inputs / "native" / name, selection["entries"][name]["sha256"])
            for name in ("Branespace.exe", "BranespaceService.exe")
        },
        workspace=output / "runtime-build",
        output=prepared,
        architecture=architecture,
    )
    print("NATIVE_RUNTIME_AND_RELOCATION_VERIFIED", flush=True)
    records = output / "records"
    tree.write_tree(records, {})
    commands.run_step(
        [
            str(prepared / "runtime/python.exe"),
            "-I",
            "-B",
            str(repository / "tools/web_shell/artifact/desktop_release_inputs.py"),
            "--runtime",
            str(prepared / "runtime"),
            "--core-wheel",
            str(inputs / "wheels" / record["core_wheel"]),
            "--dependency-lock",
            str(inputs / "pylock.toml"),
            "--core-commit",
            core_commit,
            "--output",
            str(records / "desktop-inputs.json"),
        ],
        workspace=output,
        label="desktop-inputs",
        timeout=30,
    )
    contents = tree.read_tree(prepared)
    application_bundle.validate_prepared_contents(contents, architecture=architecture)
    packaged = write_archive(contents, output / "prepared-runtime.zip")
    report = {
        "qualified": False,
        **build_selection(installation_owner, revision, architecture),
        "passed": True,
        "instance_created": False,
        "core_commit": core_commit,
        "plugins_commit": record["plugins_commit"],
        "packages": len(runtime_record["packages"]),
        "new_signatures": 0,
        "prepared_archive": packaged,
        "desktop_inputs_sha256": digest(records / "desktop-inputs.json"),
    }
    with (output / "result.json").open("x") as sink:
        json.dump(report, sink, indent=2)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-owner", choices=("direct", "chocolatey"), required=True)
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    for name in ("repository", "archive", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("expected-sha256", "core-commit"):
        parser.add_argument("--" + name, required=True)
    if sys.platform != "win32":
        parser.error("Native Windows preparation is required")
    result = prepare(**vars(parser.parse_args()))
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as sink:
            sink.write("sha256=" + result["prepared_archive"]["sha256"] + "\n")
            sink.write("desktop_inputs_sha256=" + result["desktop_inputs_sha256"] + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
