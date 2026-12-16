"""Authoritative construction and atomic publication of the final compatibility lock."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_lock import (
    CompatibilityLockError,
    canonical_json_bytes,
    load_compatibility_lock,
)
from tools.compatibility.operator_documents import (
    BUNDLE_DOCUMENTS,
    HOTFIX5_DOCUMENTS,
    validate_official_inventory,
)
from tools.compatibility.provider_snapshot_provenance import verify_provider_snapshot_provenance
from tools.four_role_acceptance_support.acceptance_lock import load_four_role_lock
from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.process import run_captured_process_text
from tools.release_foundation.trusted_tools import sanitized_release_environment
from tools.release_lock_creation.git_capture import (
    CatalogCapture,
    ExactRepository,
    capture_catalogs,
    exact_clean_repositories,
    read_pinned_file,
)
from tools.release_lock_creation.ollama_capture import capture_ollama
from tools.release_lock_creation.publication import LockPublication
from tools.release_support.archives import (
    release_source_payloads_from_git,
    validate_checksums,
    validate_sdist,
    validate_wheel,
)
from tools.release_support.identity import (
    CORE_VERSION,
    REPOSITORY_ROOT,
    BuildProfile,
    ReleaseArtifacts,
    ReleaseValidationError,
)
from tools.release_support.inputs import validate_release_inputs

DEPENDENCY_LOCKS = {
    "server_macos_arm64_py314": (
        "docs/release/locks/0.1.0/pylock.server-macos-arm64-py314.toml",
        "locks/pylock.server-macos-arm64-py314.toml",
    ),
    "dev_macos_arm64_py314": (
        "docs/release/locks/0.1.0/pylock.dev-macos-arm64-py314.toml",
        "locks/pylock.dev-macos-arm64-py314.toml",
    ),
}


@dataclass(frozen=True, slots=True)
class LockSnapshot:
    lock: dict[str, object]
    currentness_sha256: str
    source_roots: tuple[Path, ...]
    artifact_root: Path


def create_compatibility_lock(
    output: Path,
    *,
    runtime_pin: str,
    ollama_provider_repository: Path,
    ollama_provider_pin: str,
    openai_provider_repository: Path,
    openai_provider_pin: str,
    public_text_link_filter_repository: Path,
    public_text_link_filter_pin: str,
    agentic_engine_repository: Path,
    agentic_engine_pin: str,
    memory_repository: Path,
    memory_pin: str,
    macos_computer_repository: Path,
    macos_computer_pin: str,
    spatial_local_lexical_repository: Path,
    spatial_local_lexical_pin: str,
    artifact_directory: Path,
    ollama_base_url: str,
    inference_model_id: str,
    embedding_source_model_id: str,
    embedding_target_model_id: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
) -> Path:
    """Derive every coordinate twice and publish one canonical absent lock file."""

    capture_arguments = {
        "build_profile": build_profile,
        "runtime_pin": runtime_pin,
        "ollama_provider_repository": ollama_provider_repository,
        "ollama_provider_pin": ollama_provider_pin,
        "openai_provider_repository": openai_provider_repository,
        "openai_provider_pin": openai_provider_pin,
        "public_text_link_filter_repository": public_text_link_filter_repository,
        "public_text_link_filter_pin": public_text_link_filter_pin,
        "agentic_engine_repository": agentic_engine_repository,
        "agentic_engine_pin": agentic_engine_pin,
        "memory_repository": memory_repository,
        "memory_pin": memory_pin,
        "macos_computer_repository": macos_computer_repository,
        "macos_computer_pin": macos_computer_pin,
        "spatial_local_lexical_repository": spatial_local_lexical_repository,
        "spatial_local_lexical_pin": spatial_local_lexical_pin,
        "artifact_directory": artifact_directory,
        "ollama_base_url": ollama_base_url,
        "inference_model_id": inference_model_id,
        "embedding_source_model_id": embedding_source_model_id,
        "embedding_target_model_id": embedding_target_model_id,
    }
    first = _capture_lock_snapshot(**capture_arguments)
    destination = _canonical_lock_output(
        output,
        forbidden_roots=first.source_roots + (first.artifact_root,),
    )
    lock_bytes = canonical_json_bytes(first.lock)
    with LockPublication(destination, lock_bytes) as publication:
        _validate_exact_lock_file(
            publication.validation_path, expected_bytes=lock_bytes, build_profile=build_profile
        )
        second = _capture_lock_snapshot(**capture_arguments)
        if (
            canonical_json_bytes(second.lock) != lock_bytes
            or second.currentness_sha256 != first.currentness_sha256
            or second.source_roots != first.source_roots
            or second.artifact_root != first.artifact_root
        ):
            raise ReleaseValidationError("release lock inputs changed during construction")
        _validate_exact_lock_file(
            publication.validation_path, expected_bytes=lock_bytes, build_profile=build_profile
        )
        publication.publish_or_recognize()
        try:
            _validate_exact_lock_file(
                destination, expected_bytes=lock_bytes, build_profile=build_profile
            )
        except ReleaseValidationError as exc:
            raise ReleaseValidationError(
                "compatibility lock was published but failed final validation; "
                "preserve it and treat it as unqualified"
            ) from exc
    return destination


def _capture_lock_snapshot(
    *,
    runtime_pin: str,
    ollama_provider_repository: Path,
    ollama_provider_pin: str,
    openai_provider_repository: Path,
    openai_provider_pin: str,
    public_text_link_filter_repository: Path,
    public_text_link_filter_pin: str,
    agentic_engine_repository: Path,
    agentic_engine_pin: str,
    memory_repository: Path,
    memory_pin: str,
    macos_computer_repository: Path,
    macos_computer_pin: str,
    spatial_local_lexical_repository: Path,
    spatial_local_lexical_pin: str,
    artifact_directory: Path,
    ollama_base_url: str,
    inference_model_id: str,
    embedding_source_model_id: str,
    embedding_target_model_id: str,
    build_profile: BuildProfile = BuildProfile.ORIGINAL,
) -> LockSnapshot:
    repositories = _capture_repositories(
        runtime_pin=runtime_pin,
        ollama_provider_repository=ollama_provider_repository,
        ollama_provider_pin=ollama_provider_pin,
        openai_provider_repository=openai_provider_repository,
        openai_provider_pin=openai_provider_pin,
        public_text_link_filter_repository=public_text_link_filter_repository,
        public_text_link_filter_pin=public_text_link_filter_pin,
        agentic_engine_repository=agentic_engine_repository,
        agentic_engine_pin=agentic_engine_pin,
        memory_repository=memory_repository,
        memory_pin=memory_pin,
        macos_computer_repository=macos_computer_repository,
        macos_computer_pin=macos_computer_pin,
        spatial_local_lexical_repository=spatial_local_lexical_repository,
        spatial_local_lexical_pin=spatial_local_lexical_pin,
    )
    validate_release_inputs(runtime_pin=runtime_pin, build_profile=build_profile)
    source_roots = tuple(dict.fromkeys(repository.root for repository in repositories.values()))
    artifacts_root = _canonical_artifact_directory(
        artifact_directory,
        forbidden_roots=source_roots,
    )
    with tempfile.TemporaryDirectory(prefix="branespace-lock-catalog-") as temporary:
        workspace = Path(temporary).resolve(strict=True)
        os.chmod(workspace, 0o700)
        catalogs = capture_catalogs(repositories, workspace=workspace)
    _verify_provider_snapshot_coordinates(repositories, catalogs=catalogs)
    artifact_records, artifact_currentness = _capture_artifacts(
        artifacts_root,
        runtime_pin=runtime_pin,
    )
    core = repositories["core"]
    dependency_locks = _capture_dependency_locks(core)
    source_pins = {
        role: repository.source_pin.as_dict() for role, repository in repositories.items()
    }
    operator_documents = _capture_operator_documents(core, source_pins, build_profile=build_profile)
    host = _capture_qualified_host()
    ollama = capture_ollama(
        base_url=ollama_base_url,
        inference_model_id=inference_model_id,
        embedding_source_model_id=embedding_source_model_id,
        embedding_target_model_id=embedding_target_model_id,
    )
    lock = {
        "schema_id": "branespace.release_compatibility_lock.v1",
        "schema_version": 1,
        "release": {
            "product": "branespace",
            "version": CORE_VERSION,
            "channel": "stable",
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "support_envelope": build_profile.envelope,
        },
        "source_pins": source_pins,
        "catalogs": catalogs.catalogs,
        "plugins": catalogs.plugins,
        "provider_sidecars": catalogs.sidecars,
        "memory_candidate_probe": {
            "memory_plugin_id": "ai.branespace.memory.local_vector",
            "memory_recall_provider_id": "ai.branespace.memory.local_vector.recall",
            "memory_observe_provider_id": "ai.branespace.memory.local_vector.observe",
            "memory_scope_id": "memory.scope.default",
        },
        "dependency_locks": dependency_locks,
        "operator_documents": operator_documents,
        "qualified_host": host,
        "ollama": ollama.ollama,
        "models": ollama.models,
        "artifacts": artifact_records,
    }
    currentness = {
        "source_roots": [path.as_posix() for path in source_roots],
        "source_pins": lock["source_pins"],
        "catalogs": catalogs.catalogs,
        "plugins": catalogs.plugins,
        "provider_sidecars": catalogs.sidecars,
        "dependency_locks": dependency_locks,
        "operator_documents": operator_documents,
        "qualified_host": host,
        "artifacts": artifact_currentness,
        "ollama": ollama.currentness,
    }
    return LockSnapshot(
        lock=lock,
        currentness_sha256=_digest(canonical_json_bytes(currentness)),
        source_roots=source_roots,
        artifact_root=artifacts_root,
    )


def _capture_repositories(
    *,
    runtime_pin: str,
    ollama_provider_repository: Path,
    ollama_provider_pin: str,
    openai_provider_repository: Path,
    openai_provider_pin: str,
    public_text_link_filter_repository: Path,
    public_text_link_filter_pin: str,
    agentic_engine_repository: Path,
    agentic_engine_pin: str,
    memory_repository: Path,
    memory_pin: str,
    macos_computer_repository: Path,
    macos_computer_pin: str,
    spatial_local_lexical_repository: Path,
    spatial_local_lexical_pin: str,
) -> dict[str, ExactRepository]:
    repositories = exact_clean_repositories(
        {
            "core": (REPOSITORY_ROOT, runtime_pin),
            "ollama_provider": (ollama_provider_repository, ollama_provider_pin),
            "openai_provider": (openai_provider_repository, openai_provider_pin),
            "public_text_link_filter": (
                public_text_link_filter_repository,
                public_text_link_filter_pin,
            ),
            "agentic_engine": (agentic_engine_repository, agentic_engine_pin),
            "memory": (memory_repository, memory_pin),
            "macos_computer_resource": (macos_computer_repository, macos_computer_pin),
            "spatial_local_lexical": (spatial_local_lexical_repository, spatial_local_lexical_pin),
        }
    )
    projects = tuple(repository.project_root for repository in repositories.values())
    roots = tuple(dict.fromkeys(repository.root for repository in repositories.values()))
    if len(set(projects)) != len(projects) or _paths_overlap(projects) or _paths_overlap(roots):
        raise ReleaseValidationError("release source projects must be distinct and disjoint")
    return repositories


def _verify_provider_snapshot_coordinates(
    repositories: dict[str, ExactRepository],
    *,
    catalogs: CatalogCapture,
) -> None:
    core = repositories["core"]
    for snapshot, repository_role, plugin_role in (
        ("provider.ollama", "ollama_provider", "ollama"),
        ("provider.openai", "openai_provider", "openai"),
    ):
        provider = repositories[repository_role]
        coordinates = verify_provider_snapshot_provenance(
            runtime_repository=core.root,
            runtime_pin=core.commit,
            snapshot=snapshot,
            provider_repository=provider.project_root,
            provider_pin=provider.commit,
        ).public_mapping()
        plugin = catalogs.plugins.get(plugin_role)
        if type(plugin) is not dict or any(
            plugin.get(name) != value for name, value in coordinates.items()
        ):
            raise ReleaseValidationError(
                "provider snapshot provenance differs from its release catalog coordinate"
            )


def _capture_dependency_locks(core: ExactRepository) -> dict[str, object]:
    result: dict[str, object] = {}
    for role, (source, destination) in DEPENDENCY_LOCKS.items():
        pinned = read_pinned_file(core, PurePosixPath(source))
        if pinned.executable:
            raise ReleaseValidationError("a dependency lock is executable in Git")
        result[role] = {"bundle_path": destination, "sha256": _digest(pinned.contents)}
    return result


def _capture_operator_documents(
    core: ExactRepository, source_pins: dict, *, build_profile: BuildProfile = BuildProfile.ORIGINAL
) -> dict[str, object]:
    result: dict[str, object] = {}
    documents = HOTFIX5_DOCUMENTS if build_profile is BuildProfile.HOTFIX_5 else BUNDLE_DOCUMENTS
    for source, (role, destination) in documents.items():
        pinned = read_pinned_file(core, PurePosixPath(source))
        if pinned.executable or role in result:
            raise ReleaseValidationError("the operator document inventory is invalid")
        if role == "official_plugin_inventory":
            validate_official_inventory(pinned.contents, source_pins)
        result[role] = {"bundle_path": destination, "sha256": _digest(pinned.contents)}
    return result


def _capture_artifacts(
    directory: Path,
    *,
    runtime_pin: str,
) -> tuple[dict[str, object], dict[str, object]]:
    expected_names = {
        f"branespace-{CORE_VERSION}-py3-none-any.whl",
        f"branespace-{CORE_VERSION}.tar.gz",
        "SHA256SUMS",
    }
    try:
        directory_identity = _file_identity(directory.stat(follow_symlinks=False))
        entries = tuple(directory.iterdir())
    except OSError as exc:
        raise ReleaseValidationError("artifact directory is unavailable") from exc
    if {entry.name for entry in entries} != expected_names or any(
        entry.is_symlink() or not entry.is_file() for entry in entries
    ):
        raise ReleaseValidationError("artifact directory is not the exact release inventory")
    artifacts = ReleaseArtifacts(
        directory=directory,
        wheel=directory / f"branespace-{CORE_VERSION}-py3-none-any.whl",
        sdist=directory / f"branespace-{CORE_VERSION}.tar.gz",
        checksums=directory / "SHA256SUMS",
    )
    source_payloads = release_source_payloads_from_git(runtime_pin)
    validate_wheel(artifacts.wheel, source_payloads=source_payloads)
    validate_sdist(artifacts.sdist, source_payloads=source_payloads)
    validate_checksums(artifacts)
    captured: dict[str, tuple[bytes, tuple[int, ...]]] = {}
    for role, path in (
        ("core_wheel", artifacts.wheel),
        ("core_sdist", artifacts.sdist),
        ("checksums", artifacts.checksums),
    ):
        contents = read_regular_input(path, label=role)
        status = path.stat(follow_symlinks=False)
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_uid != os.geteuid()
            or stat.S_IMODE(status.st_mode) != 0o600
            or status.st_nlink != 1
        ):
            raise ReleaseValidationError("release artifact file identity is unsafe")
        captured[role] = (contents, _file_identity(status))
    expected_checksums = (
        f"{_plain_digest(captured['core_wheel'][0])}  {artifacts.wheel.name}\n"
        f"{_plain_digest(captured['core_sdist'][0])}  {artifacts.sdist.name}\n"
    ).encode("ascii")
    if captured["checksums"][0] != expected_checksums:
        raise ReleaseValidationError("artifact checksum snapshot differs from its archives")
    validate_wheel(artifacts.wheel, source_payloads=source_payloads)
    validate_sdist(artifacts.sdist, source_payloads=source_payloads)
    validate_checksums(artifacts)
    for role, path in (
        ("core_wheel", artifacts.wheel),
        ("core_sdist", artifacts.sdist),
        ("checksums", artifacts.checksums),
    ):
        final_contents = read_regular_input(path, label=role)
        final_status = path.stat(follow_symlinks=False)
        if (final_contents, _file_identity(final_status)) != captured[role]:
            raise ReleaseValidationError("release artifacts changed during inspection")
    try:
        final_entries = tuple(directory.iterdir())
        final_directory_identity = _file_identity(directory.stat(follow_symlinks=False))
    except OSError as exc:
        raise ReleaseValidationError("artifact directory changed during inspection") from exc
    if (
        {entry.name for entry in final_entries} != expected_names
        or any(entry.is_symlink() or not entry.is_file() for entry in final_entries)
        or final_directory_identity != directory_identity
    ):
        raise ReleaseValidationError("artifact directory changed during inspection")
    records = {
        "core_wheel": {
            "bundle_path": f"artifacts/{artifacts.wheel.name}",
            "sha256": _digest(captured["core_wheel"][0]),
        },
        "core_sdist": {
            "bundle_path": f"artifacts/{artifacts.sdist.name}",
            "sha256": _digest(captured["core_sdist"][0]),
        },
    }
    currentness: dict[str, object] = {
        role: {"sha256": _digest(contents), "identity": list(identity)}
        for role, (contents, identity) in captured.items()
    }
    currentness["directory_identity"] = list(directory_identity)
    return records, currentness


def _capture_qualified_host() -> dict[str, object]:
    build = _run_text(("/usr/bin/sw_vers", "-buildVersion"), label="macOS build")
    pip = _run_text(
        (sys.executable, "-B", "-m", "pip", "--version"),
        label="qualified pip",
    )
    match = re.fullmatch(r"pip ([^ ]+) from .+ \(python [^)]+\)\n?", pip)
    if match is None:
        raise ReleaseValidationError("qualified pip version output is invalid")
    return {
        "operating_system": "macos" if sys.platform == "darwin" else sys.platform,
        "operating_system_version": platform.mac_ver()[0],
        "operating_system_build": build.strip(),
        "architecture": platform.machine(),
        "python_implementation": platform.python_implementation(),
        "python_version": platform.python_version(),
        "pip_version": match.group(1),
    }


def _run_text(command: tuple[str, ...], *, label: str) -> str:
    return run_captured_process_text(
        command,
        cwd=REPOSITORY_ROOT,
        environment=sanitized_release_environment(),
        timeout_seconds=30,
        label=f"{label} inspection",
        maximum_bytes=64 * 1024,
        capture_stderr=True,
    )


def _canonical_artifact_directory(
    path: Path,
    *,
    forbidden_roots: tuple[Path, ...],
) -> Path:
    expanded = path.expanduser()
    if expanded.is_symlink() or not expanded.is_dir():
        raise ReleaseValidationError("artifact directory is unavailable")
    try:
        root = expanded.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("artifact directory is unavailable") from exc
    status = root.stat(follow_symlinks=False)
    if (
        root != expanded.absolute()
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) != 0o700
    ):
        raise ReleaseValidationError("artifact directory identity is unsafe")
    if any(_overlap(root, forbidden) for forbidden in forbidden_roots):
        raise ReleaseValidationError("artifact directory must be outside every source repository")
    return root


def _canonical_lock_output(
    path: Path,
    *,
    forbidden_roots: tuple[Path, ...],
) -> Path:
    expanded = path.expanduser()
    if expanded.name in {"", ".", ".."}:
        raise ReleaseValidationError("compatibility lock output has an unsafe name")
    try:
        parent = expanded.parent.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError("compatibility lock output parent is unavailable") from exc
    output = parent / expanded.name
    pending = output.with_name(f".{output.name}.pending")
    if any(
        _overlap(candidate, forbidden)
        for candidate in (output, pending)
        for forbidden in forbidden_roots
    ):
        raise ReleaseValidationError(
            "compatibility lock output must be outside all source and artifact roots"
        )
    return output


def _validate_exact_lock_file(
    path: Path, *, expected_bytes: bytes, build_profile: BuildProfile = BuildProfile.ORIGINAL
) -> None:
    try:
        loaded = load_compatibility_lock(path)
        four_role = load_four_role_lock(path, build_profile=build_profile)
    except (CompatibilityLockError, FourRoleAcceptanceError) as exc:
        raise ReleaseValidationError("constructed compatibility lock is invalid") from exc
    found = read_regular_input(path, label="compatibility lock")
    expected_digest = _digest(expected_bytes)
    if (
        found != expected_bytes
        or canonical_json_bytes(loaded) != expected_bytes
        or four_role.sha256 != expected_digest
    ):
        raise ReleaseValidationError("compatibility lock changed during validation")


def _paths_overlap(paths: tuple[Path, ...]) -> bool:
    return any(
        _overlap(left, right) for index, left in enumerate(paths) for right in paths[index + 1 :]
    )


def _overlap(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def _file_identity(status: os.stat_result) -> tuple[int, ...]:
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


def _plain_digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _digest(contents: bytes) -> str:
    return f"sha256:{_plain_digest(contents)}"


__all__ = ("LockSnapshot", "create_compatibility_lock")
