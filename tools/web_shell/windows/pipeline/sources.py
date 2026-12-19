"""Prepare pinned Windows inputs on a POSIX source builder, without signing keys."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import _locked_coordinates
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_support.identity import SOURCE_DATE_EPOCH
from tools.web_shell.distribution.starter_plugins import PluginSource
from tools.web_shell.windows.arm64 import wheelhouse as arm_wheels
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.pipeline.inputs import (
    HERE,
    NUGET_INPUT,
    build_selection,
    digest,
    download,
    native_images,
)
from tools.web_shell.windows.preparation import python_input, starter, wheels


def command(arguments: list[str], *, cwd: Path, report: Path) -> None:
    with report.open("xb") as output:
        result = subprocess.run(
            arguments,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=120,
            check=False,
            env={**os.environ, "SOURCE_DATE_EPOCH": str(SOURCE_DATE_EPOCH)},
        )
    if result.returncode:
        raise ReleaseValidationError(f"Build command failed; inspect {report.name}")


def _starter_sources(
    repository: Path, core_commit: str, plugins: Path, plugins_commit: str
) -> tuple[PluginSource, ...]:
    return (
        PluginSource(repository, core_commit, "plugins"),
        PluginSource(plugins, plugins_commit, "."),
        PluginSource(plugins, plugins_commit, "agentic_computer_resource_local/plugins"),
    )


def _wheel_source(wheel: Path, version: str, tag: str | None) -> str:
    if tag is None:
        return wheel.as_uri()
    if not re.fullmatch(rf"v{re.escape(version)}(?:-hotfix\.[1-9][0-9]*)?", tag):
        raise ReleaseValidationError("Windows Core wheel release tag differs from its version")
    return f"https://github.com/branespaceai/branespace/releases/download/{tag}/{wheel.name}"


def prepare(
    *,
    repository: Path,
    core_commit: str,
    plugins: Path,
    plugins_commit: str,
    native_artifact: Path,
    output: Path,
    installation_owner: str = "direct",
    revision: int = 1,
    architecture: str = "x86_64",
    arm_dependency_lock: Path | None = None,
    arm_dependency_lock_sha256: str | None = None,
    arm_wheelhouse: Path | None = None,
    starter_sources: tuple[PluginSource, ...] | None = None,
    core_release_tag: str | None = None,
) -> dict:
    paired = type(installation_owner) is str and installation_owner == "both"
    owners = ("direct", "chocolatey") if paired else (installation_owner,)
    identity = {"core_commit": core_commit, "plugins_commit": plugins_commit}
    results = {
        owner: {"qualified": False} | build_selection(owner, revision, architecture) | identity
        for owner in owners
    }
    python = python_input.python_target(architecture)
    lock_raw = (HERE / "dependencies.toml").read_bytes()
    arm_inputs = (arm_dependency_lock, arm_dependency_lock_sha256, arm_wheelhouse)
    if architecture == "arm64":
        if any(value is None for value in arm_inputs):
            raise ReleaseValidationError(
                "Select all original ARM64 wheels and their complete pinned lock"
            )
        lock_raw = arm_wheels.selected_lock(
            arm_dependency_lock, arm_dependency_lock_sha256, lock_raw
        )
    elif any(value is not None for value in arm_inputs):
        raise ReleaseValidationError(
            "Alternate Windows inputs apply only to the native ARM64 target"
        )
    with ThreadPoolExecutor(max_workers=4) as pool:

        def verify(suffix: str = "") -> None:
            label = "starter build source" + suffix
            other = pool.submit(verify_exact_pinned_worktree, plugins, plugins_commit, label)
            verify_exact_pinned_worktree(repository, core_commit, "Core build source" + suffix)
            other.result()

        verify()
        images = native_images(repository, native_artifact, architecture)
        payload = output / "inputs"
        wheelhouse = payload / "wheels"
        core_source = output / "core-source"
        for path in (output, payload, wheelhouse, core_source):
            path.mkdir(mode=0o700)
        if starter_sources is None:
            starter_sources = _starter_sources(repository, core_commit, plugins, plugins_commit)
        starter_task = pool.submit(starter.capture_starter, starter_sources, output / "starter")
        archive = output / "core-source.tar"
        command(
            ["git", "archive", "--format=tar", "--output", str(archive), core_commit],
            cwd=repository,
            report=output / "capture.log",
        )
        with tarfile.open(archive) as bundle:
            if any(not (member.isfile() or member.isdir()) for member in bundle.getmembers()):
                raise ReleaseValidationError("Core source contains an unsupported Git entry")
            bundle.extractall(core_source, filter="data")
        build = [sys.executable, "-I", "-B", "-m", "pip", "--isolated", "wheel"]
        build += ["--no-deps", "--no-build-isolation", "--no-index"]
        build += ["--wheel-dir", str(wheelhouse), "."]
        command(build, cwd=core_source, report=output / "core-wheel.log")
        core_wheels = list(wheelhouse.glob("*.whl"))
        if len(core_wheels) != 1 or not core_wheels[0].name.startswith("branespace-"):
            raise ReleaseValidationError("Core build did not produce one wheel")
        core = core_wheels[0]
        version = core.name.split("-")[1]
        print("EXACT_CORE_WHEEL_BUILT", flush=True)
        captured = starter_task.result()
        starter_zip = "windows-starter.zip"
        (payload / starter_zip).write_bytes((output / "starter" / starter_zip).read_bytes())
        print("EXACT_STARTER_SOURCES_CAPTURED", flush=True)
        lock = (
            lock_raw
            + (
                f'\n[[packages]]\nname = "branespace"\nversion = {json.dumps(version)}\n'
                f"[[packages.wheels]]\nname = {json.dumps(core.name)}\n"
                f"url = {json.dumps(_wheel_source(core, version, core_release_tag))}\n"
                f'[packages.wheels.hashes]\nsha256 = "{digest(core)}"\n'
            ).encode()
        )
        (payload / "pylock.toml").write_bytes(lock)
        coordinates = _locked_coordinates(lock, include_bundled_pip=False)
        pip = json.loads((HERE / "pip.json").read_bytes())["wheels"][0]
        downloads = []
        for name, (_, filename, sha, url) in coordinates.items():
            if name == "branespace":
                continue
            if arm_wheelhouse is None:
                downloads.append((url, sha, wheelhouse / filename))
            else:
                (wheelhouse / filename).write_bytes(
                    arm_wheels.capture_native_wheel(arm_wheelhouse / filename, sha)
                )
        downloads += [
            (pip["url"], pip["hashes"]["sha256"], wheelhouse / pip["name"]),
            (python.url, python.sha256, payload / "python.zip"),
        ]
        if "chocolatey" in owners:
            downloads.append((verifier.PACKAGE_URL, verifier.PACKAGE_SHA256, payload / NUGET_INPUT))
        futures = [pool.submit(download, *item) for item in downloads]
        for future in futures:
            future.result()
        wheels.capture_wheels(wheelhouse, lock)
        print("EXACT_PUBLIC_DEPENDENCIES_VERIFIED", flush=True)
        native = payload / "native"
        native.mkdir(mode=0o700)
        for name, raw in images.items():
            (native / name).write_bytes(raw)
        directories = {owner: output / owner if paired else output for owner in owners}
        files = {owner: {} for owner in owners}
        common = {"starter_sha256": captured["sha256"], "core_wheel": core.name}
        with ExitStack() as stack:
            archives = {}
            for owner, directory in directories.items():
                if paired:
                    directory.mkdir(mode=0o700)
                    (directory / "inputs").mkdir(mode=0o700)
                archives[owner] = stack.enter_context(
                    zipfile.ZipFile(directory / "windows-inputs.zip", "x")
                )
            for path in sorted(payload.rglob("*")):
                if not path.is_file():
                    continue
                name = path.relative_to(payload).as_posix()
                raw = read_regular_input(path, label="Windows build input")
                sha = hashlib.sha256(raw).hexdigest()
                for owner, archive in archives.items():
                    if name != NUGET_INPUT or owner == "chocolatey":
                        files[owner][name] = sha
                        archive.writestr(zipfile.ZipInfo(name), raw)
            if (
                "chocolatey" in owners
                and files["chocolatey"].get(NUGET_INPUT) != verifier.PACKAGE_SHA256
            ):
                raise ReleaseValidationError("Windows build lacks the fixed NuGet verifier")
            for owner, archive in archives.items():
                report = results[owner] | common | {"files": files[owner]}
                raw = (json.dumps(report, sort_keys=True) + "\n").encode()
                (directories[owner] / "inputs/inputs.json").write_bytes(raw)
                archive.writestr(zipfile.ZipInfo("inputs.json"), raw)
        verify(" after capture")
    for owner, directory in directories.items():
        sha = digest(directory / "windows-inputs.zip")
        results[owner].update(sha256=sha, files=len(files[owner]), new_signatures=0)
    for owner, directory in directories.items():
        (directory / "result.json").write_text(json.dumps(results[owner], indent=2) + "\n")
    return results if paired else results[installation_owner]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--installation-owner", choices=("direct", "chocolatey", "both"), required=True
    )
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--core-release-tag")
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    parser.add_argument("--arm-dependency-lock", type=Path)
    parser.add_argument("--arm-dependency-lock-sha256")
    parser.add_argument("--arm-wheelhouse", type=Path)
    parser.add_argument(
        "--plugin-source", nargs=3, action="append", metavar=("ROOT", "COMMIT", "CATALOG")
    )
    for name in ("repository", "plugins", "native-artifact", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("core-commit", "plugins-commit"):
        parser.add_argument("--" + name, required=True)
    args = vars(parser.parse_args())
    explicit = args.pop("plugin_source")
    if explicit is not None:
        args["starter_sources"] = tuple(
            PluginSource(Path(root), commit, catalog) for root, commit, catalog in explicit
        )
    result = prepare(**args)
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as sink:
            if args["installation_owner"] == "both":
                for owner, record in result.items():
                    sink.write(f"{owner}_sha256={record['sha256']}\n")
            else:
                sink.write("sha256=" + result["sha256"] + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
