"""Qualified external repository-owned verifiers for an installed Core runtime."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from tools.release_dependency_install import (
    QualifiedExternalTestEnvironment,
    qualified_external_test_environment,
)
from tools.release_foundation.source_coordinates import PROJECT_BY_ROLE
from tools.release_lock_creation.git_capture import ExactRepository, read_pinned_file
from tools.release_support.build import run_command
from tools.release_support.environment import (
    QualifiedDevEnvironment,
    qualified_dev_environment,
)
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs
from tools.release_support.smoke import _create_without_pip_environment

AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV = "BRANESPACE_AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER"
AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER = 5
OPENAI_PROVIDER_REPOSITORY_ENV = "BRANESPACE_OPENAI_PROVIDER_REPOSITORY"
OLLAMA_PROVIDER_REPOSITORY_ENV = "BRANESPACE_OLLAMA_PROVIDER_REPOSITORY"
MACOS_CORE_CATALOG_ROOT_ENV = "BRANESPACE_CORE_CATALOG_ROOT"
_REPOSITORY_VERIFIER_GATE_TIMEOUT_SECONDS = 7_200
_REPOSITORY_VERIFIER_ENVELOPE_SECONDS = 600
_AGENTIC_SOURCE_VERIFIER_TIMEOUT_SECONDS = 3_300
_AGENTIC_INSTALLED_VERIFIER_TIMEOUT_SECONDS = 3_300
_MACOS_INSTALLED_VERIFIER_TIMEOUT_SECONDS = 6_600
_PLUGIN_BOUNDARY_GATE_TIMEOUT_SECONDS = 600
_PLUGIN_BOUNDARY_ENVELOPE_SECONDS = 60
_PLUGIN_BOUNDARY_CORE_TIMEOUT_SECONDS = 90
_PLUGIN_BOUNDARY_PUBLIC_TEXT_TIMEOUT_SECONDS = 225
_PLUGIN_BOUNDARY_SPATIAL_TIMEOUT_SECONDS = 225

_PROVIDER_REPOSITORY_ENV_NAMES = (
    OPENAI_PROVIDER_REPOSITORY_ENV,
    OLLAMA_PROVIDER_REPOSITORY_ENV,
)
_CORE_SOURCE_ENV_NAMES = (
    "BRANESPACE_CORE_COMMIT",
    "BRANESPACE_CORE_ROOT",
    "BRANESPACE_REPO",
    "PYTHONHOME",
    "PYTHONPATH",
)
_VERIFIER_ENVIRONMENT_NAMES = frozenset(
    {
        "GIT_ATTR_NOSYSTEM",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OPTIONAL_LOCKS",
        "GIT_PAGER",
        "GIT_TERMINAL_PROMPT",
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "PATH",
        "PIP_DISABLE_PIP_VERSION_CHECK",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONHASHSEED",
        "PYTHONNOUSERSITE",
        "RUFF_NO_CACHE",
        "SYSTEMROOT",
        "TERM",
        "TMPDIR",
        "TZ",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
    }
)
_INDEXED_GIT_CONFIG_NAME = re.compile(r"GIT_CONFIG_(?:KEY|VALUE)_[0-9]+")


@dataclass(frozen=True, slots=True)
class _CoreContractSpec:
    directory: str
    plugin_id: str

    @property
    def source(self) -> PurePosixPath:
        return PurePosixPath("plugins") / self.directory / "plugin.json"

    @property
    def destination(self) -> PurePosixPath:
        return PurePosixPath(self.directory) / "plugin.json"


_AGENTIC_CORE_CONTRACTS = (
    _CoreContractSpec("core.models", "ai.branespace.core.models"),
    _CoreContractSpec("core.agent_runtime", "ai.branespace.core.agent_runtime"),
    _CoreContractSpec("core.tools", "ai.branespace.core.tools"),
    _CoreContractSpec("core.context_assembly", "ai.branespace.core.context_assembly"),
)
_MACOS_CORE_CONTRACTS = (
    _CoreContractSpec(
        "core.computer_resources",
        "ai.branespace.core.computer_resources",
    ),
)


@dataclass(frozen=True, slots=True)
class _CatalogFile:
    relative: PurePosixPath
    contents: bytes


@dataclass(frozen=True, slots=True)
class _CoreContractCatalog:
    root: Path
    files: tuple[_CatalogFile, ...]

    def require_current(self) -> None:
        """Require the same private, exact, symlink-free physical catalog."""

        expected_files = {item.relative.as_posix(): item for item in self.files}
        expected_directories = {item.relative.parent.as_posix() for item in self.files}
        expected_inventory = set(expected_files) | expected_directories
        _require_private_directory(self.root, label="Core contract catalog")
        try:
            inventory = {path.relative_to(self.root).as_posix() for path in self.root.rglob("*")}
        except OSError as exc:
            raise ReleaseValidationError("Core contract catalog inventory changed") from exc
        if inventory != expected_inventory:
            raise ReleaseValidationError("Core contract catalog inventory changed")
        for relative in sorted(expected_directories):
            _require_private_directory(
                self.root / relative,
                label="Core contract catalog directory",
            )
        for relative, expected in expected_files.items():
            path = self.root / relative
            before = _catalog_file_status(path)
            try:
                contents = path.read_bytes()
            except OSError as exc:
                raise ReleaseValidationError("Core contract catalog file changed") from exc
            after = _catalog_file_status(path)
            if before != after or contents != expected.contents:
                raise ReleaseValidationError("Core contract catalog file changed")


@contextmanager
def qualified_artifact_dev_environment(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    root: Path,
    qualified: QualifiedDevEnvironment,
) -> Iterator[QualifiedExternalTestEnvironment]:
    """Yield one fresh dev-lock environment with exact noneditable Core."""

    environment = root / "artifact-dev-venv"
    _create_without_pip_environment(
        environment,
        cwd=root,
        qualified=qualified,
    )
    expected_python = environment / "bin/python"
    try:
        with qualified_external_test_environment(
            runtime_pin=runtime_pin,
            dependency_wheelhouse=dependency_wheelhouse,
            artifact_directory=artifact_directory,
            python=expected_python,
        ) as installed:
            if installed.python != expected_python:
                raise ReleaseValidationError(
                    "artifact development environment returned a foreign Python"
                )
            qualified.require_current()
            yield installed
    except BaseException as primary:
        try:
            qualified.require_current()
        except BaseException as secondary:
            primary.add_note(
                "final release environment validation also failed: "
                f"{type(secondary).__name__}: {secondary}"
            )
        raise
    else:
        qualified.require_current()


def run_agentic_engine_test_suite(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
    openai_provider_repository: Path,
    ollama_provider_repository: Path,
) -> None:
    """Run Agentic Engine's source and installed-Core repository verifiers."""

    validate_release_inputs(runtime_pin=runtime_pin)
    try:
        repository = _canonical_external_repository(Path.cwd(), role="agentic_engine")
        _require_repository_verifier(repository, label="Agentic Engine")
        provider_environment = _canonical_provider_repository_environment(
            repository=repository,
            openai_provider_repository=openai_provider_repository,
            ollama_provider_repository=ollama_provider_repository,
        )
        openai = Path(provider_environment[OPENAI_PROVIDER_REPOSITORY_ENV])
        ollama = Path(provider_environment[OLLAMA_PROVIDER_REPOSITORY_ENV])
        multiplier = _agentic_engine_timeout_multiplier()
        with qualified_dev_environment(dependency_wheelhouse) as qualified:
            qualified.require_current()
            with tempfile.TemporaryDirectory(
                prefix="branespace-agentic-engine-verifiers-"
            ) as temporary:
                root = Path(temporary).resolve()
                catalog = _materialize_core_contract_catalog(
                    root / "core-contract-catalog",
                    runtime_pin=runtime_pin,
                    specifications=_AGENTIC_CORE_CONTRACTS,
                )
                with qualified_artifact_dev_environment(
                    runtime_pin=runtime_pin,
                    dependency_wheelhouse=dependency_wheelhouse,
                    artifact_directory=artifact_directory,
                    root=root,
                    qualified=qualified,
                ) as installed:
                    source_environment = _verifier_environment(
                        qualified.environment,
                        timeout_multiplier=multiplier,
                    )
                    source_environment["BRANESPACE_REPO"] = str(
                        REPOSITORY_ROOT.resolve(strict=True)
                    )
                    installed_environment = _verifier_environment(
                        qualified.environment,
                        timeout_multiplier=multiplier,
                    )
                    phases = (
                        (
                            "source_verifier",
                            (
                                # The verifier imports the pinned source tree. Isolated worker
                                # subprocesses load Core from the matching verified wheel.
                                str(installed.python),
                                "-I",
                                "-B",
                                "scripts/verify.py",
                                "--core-commit",
                                runtime_pin,
                                "--openai-provider-repository",
                                str(openai),
                                "--ollama-provider-repository",
                                str(ollama),
                            ),
                            source_environment,
                            _AGENTIC_SOURCE_VERIFIER_TIMEOUT_SECONDS,
                        ),
                        (
                            "installed_verifier",
                            (
                                str(installed.python),
                                "-I",
                                "-B",
                                "scripts/verify.py",
                                "--installed-core",
                                "--core-contract-catalog",
                                str(catalog.root),
                                "--openai-provider-repository",
                                str(openai),
                                "--ollama-provider-repository",
                                str(ollama),
                            ),
                            installed_environment,
                            _AGENTIC_INSTALLED_VERIFIER_TIMEOUT_SECONDS,
                        ),
                    )
                    for phase, command, environment, timeout_seconds in phases:
                        _run_repository_verifier_phase(
                            phase=phase,
                            command=command,
                            repository=repository,
                            environment=environment,
                            timeout_seconds=timeout_seconds,
                            require_current=(
                                qualified.require_current,
                                installed.require_current,
                                catalog.require_current,
                            ),
                        )
    except BaseException as primary:
        _attach_final_input_validation(primary, runtime_pin=runtime_pin)
        raise
    validate_release_inputs(runtime_pin=runtime_pin)


def run_macos_computer_test_suite(
    *,
    runtime_pin: str,
    dependency_wheelhouse: Path,
    artifact_directory: Path,
) -> None:
    """Run the macOS provider's installed-Core repository verifier."""

    validate_release_inputs(runtime_pin=runtime_pin)
    try:
        repository = _canonical_external_repository(Path.cwd(), role="macos_computer_resource")
        _require_repository_verifier(repository, label="macOS computer")
        with qualified_dev_environment(dependency_wheelhouse) as qualified:
            qualified.require_current()
            with tempfile.TemporaryDirectory(
                prefix="branespace-macos-computer-verifier-"
            ) as temporary:
                root = Path(temporary).resolve()
                catalog = _materialize_core_contract_catalog(
                    root / "core-contract-catalog",
                    runtime_pin=runtime_pin,
                    specifications=_MACOS_CORE_CONTRACTS,
                )
                with qualified_artifact_dev_environment(
                    runtime_pin=runtime_pin,
                    dependency_wheelhouse=dependency_wheelhouse,
                    artifact_directory=artifact_directory,
                    root=root,
                    qualified=qualified,
                ) as installed:
                    environment = _verifier_environment(
                        qualified.environment,
                        timeout_multiplier=1,
                    )
                    environment[MACOS_CORE_CATALOG_ROOT_ENV] = str(catalog.root)
                    _run_repository_verifier_phase(
                        phase="installed_verifier",
                        command=(
                            str(installed.python),
                            "-I",
                            "-B",
                            "scripts/verify.py",
                            "--installed-core",
                        ),
                        repository=repository,
                        environment=environment,
                        timeout_seconds=_MACOS_INSTALLED_VERIFIER_TIMEOUT_SECONDS,
                        require_current=(
                            qualified.require_current,
                            installed.require_current,
                            catalog.require_current,
                        ),
                    )
    except BaseException as primary:
        _attach_final_input_validation(primary, runtime_pin=runtime_pin)
        raise
    validate_release_inputs(runtime_pin=runtime_pin)


def run_plugin_boundary_tests(
    *,
    runtime_pin: str,
    public_text_link_filter_repository: Path,
    spatial_local_lexical_repository: Path,
) -> None:
    """Run Core plugin boundaries and both installed-Core plugin verifiers."""

    validate_release_inputs(runtime_pin=runtime_pin)
    try:
        public_text = _canonical_external_repository(
            public_text_link_filter_repository,
            role="public_text_link_filter",
        )
        spatial = _canonical_external_repository(
            spatial_local_lexical_repository,
            role="spatial_local_lexical",
        )
        if public_text == spatial:
            raise ReleaseValidationError("plugin-boundary verifier repositories must be distinct")
        _require_repository_verifier(public_text, label="public-text link-filter")
        _require_repository_verifier(spatial, label="spatial local-lexical")
        environment = _verifier_environment(os.environ, timeout_multiplier=1)

        def require_current() -> None:
            validate_release_inputs(runtime_pin=runtime_pin)
            if (
                _canonical_external_repository(
                    public_text,
                    role="public_text_link_filter",
                )
                != public_text
                or _canonical_external_repository(
                    spatial,
                    role="spatial_local_lexical",
                )
                != spatial
            ):
                raise ReleaseValidationError("plugin-boundary verifier repository identity changed")
            _require_repository_verifier(public_text, label="public-text link-filter")
            _require_repository_verifier(spatial, label="spatial local-lexical")

        phases = (
            (
                "core_plugin_architecture",
                (
                    sys.executable,
                    "-B",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests/architecture/plugins",
                    "-t",
                    ".",
                    "-v",
                ),
                REPOSITORY_ROOT,
                _PLUGIN_BOUNDARY_CORE_TIMEOUT_SECONDS,
            ),
            (
                "public_text_link_filter_verifier",
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "scripts/verify.py",
                    "--installed-core",
                ),
                public_text,
                _PLUGIN_BOUNDARY_PUBLIC_TEXT_TIMEOUT_SECONDS,
            ),
            (
                "spatial_local_lexical_verifier",
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "scripts/verify.py",
                    "--installed-core",
                ),
                spatial,
                _PLUGIN_BOUNDARY_SPATIAL_TIMEOUT_SECONDS,
            ),
        )
        if (
            sum(phase[3] for phase in phases) + _PLUGIN_BOUNDARY_ENVELOPE_SECONDS
            != _PLUGIN_BOUNDARY_GATE_TIMEOUT_SECONDS
        ):
            raise ReleaseValidationError("plugin-boundary verifier timeout budget is invalid")
        for phase, command, repository, timeout_seconds in phases:
            _run_repository_verifier_phase(
                phase=phase,
                command=command,
                repository=repository,
                environment=environment,
                timeout_seconds=timeout_seconds,
                require_current=(require_current,),
            )
    except BaseException as primary:
        _attach_final_input_validation(primary, runtime_pin=runtime_pin)
        raise
    validate_release_inputs(runtime_pin=runtime_pin)


def _materialize_core_contract_catalog(
    root: Path,
    *,
    runtime_pin: str,
    specifications: Sequence[_CoreContractSpec],
) -> _CoreContractCatalog:
    exact_specifications = tuple(specifications)
    if exact_specifications not in {
        _AGENTIC_CORE_CONTRACTS,
        _MACOS_CORE_CONTRACTS,
    }:
        raise ReleaseValidationError("Core contract catalog specification is invalid")
    if root.exists() or root.is_symlink():
        raise ReleaseValidationError("Core contract catalog destination already exists")
    repository = ExactRepository(
        role="core_contract_catalog_source",
        repository_id="branespace",
        root=REPOSITORY_ROOT.resolve(strict=True),
        commit=runtime_pin,
    )
    try:
        root.mkdir(mode=0o700)
        os.chmod(root, 0o700)
    except OSError as exc:
        raise ReleaseValidationError("Core contract catalog staging failed") from exc
    files: list[_CatalogFile] = []
    for specification in exact_specifications:
        source = read_pinned_file(repository, specification.source)
        if source.executable:
            raise ReleaseValidationError("Core contract manifest must not be executable")
        manifest_mapping = _strict_json_object(source.contents)
        try:
            manifest = PluginManifest.from_source_mapping(manifest_mapping)
        except PluginManifestValidationError as exc:
            raise ReleaseValidationError("Core contract manifest is invalid") from exc
        if manifest.id != specification.plugin_id:
            raise ReleaseValidationError("Core contract manifest identity is invalid")
        if manifest.entrypoints or manifest.runtime_artifacts or manifest.migrations:
            raise ReleaseValidationError("Core contract manifest is not an inert steward")
        destination = root / specification.directory
        try:
            destination.mkdir(mode=0o700)
            os.chmod(destination, 0o700)
            target = destination / "plugin.json"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(target, flags, 0o600)
            try:
                os.fchmod(descriptor, 0o600)
                with os.fdopen(descriptor, "wb", closefd=False) as stream:
                    stream.write(source.contents)
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(descriptor)
        except OSError as exc:
            raise ReleaseValidationError("Core contract catalog staging failed") from exc
        files.append(_CatalogFile(specification.destination, source.contents))
    catalog = _CoreContractCatalog(root=root, files=tuple(files))
    catalog.require_current()
    return catalog


def _run_repository_verifier_phase(
    *,
    phase: str,
    command: Sequence[str],
    repository: Path,
    environment: Mapping[str, str],
    timeout_seconds: int,
    require_current: Sequence[Callable[[], None]],
) -> None:
    for current in require_current:
        current()
    print(
        f"branespace-release-external-phase-v1 phase={phase} state=start",
        file=sys.stderr,
        flush=True,
    )
    try:
        run_command(
            command,
            cwd=repository,
            environment=environment,
            child_umask=0o077,
            stream_output=True,
            timeout_seconds=timeout_seconds,
        )
    except BaseException as primary:
        print(
            f"branespace-release-external-phase-v1 phase={phase} state=failed",
            file=sys.stderr,
            flush=True,
        )
        for current in require_current:
            try:
                current()
            except BaseException as secondary:
                primary.add_note(
                    "external verifier input validation also failed: "
                    f"{type(secondary).__name__}: {secondary}"
                )
        raise
    print(
        f"branespace-release-external-phase-v1 phase={phase} state=passed",
        file=sys.stderr,
        flush=True,
    )
    for current in require_current:
        current()


def _verifier_environment(
    source: Mapping[str, str],
    *,
    timeout_multiplier: int,
) -> dict[str, str]:
    if timeout_multiplier not in (1, AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER):
        raise ReleaseValidationError("external suite timeout multiplier is invalid")
    environment = {
        name: value
        for name, value in source.items()
        if name in _VERIFIER_ENVIRONMENT_NAMES
        or _INDEXED_GIT_CONFIG_NAME.fullmatch(name) is not None
    }
    for name in (
        *_CORE_SOURCE_ENV_NAMES,
        *_PROVIDER_REPOSITORY_ENV_NAMES,
        AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV,
        MACOS_CORE_CATALOG_ROOT_ENV,
    ):
        environment.pop(name, None)
    if timeout_multiplier != 1:
        environment[AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV] = str(timeout_multiplier)
    return environment


def _agentic_engine_timeout_multiplier() -> int:
    value = os.environ.get(AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV)
    if value is None:
        return 1
    if value != str(AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER):
        raise ReleaseValidationError("Agentic Engine test timeout multiplier is invalid")
    return AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER


def _canonical_provider_repository_environment(
    *,
    repository: Path,
    openai_provider_repository: Path | None,
    ollama_provider_repository: Path | None,
) -> Mapping[str, str]:
    if openai_provider_repository is None and ollama_provider_repository is None:
        return {}
    if openai_provider_repository is None or ollama_provider_repository is None:
        raise ReleaseValidationError(
            "Agentic Engine provider repositories must be supplied together"
        )
    openai = _canonical_external_repository(
        openai_provider_repository,
        role="openai_provider",
    )
    ollama = _canonical_external_repository(
        ollama_provider_repository,
        role="ollama_provider",
    )
    if len({repository, openai, ollama}) != 3:
        raise ReleaseValidationError("Agentic Engine and provider repositories must be distinct")
    return {
        OPENAI_PROVIDER_REPOSITORY_ENV: str(openai),
        OLLAMA_PROVIDER_REPOSITORY_ENV: str(ollama),
    }


def _canonical_external_repository(path: Path, *, role: str) -> Path:
    """Accept a real checkout or its exact role subtree; the outer gate owns Git pin checks."""
    label = PROJECT_BY_ROLE.get(role)
    if label is None:
        raise ReleaseValidationError("external suite source role is unsupported")
    try:
        resolved = path.resolve(strict=True)
        if path != resolved:
            raise ReleaseValidationError(f"{label} suite repository is not canonical")
        git_root = resolved
        try:
            git_status = (git_root / ".git").lstat()
        except FileNotFoundError:
            if resolved.name != label:
                raise ReleaseValidationError(
                    f"{label} suite project differs from its role"
                ) from None
            git_root = resolved.parent
            git_status = (git_root / ".git").lstat()
        tests_status = (resolved / "tests").lstat()
    except OSError as exc:
        raise ReleaseValidationError(f"{label} suite repository is unavailable") from exc
    if (
        not stat.S_ISDIR(git_status.st_mode)
        or not stat.S_ISDIR(tests_status.st_mode)
        or git_root == REPOSITORY_ROOT.resolve(strict=True)
    ):
        raise ReleaseValidationError(f"{label} suite repository is not canonical")
    return resolved


def _require_repository_verifier(repository: Path, *, label: str) -> None:
    path = repository / "scripts" / "verify.py"
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} repository verifier is unavailable") from exc
    if (
        stat.S_ISLNK(status.st_mode)
        or not stat.S_ISREG(status.st_mode)
        or status.st_nlink != 1
        or resolved != path
    ):
        raise ReleaseValidationError(f"{label} repository verifier is unsafe")


def _strict_json_object(contents: bytes) -> dict[str, object]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        value: dict[str, object] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate key")
            value[key] = item
        return value

    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise ReleaseValidationError("Core contract manifest is not strict JSON") from exc
    if type(value) is not dict:
        raise ReleaseValidationError("Core contract manifest must be one object")
    return value


def _require_private_directory(path: Path, *, label: str) -> None:
    try:
        status = path.lstat()
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{label} changed") from exc
    if (
        stat.S_ISLNK(status.st_mode)
        or not stat.S_ISDIR(status.st_mode)
        or resolved != path
        or status.st_uid != os.getuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise ReleaseValidationError(f"{label} changed")


def _catalog_file_status(path: Path) -> tuple[int, ...]:
    try:
        status = path.lstat()
    except OSError as exc:
        raise ReleaseValidationError("Core contract catalog file changed") from exc
    if (
        stat.S_ISLNK(status.st_mode)
        or not stat.S_ISREG(status.st_mode)
        or status.st_uid != os.getuid()
        or stat.S_IMODE(status.st_mode) != 0o600
        or status.st_nlink != 1
    ):
        raise ReleaseValidationError("Core contract catalog file changed")
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


def _attach_final_input_validation(primary: BaseException, *, runtime_pin: str) -> None:
    try:
        validate_release_inputs(runtime_pin=runtime_pin)
    except BaseException as secondary:
        primary.add_note(
            "final Core release input validation also failed: "
            f"{type(secondary).__name__}: {secondary}"
        )


__all__ = [
    "AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER",
    "AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV",
    "MACOS_CORE_CATALOG_ROOT_ENV",
    "OLLAMA_PROVIDER_REPOSITORY_ENV",
    "OPENAI_PROVIDER_REPOSITORY_ENV",
    "qualified_artifact_dev_environment",
    "run_agentic_engine_test_suite",
    "run_macos_computer_test_suite",
    "run_plugin_boundary_tests",
]
