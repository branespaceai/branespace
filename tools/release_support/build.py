"""Deterministic artifact construction and repeated-build proof."""

from __future__ import annotations

import gzip
import os
import shutil
import sys
import tarfile
import tempfile
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as installed_version
from pathlib import Path

from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.publication import (
    fsync_directory_tree,
    publish_directory_no_replace,
)
from tools.release_foundation.trusted_tools import sanitized_release_environment
from tools.release_support.archives import (
    release_source_payloads,
    release_source_payloads_from_git,
    sha256_file,
    stage_release_source,
    validate_checksums,
    validate_raw_sdist,
    validate_sdist,
    validate_wheel,
    write_checksums,
)
from tools.release_support.environment import QualifiedDevEnvironment, qualified_dev_environment
from tools.release_support.identity import (
    REPOSITORY_ROOT,
    SOURCE_DATE_EPOCH,
    BuildProfile,
    ReleaseArtifacts,
    ReleaseValidationError,
)
from tools.release_support.inputs import validate_release_inputs

_BUILD_MODULE_BOOTSTRAP = (
    "import os,runpy,sys;"
    "os.umask(0o022);"
    "sys.argv=['build',*sys.argv[1:]];"
    "runpy.run_module('build',run_name='__main__')"
)


def build_release_artifacts(
    output_directory: Path,
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dependency_wheelhouse: Path,
) -> ReleaseArtifacts:
    """Build validated wheel/sdist artifacts into a new output directory."""
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    output_directory = _qualified_output_directory(output_directory)
    source_payloads = release_source_payloads_from_git(runtime_pin)
    with qualified_dev_environment(dependency_wheelhouse) as qualified:
        return _build_artifacts(
            output_directory,
            source_payloads=source_payloads,
            qualified=qualified,
            before_publish=lambda: _require_qualified_inputs_current(
                runtime_pin=runtime_pin,
                build_profile=build_profile,
                qualified=qualified,
            ),
        )


def _qualified_output_directory(path: Path) -> Path:
    expanded = path.expanduser()
    if expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError("qualified artifact output has an unsafe name")
    try:
        output = expanded.resolve(strict=False)
        repository = REPOSITORY_ROOT.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("qualified artifact output is unavailable") from exc
    if output == repository or repository in output.parents:
        raise ReleaseValidationError(
            "qualified artifact output must be outside the runtime repository"
        )
    return output


def build_regression_artifacts(output_directory: Path) -> ReleaseArtifacts:
    """Build artifacts without making qualified host or Git-state claims."""
    return _build_artifacts(
        output_directory,
        source_payloads=release_source_payloads(),
    )


def _build_artifacts(
    output_directory: Path,
    *,
    source_payloads: Mapping[str, bytes],
    qualified: QualifiedDevEnvironment | None = None,
    before_publish: Callable[[], None] | None = None,
) -> ReleaseArtifacts:
    if qualified is None:
        _validate_build_environment()
    else:
        qualified.require_current()
    output_directory = output_directory.resolve()
    if output_directory.exists():
        raise ReleaseValidationError(f"release output already exists: {output_directory}")
    output_directory.parent.mkdir(parents=True, exist_ok=True)
    staging_output = Path(
        tempfile.mkdtemp(prefix=".branespace-release-", dir=output_directory.parent)
    )
    try:
        with tempfile.TemporaryDirectory(prefix="branespace-release-build-") as temporary:
            temporary_root = Path(temporary)
            first = _build_artifact_set(
                temporary_root / "first",
                source_payloads=source_payloads,
                qualified=qualified,
            )
            second = _build_artifact_set(
                temporary_root / "second",
                source_payloads=source_payloads,
                qualified=qualified,
            )
            _require_reproducible_artifacts(first, second)
            wheel, sdist = first
            final_wheel = staging_output / wheel.name
            final_sdist = staging_output / sdist.name
            shutil.copy2(wheel, final_wheel)
            shutil.copy2(sdist, final_sdist)
            checksums = staging_output / "SHA256SUMS"
            write_checksums(checksums, (final_sdist, final_wheel))
            for published_file in (final_wheel, final_sdist, checksums):
                os.chmod(published_file, 0o600)
        if before_publish is not None:
            before_publish()
        fsync_directory_tree(staging_output)
        staged = ReleaseArtifacts(
            directory=staging_output,
            wheel=final_wheel,
            sdist=final_sdist,
            checksums=checksums,
        )
        _validate_artifact_output(staged, source_payloads=source_payloads)
        publish_directory_no_replace(staging_output, output_directory)
    except BaseException:
        shutil.rmtree(staging_output, ignore_errors=True)
        raise
    published = ReleaseArtifacts(
        directory=output_directory,
        wheel=output_directory / final_wheel.name,
        sdist=output_directory / final_sdist.name,
        checksums=output_directory / checksums.name,
    )
    try:
        _validate_artifact_output(published, source_payloads=source_payloads)
        if before_publish is not None:
            before_publish()
    except ReleaseValidationError as exc:
        raise ReleaseValidationError(
            "release artifacts were published, but final qualification failed; "
            "preserve the output and treat it as unqualified"
        ) from exc
    return published


def _validate_artifact_output(
    artifacts: ReleaseArtifacts,
    *,
    source_payloads: Mapping[str, bytes] | None,
) -> None:
    validate_wheel(artifacts.wheel, source_payloads=source_payloads)
    validate_sdist(artifacts.sdist, source_payloads=source_payloads)
    validate_checksums(artifacts)


def _validate_build_environment() -> None:
    for distribution, expected in ("build", "1.5.0"), ("setuptools", "83.0.0"):
        try:
            found = installed_version(distribution)
        except PackageNotFoundError as exc:
            raise ReleaseValidationError(
                f"release build requires {distribution}=={expected}; install the dev lock"
            ) from exc
        if found != expected:
            raise ReleaseValidationError(
                f"release build requires {distribution}=={expected}; found {found}"
            )


def _build_artifact_set(
    work_root: Path,
    *,
    source_payloads: Mapping[str, bytes],
    qualified: QualifiedDevEnvironment | None = None,
) -> tuple[Path, Path]:
    source_root = work_root / "source"
    built_root = work_root / "artifacts"
    work_root.mkdir()
    stage_release_source(source_root, source_payloads=source_payloads)
    built_root.mkdir()
    if qualified is not None:
        qualified.require_current()
    python = Path(sys.executable) if qualified is None else qualified.python
    isolation = ("-B",) if qualified is None else ("-I", "-B")
    run_command(
        (
            str(python),
            *isolation,
            "-c",
            _BUILD_MODULE_BOOTSTRAP,
            "--no-isolation",
            "--outdir",
            str(built_root),
            str(source_root),
        ),
        cwd=work_root,
        environment=_reproducible_build_environment(
            None if qualified is None else qualified.environment
        ),
    )
    if qualified is not None:
        qualified.require_current()
    return _select_and_validate_artifacts(
        built_root,
        source_payloads=source_payloads,
    )


def _reproducible_build_environment(
    base: Mapping[str, str] | None = None,
) -> dict[str, str]:
    environment = dict(sanitized_release_environment() if base is None else base)
    environment["SOURCE_DATE_EPOCH"] = str(SOURCE_DATE_EPOCH)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _require_qualified_inputs_current(
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    qualified: QualifiedDevEnvironment,
) -> None:
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    qualified.require_current()


def _select_and_validate_artifacts(
    directory: Path,
    *,
    source_payloads: Mapping[str, bytes],
) -> tuple[Path, Path]:
    artifacts = tuple(sorted(directory.iterdir(), key=lambda item: item.name))
    if any(path.is_symlink() or not path.is_file() for path in artifacts):
        raise ReleaseValidationError("builder emitted a non-regular artifact")
    wheels = tuple(path for path in artifacts if path.suffix == ".whl")
    sdists = tuple(path for path in artifacts if path.name.endswith(".tar.gz"))
    if len(artifacts) != 2 or len(wheels) != 1 or len(sdists) != 1:
        raise ReleaseValidationError(f"builder must emit one wheel and one sdist: {artifacts}")
    validate_wheel(wheels[0], source_payloads=source_payloads)
    validate_raw_sdist(sdists[0], source_payloads=source_payloads)
    _normalize_sdist(sdists[0])
    validate_sdist(sdists[0], source_payloads=source_payloads)
    return wheels[0], sdists[0]


def _normalize_sdist(path: Path) -> None:
    """Rewrite one validated sdist with deterministic tar and gzip metadata."""
    temporary = path.with_name(f".{path.name}.normalized")
    if temporary.exists():
        raise ReleaseValidationError(f"sdist normalization target already exists: {temporary}")
    try:
        with (
            tarfile.open(path, mode="r:gz") as source,
            temporary.open("xb") as raw_output,
            gzip.GzipFile(
                filename="",
                mode="wb",
                compresslevel=9,
                fileobj=raw_output,
                mtime=SOURCE_DATE_EPOCH,
            ) as compressed_output,
            tarfile.open(
                fileobj=compressed_output,
                mode="w",
                format=tarfile.PAX_FORMAT,
            ) as destination,
        ):
            members = sorted(source.getmembers(), key=lambda member: member.name)
            for member in members:
                normalized = tarfile.TarInfo(member.name)
                normalized.mtime = SOURCE_DATE_EPOCH
                normalized.uid = 0
                normalized.gid = 0
                normalized.uname = ""
                normalized.gname = ""
                if member.isdir():
                    normalized.type = tarfile.DIRTYPE
                    normalized.mode = 0o755
                    normalized.size = 0
                    destination.addfile(normalized)
                    continue
                if not member.isfile():
                    raise ReleaseValidationError(f"sdist contains an unsafe member: {member.name}")
                normalized.type = tarfile.REGTYPE
                normalized.mode = 0o644
                normalized.size = member.size
                contents = source.extractfile(member)
                if contents is None:
                    raise ReleaseValidationError(f"cannot read sdist member: {member.name}")
                with contents:
                    destination.addfile(normalized, contents)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _require_reproducible_artifacts(
    first: tuple[Path, Path],
    second: tuple[Path, Path],
) -> None:
    first_by_name = {path.name: path for path in first}
    second_by_name = {path.name: path for path in second}
    if set(first_by_name) != set(second_by_name):
        raise ReleaseValidationError("repeated builds emitted different artifact names")
    mismatches = tuple(
        name
        for name in sorted(first_by_name)
        if sha256_file(first_by_name[name]) != sha256_file(second_by_name[name])
    )
    if mismatches:
        raise ReleaseValidationError(
            f"repeated builds were not byte-for-byte reproducible: {mismatches}"
        )


def run_command(
    command: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str] | None = None,
    child_umask: int | None = None,
    timeout_seconds: int = 3600,
    stream_output: bool = False,
) -> str:
    completed = run_captured_process_result(
        command,
        cwd=cwd,
        environment=(sanitized_release_environment() if environment is None else environment),
        timeout_seconds=timeout_seconds,
        label="release build command",
        maximum_stdout_bytes=8 * 1024 * 1024,
        maximum_stderr_bytes=8 * 1024 * 1024,
        child_umask=child_umask,
        forward_output=stream_output,
    )
    try:
        output = (completed.stdout + completed.stderr).decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("release build command returned non-UTF-8 output") from exc
    if output and not stream_output:
        if len(output) > 12_000:
            omitted = len(output) - 9_000
            output = (
                f"{output[:3_000]}\n... {omitted} build-output characters omitted ...\n"
                f"{output[-6_000:]}"
            )
        print(output, end="" if output.endswith("\n") else "\n")
    if completed.returncode != 0:
        rendered = " ".join(command)
        raise ReleaseValidationError(f"command failed with {completed.returncode}: {rendered}")
    return output
