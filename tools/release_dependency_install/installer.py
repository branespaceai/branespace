"""Authoritative hash-authenticated, network-isolated release installers."""

from __future__ import annotations

import hashlib
import os
import stat
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from tools.compatibility.compatibility_lock import validate_compatibility_lock_bytes
from tools.compatibility.compatibility_primitives import CompatibilityLockError
from tools.release_dependency_install.artifacts import (
    CoreArtifactSnapshot,
    inspect_core_artifacts,
    validate_core_artifacts_current,
)
from tools.release_dependency_install.environment import (
    FreshEnvironment,
    inspect_fresh_environment,
    install_environment_variables,
    private_install_home,
    validate_installed_environment,
)
from tools.release_dependency_install.workspace import (
    canonicalize_core_receipt,
    publish_canonical_launchers,
    staged_wheelhouse,
)
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.python_environment import (
    QUALIFIED_PIP_VERSION,
    LockedWheel,
    LockedWheelhouseSnapshot,
    inspect_locked_wheelhouse,
    require_isolated_release_interpreter,
    validate_locked_wheelhouse_current,
)
from tools.release_support.identity import (
    CORE_VERSION,
    DEV_LOCK,
    DEV_LOCKED_VERSIONS,
    REPOSITORY_ROOT,
    SERVER_LOCK,
    SERVER_LOCKED_VERSIONS,
    BuildProfile,
)
from tools.release_support.inputs import validate_release_inputs

_INSTALL_TIMEOUT_SECONDS = 600
_MAX_PROCESS_OUTPUT_BYTES = 1024 * 1024
_PIP_BOOTSTRAP = (
    "import runpy,sys;"
    "wheel,prefix,launcher=sys.argv[1:4];"
    "del sys.argv[1:4];"
    "valid=(sys.flags.isolated,sys.flags.no_site,sys.flags.no_user_site,"
    "sys.flags.dont_write_bytecode)==(1,1,1,1) and sys.prefix==prefix and "
    "sys.executable==launcher and not any('site-packages' in value for value in sys.path);"
    "sys.exit(97) if not valid else None;"
    "sys.path.insert(0,wheel);"
    "sys.argv[0]=wheel;"
    "runpy.run_module('pip',run_name='__main__',alter_sys=True)"
)


@dataclass(frozen=True, slots=True)
class _CompatibilitySnapshot:
    path: Path
    raw: bytes
    identity: tuple[int, ...]
    value: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class _InputCustody:
    runtime_pin: str
    dev_lock_bytes: bytes
    wheelhouse: LockedWheelhouseSnapshot
    build_profile: BuildProfile = BuildProfile.ORIGINAL
    compatibility: _CompatibilitySnapshot | None = None
    server_lock_bytes: bytes | None = None
    artifacts: CoreArtifactSnapshot | None = None


@dataclass(frozen=True, slots=True)
class _QualifiedEnvironmentPlan:
    environment: FreshEnvironment
    custody: _InputCustody
    dependency_wheels: Mapping[str, LockedWheel]
    expected_packages: Mapping[str, str]
    installed_wheels: Mapping[str, LockedWheel]
    core_archive: Path


@dataclass(frozen=True, slots=True)
class QualifiedExternalTestEnvironment:
    """Installed test Python plus exact site/input currentness custody."""

    python: Path
    _plan: _QualifiedEnvironmentPlan = field(repr=False)

    def require_current(self) -> None:
        _validate_external_test_plan_current(self._plan)


def install_dependencies(
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dependency_wheelhouse: Path,
    python: Path,
) -> Path:
    """Install the exact development lock and qualified pip into a fresh venv."""

    require_isolated_release_interpreter(context="dependency installation")
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    dev_lock_bytes = _read_runtime_lock(DEV_LOCK)
    wheelhouse = inspect_locked_wheelhouse(
        dependency_wheelhouse,
        dev_lock_bytes,
        include_bundled_pip=True,
    )
    environment = inspect_fresh_environment(python)
    _require_separate_paths(REPOSITORY_ROOT.resolve(), wheelhouse.root, environment.prefix)
    selected = {name: wheelhouse[name] for name in (*DEV_LOCKED_VERSIONS, "pip")}
    installed_wheels = _dependency_install_wheels(selected)
    expected = {**DEV_LOCKED_VERSIONS, "pip": QUALIFIED_PIP_VERSION}
    custody = _InputCustody(
        build_profile=build_profile,
        runtime_pin=runtime_pin,
        dev_lock_bytes=dev_lock_bytes,
        wheelhouse=wheelhouse,
    )
    return _install(
        environment,
        custody=custody,
        dependency_wheels=selected,
        core_archive=None,
        expected_packages=expected,
        installed_wheels=installed_wheels,
    )


def install_server_environment(
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    compatibility_lock: Path,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    python: Path,
) -> Path:
    """Install exact server dependencies, pip, and L-bound Core into a fresh venv."""

    require_isolated_release_interpreter(context="server environment installation")
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    dev_lock_bytes = _read_runtime_lock(DEV_LOCK)
    server_lock_bytes = _read_runtime_lock(SERVER_LOCK)
    wheelhouse = inspect_locked_wheelhouse(
        dependency_wheelhouse,
        dev_lock_bytes,
        include_bundled_pip=True,
    )
    compatibility = _capture_compatibility_lock(compatibility_lock)
    _validate_lock_authority(
        compatibility.value,
        build_profile=build_profile,
        runtime_pin=runtime_pin,
        dev_lock_bytes=dev_lock_bytes,
        server_lock_bytes=server_lock_bytes,
    )
    artifacts = inspect_core_artifacts(
        artifact_directory,
        runtime_pin=runtime_pin,
        compatibility_lock=compatibility.value,
    )
    environment = inspect_fresh_environment(python)
    _require_separate_paths(
        REPOSITORY_ROOT.resolve(),
        wheelhouse.root,
        compatibility.path,
        artifacts.root,
        environment.prefix,
    )
    selected = _server_wheels(
        wheelhouse,
        server_lock_bytes=server_lock_bytes,
    )
    installed_wheels = _dependency_install_wheels(selected)
    installed_wheels["branespace"] = LockedWheel(
        filename=artifacts.wheel.name,
        version=CORE_VERSION,
        sha256=hashlib.sha256(artifacts.wheel_bytes).hexdigest(),
        contents=artifacts.wheel_bytes,
        source_url=artifacts.wheel.as_uri(),
    )
    expected = {
        **SERVER_LOCKED_VERSIONS,
        "pip": QUALIFIED_PIP_VERSION,
        "branespace": CORE_VERSION,
    }
    custody = _InputCustody(
        build_profile=build_profile,
        runtime_pin=runtime_pin,
        dev_lock_bytes=dev_lock_bytes,
        wheelhouse=wheelhouse,
        compatibility=compatibility,
        server_lock_bytes=server_lock_bytes,
        artifacts=artifacts,
    )
    return _install(
        environment,
        custody=custody,
        dependency_wheels=selected,
        core_archive=artifacts.wheel,
        expected_packages=expected,
        installed_wheels=installed_wheels,
    )


def install_server_smoke_environment(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    python: Path,
) -> Path:
    """Install the R-bound server/Core closure used by qualified smoke and all."""

    plan = _prepare_server_smoke_environment(
        runtime_pin=runtime_pin,
        dependency_wheelhouse=dependency_wheelhouse,
        artifact_directory=artifact_directory,
        python=python,
    )
    return _install(
        plan.environment,
        custody=plan.custody,
        dependency_wheels=plan.dependency_wheels,
        core_archive=plan.core_archive,
        expected_packages=plan.expected_packages,
        installed_wheels=plan.installed_wheels,
    )


@contextmanager
def qualified_server_smoke_environment(
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    python: Path,
    include_web_shell_starter: bool = False,
) -> Iterator[Path]:
    """Requalify the installed server and any selected Web Shell starter wheels on exit."""

    plan = _prepare_server_smoke_environment(
        runtime_pin=runtime_pin,
        build_profile=build_profile,
        dependency_wheelhouse=dependency_wheelhouse,
        artifact_directory=artifact_directory,
        python=python,
        include_web_shell_starter=include_web_shell_starter,
    )
    installed = _install(
        plan.environment,
        custody=plan.custody,
        dependency_wheels=plan.dependency_wheels,
        core_archive=plan.core_archive,
        expected_packages=plan.expected_packages,
        installed_wheels=plan.installed_wheels,
    )
    try:
        yield installed
    except BaseException as primary:
        try:
            _validate_server_smoke_plan_current(plan)
        except BaseException as secondary:
            primary.add_note(
                "final server smoke environment validation also failed: "
                f"{type(secondary).__name__}: {secondary}"
            )
        raise
    else:
        _validate_server_smoke_plan_current(plan)


@contextmanager
def qualified_external_test_environment(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    python: Path,
) -> Iterator[QualifiedExternalTestEnvironment]:
    """Yield an exact dev-lock environment with noneditable R-bound Core."""

    plan = _prepare_external_test_environment(
        runtime_pin=runtime_pin,
        dependency_wheelhouse=dependency_wheelhouse,
        artifact_directory=artifact_directory,
        python=python,
    )
    installed = _install(
        plan.environment,
        custody=plan.custody,
        dependency_wheels=plan.dependency_wheels,
        core_archive=plan.core_archive,
        expected_packages=plan.expected_packages,
        installed_wheels=plan.installed_wheels,
    )
    try:
        yield QualifiedExternalTestEnvironment(installed, plan)
    except BaseException as primary:
        try:
            _validate_external_test_plan_current(plan)
        except BaseException as secondary:
            primary.add_note(
                "final external test environment validation also failed: "
                f"{type(secondary).__name__}: {secondary}"
            )
        raise
    else:
        _validate_external_test_plan_current(plan)


def _validate_install_plan_current(plan: _QualifiedEnvironmentPlan) -> None:
    validate_installed_environment(
        plan.environment,
        expected_packages=plan.expected_packages,
        locked_wheels=plan.installed_wheels,
    )
    _validate_input_currentness(plan.custody)
    validate_installed_environment(
        plan.environment,
        expected_packages=plan.expected_packages,
        locked_wheels=plan.installed_wheels,
    )


def _validate_server_smoke_plan_current(plan: _QualifiedEnvironmentPlan) -> None:
    _validate_install_plan_current(plan)


def _validate_external_test_plan_current(plan: _QualifiedEnvironmentPlan) -> None:
    _validate_install_plan_current(plan)


def _prepare_server_smoke_environment(
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    python: Path,
    include_web_shell_starter: bool = False,
) -> _QualifiedEnvironmentPlan:

    require_isolated_release_interpreter(context="server smoke environment installation")
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    dev_lock_bytes = _read_runtime_lock(DEV_LOCK)
    server_lock_bytes = _read_runtime_lock(SERVER_LOCK)
    wheelhouse = inspect_locked_wheelhouse(
        dependency_wheelhouse,
        dev_lock_bytes,
        include_bundled_pip=True,
    )
    artifacts = inspect_core_artifacts(
        artifact_directory,
        runtime_pin=runtime_pin,
        compatibility_lock=None,
    )
    environment = inspect_fresh_environment(python)
    _require_separate_paths(
        REPOSITORY_ROOT.resolve(),
        wheelhouse.root,
        artifacts.root,
        environment.prefix,
    )
    selected = _server_wheels(wheelhouse, server_lock_bytes=server_lock_bytes)
    # Local Vector Relevance requires NumPy and USearch. On the qualified macOS
    # host USearch also needs NumKong and tqdm, all in this same verified dev lock.
    starter_dependencies = (
        ("numkong", "numpy", "tqdm", "usearch") if include_web_shell_starter else ()
    )
    selected.update({name: wheelhouse[name] for name in starter_dependencies})
    installed_wheels = _dependency_install_wheels(selected)
    installed_wheels["branespace"] = LockedWheel(
        filename=artifacts.wheel.name,
        version=CORE_VERSION,
        sha256=hashlib.sha256(artifacts.wheel_bytes).hexdigest(),
        contents=artifacts.wheel_bytes,
        source_url=artifacts.wheel.as_uri(),
    )
    expected = {
        **SERVER_LOCKED_VERSIONS,
        **{name: DEV_LOCKED_VERSIONS[name] for name in starter_dependencies},
        "pip": QUALIFIED_PIP_VERSION,
        "branespace": CORE_VERSION,
    }
    return _QualifiedEnvironmentPlan(
        environment=environment,
        custody=_InputCustody(
            build_profile=build_profile,
            runtime_pin=runtime_pin,
            dev_lock_bytes=dev_lock_bytes,
            wheelhouse=wheelhouse,
            server_lock_bytes=server_lock_bytes,
            artifacts=artifacts,
        ),
        dependency_wheels=selected,
        core_archive=artifacts.wheel,
        expected_packages=expected,
        installed_wheels=installed_wheels,
    )


def _prepare_external_test_environment(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    python: Path,
) -> _QualifiedEnvironmentPlan:
    require_isolated_release_interpreter(context="external test environment installation")
    validate_release_inputs(runtime_pin=runtime_pin)
    dev_lock_bytes = _read_runtime_lock(DEV_LOCK)
    wheelhouse = inspect_locked_wheelhouse(
        dependency_wheelhouse,
        dev_lock_bytes,
        include_bundled_pip=True,
    )
    artifacts = inspect_core_artifacts(
        artifact_directory,
        runtime_pin=runtime_pin,
        compatibility_lock=None,
    )
    environment = inspect_fresh_environment(python)
    _require_separate_paths(
        REPOSITORY_ROOT.resolve(),
        wheelhouse.root,
        artifacts.root,
        environment.prefix,
    )
    selected = {name: wheelhouse[name] for name in (*DEV_LOCKED_VERSIONS, "pip")}
    installed_wheels = _dependency_install_wheels(selected)
    installed_wheels["branespace"] = LockedWheel(
        filename=artifacts.wheel.name,
        version=CORE_VERSION,
        sha256=hashlib.sha256(artifacts.wheel_bytes).hexdigest(),
        contents=artifacts.wheel_bytes,
        source_url=artifacts.wheel.as_uri(),
    )
    expected = {
        **DEV_LOCKED_VERSIONS,
        "pip": QUALIFIED_PIP_VERSION,
        "branespace": CORE_VERSION,
    }
    return _QualifiedEnvironmentPlan(
        environment=environment,
        custody=_InputCustody(
            runtime_pin=runtime_pin,
            dev_lock_bytes=dev_lock_bytes,
            wheelhouse=wheelhouse,
            artifacts=artifacts,
        ),
        dependency_wheels=selected,
        core_archive=artifacts.wheel,
        expected_packages=expected,
        installed_wheels=installed_wheels,
    )


def _install(
    environment: FreshEnvironment,
    *,
    custody: _InputCustody,
    dependency_wheels: Mapping[str, LockedWheel],
    core_archive: Path | None,
    expected_packages: Mapping[str, str],
    installed_wheels: Mapping[str, LockedWheel],
) -> Path:
    failure: BaseException | None = None
    result = None
    try:
        result = _run_frozen_pip(
            environment,
            dependency_wheels=dependency_wheels,
            expected_packages=expected_packages,
            core_archive=core_archive,
            installed_wheels=installed_wheels,
        )
    except BaseException as exc:  # preserve interrupts only after proving input currentness
        failure = exc
    try:
        _validate_input_currentness(custody)
    except BaseException as currentness_error:
        if failure is not None:
            raise currentness_error from failure
        raise
    if failure is not None:
        raise failure
    if result is None or result.returncode != 0:
        raise ReleaseValidationError(
            "frozen pip failed; the supplied environment is partial and must be discarded"
        )
    validate_installed_environment(
        environment,
        expected_packages=expected_packages,
        locked_wheels=installed_wheels,
    )
    _validate_input_currentness(custody)
    validate_installed_environment(
        environment,
        expected_packages=expected_packages,
        locked_wheels=installed_wheels,
    )
    return environment.python


def _run_frozen_pip(
    environment: FreshEnvironment,
    *,
    dependency_wheels: Mapping[str, LockedWheel],
    expected_packages: Mapping[str, str],
    core_archive: Path | None,
    installed_wheels: Mapping[str, LockedWheel],
):
    core = installed_wheels.get("branespace")
    if (core_archive is None) != (core is None) or (
        core is not None and core.source_url != core_archive.as_uri()
    ):
        raise ReleaseValidationError("Core installation coordinate is invalid")
    staged_wheels = dict(dependency_wheels)
    if core is not None:
        staged_wheels["branespace"] = core
    specifications = (
        f"pip=={expected_packages['pip']}",
        *(
            f"{name}=={expected_packages[name]}"
            for name in sorted(dependency_wheels)
            if name != "pip"
        ),
    )
    with (
        private_install_home() as home,
        staged_wheelhouse(home, wheels=staged_wheels) as staged,
    ):
        staged_core = staged.root / core.filename if core is not None else None
        arguments = (
            str(environment.python),
            "-I",
            "-S",
            "-B",
            "-c",
            _PIP_BOOTSTRAP,
            str(staged.pip_wheel),
            str(environment.prefix),
            str(environment.python),
            "--isolated",
            "--disable-pip-version-check",
            "--no-color",
            "--no-cache-dir",
            "install",
            "--no-index",
            "--find-links",
            str(staged.root),
            "--only-binary=:all:",
            "--no-deps",
            "--no-compile",
            "--no-input",
            "--progress-bar",
            "off",
            "--no-warn-script-location",
            *specifications,
            *((str(staged_core),) if staged_core is not None else ()),
        )
        result = run_captured_process_result(
            arguments,
            cwd=home,
            environment=install_environment_variables(home),
            timeout_seconds=_INSTALL_TIMEOUT_SECONDS,
            label="offline frozen pip installation",
            maximum_stdout_bytes=_MAX_PROCESS_OUTPUT_BYTES,
            maximum_stderr_bytes=_MAX_PROCESS_OUTPUT_BYTES,
        )
        if result.returncode == 0:
            publish_canonical_launchers(environment, wheels=installed_wheels)
            if core is not None and staged_core is not None:
                staged_receipt_wheels = dict(installed_wheels)
                staged_receipt_wheels["branespace"] = LockedWheel(
                    filename=core.filename,
                    version=core.version,
                    sha256=core.sha256,
                    contents=core.contents,
                    source_url=staged_core.as_uri(),
                )
                validate_installed_environment(
                    environment,
                    expected_packages=expected_packages,
                    locked_wheels=staged_receipt_wheels,
                )
                canonicalize_core_receipt(
                    environment,
                    core=core,
                    staged_archive=staged_core,
                )
                validate_installed_environment(
                    environment,
                    expected_packages=expected_packages,
                    locked_wheels=installed_wheels,
                )
        return result


def _validate_input_currentness(custody: _InputCustody) -> None:
    validate_release_inputs(runtime_pin=custody.runtime_pin, build_profile=custody.build_profile)
    if _read_runtime_lock(DEV_LOCK) != custody.dev_lock_bytes:
        raise ReleaseValidationError("development dependency lock changed during installation")
    validate_locked_wheelhouse_current(custody.wheelhouse)
    if (
        custody.server_lock_bytes is not None
        and _read_runtime_lock(SERVER_LOCK) != custody.server_lock_bytes
    ):
        raise ReleaseValidationError("server dependency lock changed during installation")
    if custody.compatibility is not None:
        current = _capture_compatibility_lock(custody.compatibility.path)
        if current != custody.compatibility:
            raise ReleaseValidationError("compatibility lock changed during installation")
    if custody.artifacts is not None:
        validate_core_artifacts_current(
            custody.artifacts,
            runtime_pin=custody.runtime_pin,
            compatibility_lock=(
                custody.compatibility.value if custody.compatibility is not None else None
            ),
        )


def _dependency_install_wheels(
    wheels: Mapping[str, LockedWheel],
) -> dict[str, LockedWheel]:
    result: dict[str, LockedWheel] = {}
    for name, wheel in wheels.items():
        result[name] = LockedWheel(
            filename=wheel.filename,
            version=wheel.version,
            sha256=wheel.sha256,
            contents=wheel.contents,
            source_url=None,
        )
    return result


def _server_wheels(
    wheelhouse: LockedWheelhouseSnapshot,
    *,
    server_lock_bytes: bytes,
) -> dict[str, LockedWheel]:
    coordinates = _dependency_coordinates(server_lock_bytes)
    expected_names = set(SERVER_LOCKED_VERSIONS)
    if set(coordinates) != expected_names:
        raise ReleaseValidationError("server dependency lock coordinates are invalid")
    selected: dict[str, LockedWheel] = {}
    for name in sorted(expected_names):
        try:
            wheel = wheelhouse[name]
        except KeyError as exc:
            raise ReleaseValidationError("server dependency wheel is missing") from exc
        if coordinates[name] != (
            wheel.version,
            wheel.filename,
            wheel.sha256,
            wheel.source_url,
        ):
            raise ReleaseValidationError("server dependency wheel differs from its lock")
        selected[name] = wheel
    selected["pip"] = wheelhouse["pip"]
    return selected


def _dependency_coordinates(raw: bytes) -> dict[str, tuple[str, str, str, str | None]]:
    try:
        value = tomllib.loads(raw.decode("utf-8"))
        packages = value["packages"]
    except (KeyError, TypeError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise ReleaseValidationError("dependency lock coordinates are invalid") from exc
    result: dict[str, tuple[str, str, str, str | None]] = {}
    for package in packages:
        try:
            raw_name = package["name"]
            wheel = package["wheels"][0]
            name = raw_name.lower().replace("_", "-").replace(".", "-")
            coordinate = (
                package["version"],
                wheel["name"],
                wheel["hashes"]["sha256"],
                wheel["url"],
            )
        except (IndexError, KeyError, TypeError) as exc:
            raise ReleaseValidationError("dependency lock coordinates are invalid") from exc
        if name in result:
            raise ReleaseValidationError("dependency lock coordinates are ambiguous")
        result[name] = coordinate
    return result


def _capture_compatibility_lock(path: Path) -> _CompatibilitySnapshot:
    if not isinstance(path, Path) or not path.is_absolute() or path.is_symlink():
        raise ReleaseValidationError("compatibility lock path is invalid")
    try:
        resolved = path.resolve(strict=True)
        before = path.lstat()
        parent = path.parent.resolve(strict=True)
        parent_status = parent.lstat()
    except OSError as exc:
        raise ReleaseValidationError("compatibility lock is unavailable") from exc
    if (
        resolved != path
        or not stat.S_ISREG(before.st_mode)
        or before.st_uid != os.geteuid()
        or stat.S_IMODE(before.st_mode) != 0o600
        or before.st_nlink != 1
        or not stat.S_ISDIR(parent_status.st_mode)
        or parent_status.st_uid != os.geteuid()
        or stat.S_IMODE(parent_status.st_mode) & 0o022
    ):
        raise ReleaseValidationError("compatibility lock identity is unsafe")
    raw = read_regular_input(path, label="compatibility lock")
    try:
        value = validate_compatibility_lock_bytes(raw)
        after = path.lstat()
    except CompatibilityLockError as exc:
        raise ReleaseValidationError("compatibility lock is invalid") from exc
    if _identity(before) != _identity(after):
        raise ReleaseValidationError("compatibility lock changed while read")
    return _CompatibilitySnapshot(path, raw, _identity(after), value)


def _validate_lock_authority(
    lock: Mapping[str, object],
    *,
    runtime_pin: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
    dev_lock_bytes: bytes,
    server_lock_bytes: bytes,
) -> None:
    source_pins = _mapping(lock.get("source_pins"), label="compatibility source pins")
    core = _mapping(source_pins.get("core"), label="compatibility Core pin")
    host = _mapping(lock.get("qualified_host"), label="compatibility qualified host")
    records = _mapping(lock.get("dependency_locks"), label="compatibility dependency locks")
    expected_records = {
        "server_macos_arm64_py314": (
            "locks/pylock.server-macos-arm64-py314.toml",
            server_lock_bytes,
        ),
        "dev_macos_arm64_py314": (
            "locks/pylock.dev-macos-arm64-py314.toml",
            dev_lock_bytes,
        ),
    }
    if (
        core != {"repository_id": "branespace", "commit": runtime_pin}
        or host.get("pip_version") != QUALIFIED_PIP_VERSION
        or (host.get("operating_system_version"), host.get("operating_system_build"))
        != build_profile.macos
    ):
        raise ReleaseValidationError("compatibility lock does not qualify this runtime")
    for role, (bundle_path, contents) in expected_records.items():
        record = _mapping(records.get(role), label=f"compatibility {role}")
        if record != {
            "bundle_path": bundle_path,
            "sha256": f"sha256:{hashlib.sha256(contents).hexdigest()}",
        }:
            raise ReleaseValidationError("compatibility dependency lock coordinate is invalid")


def _read_runtime_lock(path: Path) -> bytes:
    return read_regular_input(path, label=path.name)


def _require_separate_paths(*paths: Path) -> None:
    for index, left in enumerate(paths):
        for right in paths[index + 1 :]:
            if left == right or left in right.parents or right in left.parents:
                raise ReleaseValidationError("release installer inputs overlap")


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ReleaseValidationError(f"{label} is invalid")
    return value


def _identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
    )


__all__ = (
    "QualifiedExternalTestEnvironment",
    "install_dependencies",
    "install_server_environment",
    "install_server_smoke_environment",
    "qualified_external_test_environment",
    "qualified_server_smoke_environment",
)
