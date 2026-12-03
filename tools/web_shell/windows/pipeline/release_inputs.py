"""Join exact native Core observations with a completed disposable Shell build."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import zipfile
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import validate_desktop_release_inputs
from branespace.app.runtime.web_shell.runtime_support import (
    RuntimeHost,
    require_supported_host,
    validate_profile,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.artifact.web_shell_artifact import ArtifactSpec, build_artifact
from tools.web_shell.artifact.web_shell_build_receipt import COMMANDS
from tools.web_shell.distribution.web_shell_compatibility import (
    canonical_integration_contract_bytes,
    create_web_shell_compatibility_record_bytes,
)
from tools.web_shell.windows.pipeline import production_target
from tools.web_shell.windows.pipeline.inputs import HERE, build_selection, digest
from tools.web_shell.windows.pipeline.native import capture_inputs
from tools.web_shell.windows.preparation.starter import INVENTORY, read_starter_bytes


def capture(
    shell_output: Path,
    desktop_inputs: Path,
    desktop_inputs_sha256: str,
    source_archive: Path,
    source_sha256: str,
    core_commit: str,
    installation_owner: str = "direct",
    revision: int = 1,
    *,
    architecture: str = "x86_64",
    production: dict | None = None,
) -> tuple[dict, bytes, dict, bytes]:
    """Reject crossed jobs before constructing any candidate output."""
    build = json.loads((shell_output / "result.json").read_bytes())
    raw = desktop_inputs.read_bytes()
    core = json.loads(raw)
    validate_desktop_release_inputs(core)
    if (
        hashlib.sha256(raw).hexdigest() != desktop_inputs_sha256
        or build["qualified"] is not False
        or build["passed"] is not True
        or build["release_published"] is not False
        or build["source_commit"] != core_commit
        or core["source_pins"]["core"]["commit"] != core_commit
        or digest(shell_output / "disposable-build-receipt.json") != build["receipt_sha256"]
    ):
        raise ReleaseValidationError("Shell and native job inputs differ from their selections")
    files, record = capture_inputs(
        source_archive,
        source_sha256,
        core_commit,
        installation_owner=installation_owner,
        revision=revision,
        architecture=architecture,
    )
    wheel = files["wheels/" + record["core_wheel"]]
    if production is not None:
        starter, _ = read_starter_bytes(files["windows-starter.zip"], record["starter_sha256"])
        production_target.verify_binding(production, record, core, starter[INVENTORY])
    if any(
        core["artifacts"][name]["sha256"] != "sha256:" + hashlib.sha256(value).hexdigest()
        for name, value in (("core_wheel", wheel), ("dependency_lock", files["pylock.toml"]))
    ):
        raise ReleaseValidationError("Native runtime differs from the captured source inputs")
    return build, raw, core, wheel


def prepare(
    *,
    shell_output: Path,
    desktop_inputs: Path,
    desktop_inputs_sha256: str,
    source_archive: Path,
    source_sha256: str,
    core_commit: str,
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
    if architecture == "arm64" and selected_target is None:
        raise ReleaseValidationError(
            "Native ARM64 release inputs require their own observed target"
        )
    if selected_target is not None and selected_target["profile"]["architecture"] != architecture:
        raise ReleaseValidationError("Selected Windows build and release architectures differ")
    build, raw, core, wheel = capture(
        shell_output,
        desktop_inputs,
        desktop_inputs_sha256,
        source_archive,
        source_sha256,
        core_commit,
        installation_owner,
        revision,
        production=selected_target,
        architecture=architecture,
    )
    target = selected_target or json.loads((HERE / "rnd-target.json").read_bytes())
    if target["qualified"] is not False or (
        selected_target is None and target["distribution"]["channel"] != "staging"
    ):
        raise ReleaseValidationError(
            "Production release binding requires its own explicitly selected target"
        )
    profile = validate_profile(target["profile"])
    browser = target["browser_observation"]["identity"]
    host = core["observed_host"]
    observed = dict(host)
    observed["os_version"] = observed.pop("operating_system_version")
    require_supported_host(profile, RuntimeHost(**observed))
    output.mkdir(mode=0o700)
    release = output / "release"
    release.mkdir(mode=0o700)
    archive = release / "shell.tar.gz"
    identity = build_artifact(
        ArtifactSpec(
            output=archive,
            dist_root=Path(build["dist"]),
            dependency_sbom=None,
            artifact_version=core["release"]["version"],
            build_command=tuple(COMMANDS[-1]["argv"]),
            node={
                "implementation": "node",
                "version": build["node"]["version"],
                "platform": build["build_target"]["platform"],
                "architecture": build["build_target"]["architecture"],
            },
            npm={"implementation": "npm", "version": build["npm"]["version"]},
            server_runtime={
                "implementation": "cpython",
                "version": host["python_version"],
                "platform": "win32",
                "architecture": profile["architecture"],
            },
            operating_systems=(
                {
                    "name": "windows",
                    "version": host["operating_system_version"],
                    "architecture": profile["architecture"],
                },
            ),
            browsers=(browser,),
            legal_files={
                name: None
                for name in ("license", "copyright", "licensing", "notice", "third_party_notices")
            },
            license_texts_root=None,
            dependency_legal_bundle=Path(build["legal"]),
            dependency_node_modules=Path(build["node_modules"]),
            qualified_build_receipt=shell_output / "disposable-build-receipt.json",
            dependency_npm_cache=Path(build["npm_cache"]),
            strict_public=True,
            support_profile=profile,
        ),
        _source_repository_root=Path(build["source"]),
    )
    contract = canonical_integration_contract_bytes(core["release"]["version"])
    record = create_web_shell_compatibility_record_bytes(
        compatibility_lock_bytes=raw,
        shell_archive_bytes=archive.read_bytes(),
        integration_contract_bytes=contract,
        browser_runtime_coordinates={"identity": browser},
        dependency_npm_cache=Path(build["npm_cache"]),
        dependency_node_modules=Path(build["node_modules"]),
        support_profile=profile,
    )
    for name, value in {
        "compatibility-lock.json": raw,
        "shell-compatibility.json": record,
        "integration-contract.md": contract,
        "core.whl": wheel,
    }.items():
        (release / name).write_bytes(value)
    packaged = output / "release-inputs.zip"
    with zipfile.ZipFile(packaged, "x", compression=zipfile.ZIP_STORED) as bundle:
        for path in sorted(release.iterdir()):
            bundle.write(path, path.name)
    result = {
        "qualified": False,
        **build_selection(installation_owner, revision, architecture),
        "release_published": False,
        "source_commit": core_commit,
        "sha256": digest(packaged),
        "compatibility_sha256": "sha256:" + hashlib.sha256(record).hexdigest(),
        "shell_sha256": identity.artifact_sha256,
        "target_sha256": (production_target_sha256 or staging_target_sha256)
        if selected_target is not None
        else digest(HERE / "rnd-target.json"),
        "new_browser_rehearsal": False,
    }
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-owner", choices=("direct", "chocolatey"), required=True)
    parser.add_argument("--revision", type=int, required=True)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    parser.add_argument("--production-target-path", type=Path)
    parser.add_argument("--production-target-sha256")
    parser.add_argument("--staging-target-path", type=Path)
    parser.add_argument("--staging-target-sha256")
    for name in ("shell-output", "desktop-inputs", "source-archive", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("desktop-inputs-sha256", "source-sha256", "core-commit"):
        parser.add_argument("--" + name, required=True)
    result = prepare(**vars(parser.parse_args()))
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as sink:
            for key in ("sha256", "compatibility_sha256"):
                sink.write(key + "=" + result[key] + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
