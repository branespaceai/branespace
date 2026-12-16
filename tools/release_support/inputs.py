"""Qualified host, Git state, package metadata, and lock validation."""

from __future__ import annotations

import hashlib
import platform
import re
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from tools.release_foundation.process import run_captured_process_text
from tools.release_foundation.python_environment import require_isolated_release_interpreter
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.trusted_tools import sanitized_release_environment
from tools.release_support.identity import (
    CONSOLE_ENTRY_POINTS,
    CORE_LEGAL_SOURCE_FILES,
    CORE_OPTIONAL_REQUIREMENTS,
    CORE_VERSION,
    DEV_LOCK,
    DEV_LOCK_SHA256,
    DEV_LOCKED_VERSIONS,
    GIT_COMMIT_PATTERN,
    PLATFORM_WHEELS,
    QUALIFIED_MACHINE,
    QUALIFIED_PLATFORM,
    QUALIFIED_PYTHON,
    REPOSITORY_ROOT,
    SERVER_LOCK,
    SERVER_LOCK_SHA256,
    SERVER_LOCKED_VERSIONS,
    SHA256_PATTERN,
    VERSION_PATTERN,
    BuildProfile,
    ReleaseValidationError,
    load_source_version_literal,
)


def validate_release_inputs(
    *,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    check_host: bool = True,
    check_git: bool = True,
    runtime_pin: str | None = None,
) -> None:
    """Validate the RC package, host, clean runtime pin, and dependency locks."""
    if check_git:
        require_isolated_release_interpreter(context="qualified release tooling")
    if check_host:
        validate_qualified_host(build_profile=build_profile)
    if check_git:
        validate_release_git_state(runtime_pin)
    validate_project_metadata()
    validate_lock(
        SERVER_LOCK,
        expected_versions=SERVER_LOCKED_VERSIONS,
        expected_sha256=SERVER_LOCK_SHA256,
    )
    validate_lock(
        DEV_LOCK,
        expected_versions=DEV_LOCKED_VERSIONS,
        expected_sha256=DEV_LOCK_SHA256,
    )
    validate_qualified_dependency_coverage()


def validate_qualified_dependency_coverage() -> None:
    """A coherent package declaration cannot qualify missing or mismatched wheels."""
    # This runs before a wheel can be trusted, in the system interpreter with -I -S.
    numeric = r"[0-9]+(?:\.[0-9]+)*"
    declaration = re.compile(rf"([A-Za-z0-9][A-Za-z0-9_.-]*)(==|>=)({numeric})(?:,<({numeric}))?")

    def numeric_release(version: str) -> tuple[int, ...]:
        parts = [int(part) for part in version.split(".")]
        while len(parts) > 1 and parts[-1] == 0:
            parts.pop()
        return tuple(parts)

    for scope, versions in (("server", SERVER_LOCKED_VERSIONS), ("dev", DEV_LOCKED_VERSIONS)):
        inadmissible = []
        for value in CORE_OPTIONAL_REQUIREMENTS[scope]:
            match = declaration.fullmatch(value)
            if match is None:
                raise ReleaseValidationError(f"unsupported release dependency declaration: {value}")
            project, operator, lower, upper = match.groups()
            if (operator == "==") != (upper is None):
                raise ReleaseValidationError(f"unsupported release dependency declaration: {value}")
            name = re.sub(r"[-_.]+", "-", project).lower()
            found = versions.get(name)
            if found is None or re.fullmatch(numeric, found) is None:
                inadmissible.append(name)
                continue
            version = numeric_release(found)
            lower_bound = numeric_release(lower)
            covered = (
                version == lower_bound
                if upper is None
                else lower_bound <= version < numeric_release(upper)
            )
            if not covered:
                inadmissible.append(name)
        if inadmissible:
            raise ReleaseValidationError(
                f"{scope} dependencies are not covered by the frozen qualified lock: "
                + ", ".join(sorted(inadmissible))
            )


def validate_qualified_host(*, build_profile: BuildProfile = BuildProfile.ORIGINAL) -> None:
    _validate_target_host(context="release tooling")
    if platform.python_implementation() != "CPython":
        raise ReleaseValidationError("release tooling requires CPython")
    if build_profile is BuildProfile.HOTFIX_5 and CORE_VERSION != "0.1.0":
        raise ReleaseValidationError("the Hotfix 5 build profile is specific to Core 0.1.0")
    found_version = platform.mac_ver()[0]
    found_build = _macos_build_version()
    expected_version, expected_build = build_profile.macos
    if (found_version, found_build) != (expected_version, expected_build):
        raise ReleaseValidationError(
            "release tooling requires qualified macOS "
            f"{expected_version} build {expected_build}; "
            f"found macOS {found_version or 'unknown'} build {found_build}"
        )


def validate_regression_host() -> None:
    """Validate build compatibility without claiming release qualification."""
    _validate_target_host(context="artifact regression")


def _validate_target_host(*, context: str) -> None:
    found = (sys.platform, platform.machine(), sys.version_info[:3])
    expected = (QUALIFIED_PLATFORM, QUALIFIED_MACHINE, QUALIFIED_PYTHON)
    if found != expected:
        raise ReleaseValidationError(
            f"{context} requires "
            f"{expected[0]}/{expected[1]}/CPython "
            f"{expected[2][0]}.{expected[2][1]}.{expected[2][2]}; "
            f"found {found[0]}/{found[1]}/CPython "
            f"{found[2][0]}.{found[2][1]}.{found[2][2]}"
        )


def validate_regression_inputs() -> None:
    """Validate an unqualified target-compatible CI regression environment."""
    validate_regression_host()
    validate_release_inputs(check_host=False, check_git=False)


def validate_release_git_state(runtime_pin: str | None) -> None:
    if not isinstance(runtime_pin, str) or GIT_COMMIT_PATTERN.fullmatch(runtime_pin) is None:
        raise ReleaseValidationError(
            "qualified release commands require an explicit lowercase 40-hex Core runtime pin"
        )
    found_root = verify_exact_pinned_worktree(
        REPOSITORY_ROOT,
        runtime_pin,
        "Core runtime",
    )
    if found_root != REPOSITORY_ROOT.resolve():
        raise ReleaseValidationError("release tooling is not running from the Core repository")


def validate_project_metadata() -> None:
    pyproject_path = REPOSITORY_ROOT / "pyproject.toml"
    try:
        pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ReleaseValidationError(f"cannot load {pyproject_path}: {exc}") from exc
    project = _required_mapping(pyproject, "project", context="pyproject")
    if project.get("name") != "branespace":
        raise ReleaseValidationError("project name must be branespace")
    if project.get("dynamic") != ["version"] or "version" in project:
        raise ReleaseValidationError("project version must be dynamic and have one source")
    if project.get("requires-python") != ">=3.14,<3.15":
        raise ReleaseValidationError("release requires-python must remain >=3.14,<3.15")
    if project.get("dependencies") != []:
        raise ReleaseValidationError("Branespace Core must remain dependency-free")
    if project.get("license") != "AGPL-3.0-only" or project.get("license-files") != list(
        CORE_LEGAL_SOURCE_FILES
    ):
        raise ReleaseValidationError(
            "project legal metadata differs from the owner-approved declarations"
        )
    if project.get("scripts") != CONSOLE_ENTRY_POINTS:
        raise ReleaseValidationError(
            "project console entry points do not match the release contract"
        )
    optional = _required_mapping(project, "optional-dependencies", context="project")
    if set(optional) != set(CORE_OPTIONAL_REQUIREMENTS) or any(
        optional.get(extra) != list(requirements)
        for extra, requirements in CORE_OPTIONAL_REQUIREMENTS.items()
    ):
        raise ReleaseValidationError(
            "project optional-dependency metadata differs from the release declarations"
        )
    setuptools = _required_mapping(
        _required_mapping(pyproject, "tool", context="pyproject"),
        "setuptools",
        context="tool",
    )
    version_path = (
        setuptools.get("dynamic", {}).get("version") if isinstance(setuptools, dict) else None
    )
    if version_path != {"attr": "branespace.release_identity.__version__"}:
        raise ReleaseValidationError("setuptools must read branespace.release_identity.__version__")
    if _source_version() != CORE_VERSION:
        raise ReleaseValidationError("source version does not match the release-tool version")


def validate_lock(
    path: Path,
    *,
    expected_versions: Mapping[str, str],
    expected_sha256: str | None = None,
) -> None:
    if path.is_symlink() or not path.is_file():
        raise ReleaseValidationError(f"lock must be a regular non-symlink file: {path}")
    if expected_sha256 is not None and _sha256(path) != expected_sha256:
        raise ReleaseValidationError(f"{path.name} does not match its frozen release digest")
    try:
        lock = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ReleaseValidationError(f"cannot load {path}: {exc}") from exc
    if set(lock) != {"lock-version", "created-by", "packages"}:
        raise ReleaseValidationError(f"unexpected top-level fields in {path.name}")
    if lock["lock-version"] != "1.0" or lock["created-by"] != "pip":
        raise ReleaseValidationError(f"unsupported PEP 751 producer in {path.name}")
    packages = lock["packages"]
    if not isinstance(packages, list):
        raise ReleaseValidationError(f"packages must be an array in {path.name}")
    found_versions: dict[str, str] = {}
    for package in packages:
        if not isinstance(package, dict) or set(package) != {"name", "version", "wheels"}:
            raise ReleaseValidationError(f"invalid package entry in {path.name}")
        name = _canonical_package_name(package["name"])
        version = package["version"]
        if name in found_versions or not isinstance(version, str) or not version:
            raise ReleaseValidationError(f"invalid or duplicate package {name!r} in {path.name}")
        found_versions[name] = version
        wheels = package["wheels"]
        if not isinstance(wheels, list) or len(wheels) != 1:
            raise ReleaseValidationError(f"{name} must have exactly one qualified wheel")
        _validate_locked_wheel(name=name, wheel=wheels[0], lock_name=path.name)
    if found_versions != dict(expected_versions):
        raise ReleaseValidationError(
            f"{path.name} package versions differ from the qualified set: {found_versions}"
        )


def _validate_locked_wheel(*, name: str, wheel: object, lock_name: str) -> None:
    if not isinstance(wheel, dict) or set(wheel) != {"name", "url", "hashes"}:
        raise ReleaseValidationError(f"invalid {name} wheel entry in {lock_name}")
    wheel_name = wheel["name"]
    url = wheel["url"]
    hashes = wheel["hashes"]
    if not isinstance(wheel_name, str) or not wheel_name.endswith(".whl"):
        raise ReleaseValidationError(f"invalid {name} wheel filename in {lock_name}")
    if not isinstance(url, str):
        raise ReleaseValidationError(f"invalid {name} wheel URL in {lock_name}")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "files.pythonhosted.org"
        or PurePosixPath(parsed.path).name != wheel_name
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ReleaseValidationError(f"untrusted {name} wheel URL in {lock_name}")
    if not isinstance(hashes, dict) or set(hashes) != {"sha256"}:
        raise ReleaseValidationError(f"{name} wheel must have exactly one SHA-256 hash")
    digest = hashes["sha256"]
    if not isinstance(digest, str) or SHA256_PATTERN.fullmatch(digest) is None:
        raise ReleaseValidationError(f"invalid {name} wheel hash in {lock_name}")
    expected_platform = PLATFORM_WHEELS.get(name)
    if expected_platform is not None and expected_platform not in wheel_name:
        raise ReleaseValidationError(f"{name} wheel does not target {expected_platform}")
    if expected_platform is None and "-none-any.whl" not in wheel_name:
        raise ReleaseValidationError(f"unexpected platform-specific wheel for {name}")


def _source_version() -> str:
    try:
        version = load_source_version_literal()
    except RuntimeError as exc:
        raise ReleaseValidationError(f"cannot load source version: {exc}") from exc
    if VERSION_PATTERN.fullmatch(version) is None:
        raise ReleaseValidationError(f"invalid source version: {version!r}")
    return version


def _required_mapping(
    value: Mapping[str, object],
    key: str,
    *,
    context: str,
) -> dict[str, object]:
    found = value.get(key)
    if not isinstance(found, dict):
        raise ReleaseValidationError(f"{context}.{key} must be a table")
    return found


def _canonical_package_name(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ReleaseValidationError(f"invalid package name: {value!r}")
    canonical = re.sub(r"[-_.]+", "-", value).lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", canonical):
        raise ReleaseValidationError(f"invalid package name: {value!r}")
    return canonical


def _macos_build_version() -> str:
    build = run_captured_process_text(
        ("/usr/bin/sw_vers", "-buildVersion"),
        cwd=REPOSITORY_ROOT,
        environment=sanitized_release_environment(),
        timeout_seconds=10,
        label="macOS build inspection",
        maximum_bytes=1024,
    )
    if not build or "\n" in build or "\r" in build:
        raise ReleaseValidationError("cannot inspect the macOS build")
    return build


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
