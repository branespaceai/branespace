"""Closed release-bundle construction from immutable Git and artifact inputs."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_AUDIT_BUNDLE_PATH,
    ACCEPTANCE_AUDIT_SOURCE_PATH,
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    EXPECTED_CATALOG_PLUGIN_DIRECTORIES,
    CompatibilityLockError,
    acceptance_gate_names,
    canonical_json_bytes,
    catalog_tree_sha256,
    load_acceptance_audit,
    load_acceptance_procedures,
    load_compatibility_lock,
    validate_acceptance_evidence,
)
from tools.compatibility.compatibility_lock import (
    verify_bundle as verify_closed_bundle,
)
from tools.four_role_acceptance_support.acceptance_lock import load_four_role_lock
from tools.four_role_acceptance_support.base import FourRoleAcceptanceError
from tools.release_foundation.bundle_io import (
    canonical_absent_output as _canonical_absent_output,
)
from tools.release_foundation.bundle_io import (
    canonical_evidence_directory as _canonical_evidence_directory,
)
from tools.release_foundation.bundle_io import (
    canonical_existing_bundle_root as _canonical_existing_bundle_root,
)
from tools.release_foundation.bundle_io import (
    canonical_external_input_directory as _canonical_external_input_directory,
)
from tools.release_foundation.bundle_io import (
    git_bytes as _git_bytes,
)
from tools.release_foundation.bundle_io import (
    git_text as _git_text,
)
from tools.release_foundation.bundle_io import (
    read_pinned_file as _read_pinned_file,
)
from tools.release_foundation.bundle_io import (
    read_regular_input as _read_regular_input,
)
from tools.release_foundation.bundle_io import (
    resolve_under as _resolve_under,
)
from tools.release_foundation.bundle_io import (
    safe_relative as _safe_relative,
)
from tools.release_foundation.bundle_io import (
    write_file as _write_file,
)
from tools.release_foundation.bundle_io import (
    write_file_at as _write_file_at,
)
from tools.release_foundation.publication import (
    fsync_directory_tree,
    publish_directory_no_replace,
)
from tools.release_foundation.repository import (
    verify_exact_pinned_worktree,
)
from tools.release_support.archives import (
    release_source_payloads_from_git,
    sha256_file,
    validate_sdist,
    validate_wheel,
)
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError
from tools.release_support.inputs import validate_release_inputs
from tools.release_support.smoke import artifacts_from_directory

CORE_CATALOG_PLUGINS = (
    ("core.models", "ai.branespace.core.models"),
    ("core.agent_runtime", "ai.branespace.core.agent_runtime"),
    ("core.memory", "ai.branespace.core.memory"),
    ("core.computer_resources", "ai.branespace.core.computer_resources"),
    ("core.spatial_semantics", "ai.branespace.core.spatial_semantics"),
)
BUNDLE_DOCUMENTS = {
    "docs/release/runbooks/0.1.0rc1-release-notes.md": (
        "changelog",
        "docs/release/0.1.0rc1-release-notes.md",
    ),
    ".github/SECURITY.md": ("security_policy", ".github/SECURITY.md"),
    "docs/release/runbooks/0.1.0rc1-support-envelope.md": (
        "support_policy",
        "docs/release/0.1.0rc1-support-envelope.md",
    ),
    "docs/release/README.md": ("release_readme", "docs/release/README.md"),
    "docs/release/runbooks/0.1.0rc1-backup-restore-rollback.md": (
        "backup_restore_rollback",
        "docs/release/0.1.0rc1-backup-restore-rollback.md",
    ),
    "docs/release/runbooks/0.1.0rc1-compatibility-lock-and-bundle.md": (
        "compatibility_lock_and_bundle",
        "docs/release/0.1.0rc1-compatibility-lock-and-bundle.md",
    ),
    "docs/release/runbooks/0.1.0rc1-installation-and-verification.md": (
        "installation_and_verification",
        "docs/release/0.1.0rc1-installation-and-verification.md",
    ),
    "docs/release/runbooks/0.1.0rc1-operator-recovery.md": (
        "operator_recovery",
        "docs/release/0.1.0rc1-operator-recovery.md",
    ),
    "docs/release/0.1.0rc1-web-shell-integration-v1.md": (
        "web_shell_integration",
        "docs/release/0.1.0rc1-web-shell-integration-v1.md",
    ),
    "docs/release/schemas/compatibility-lock-v1.schema.json": (
        "compatibility_lock_schema",
        "docs/release/schemas/compatibility-lock-v1.schema.json",
    ),
    "docs/release/schemas/acceptance-audit-v1.schema.json": (
        "acceptance_audit_schema",
        "docs/release/schemas/acceptance-audit-v1.schema.json",
    ),
    "docs/release/schemas/release-tag-receipt-v1.schema.json": (
        "release_tag_receipt_schema",
        "docs/release/schemas/release-tag-receipt-v1.schema.json",
    ),
    "docs/release/qualification/0.1.0rc1-acceptance-procedures.json": (
        "acceptance_procedure_registry",
        "docs/release/0.1.0rc1-acceptance-procedures.json",
    ),
    "docs/release/qualification/0.1.0rc1-production-release-convergence.md": (
        "subgoal4_release_plan",
        "docs/release/0.1.0rc1-production-release-convergence.md",
    ),
    "tests/fixtures/governance/web_shell_presenter_proof_v1.json": (
        "web_shell_presenter_proof_vector",
        "tests/fixtures/governance/web_shell_presenter_proof_v1.json",
    ),
}
CLOSEOUT_DOCUMENT = (
    ACCEPTANCE_AUDIT_SOURCE_PATH,
    ACCEPTANCE_AUDIT_BUNDLE_PATH,
)
CLOSEOUT_DIFF_ALLOWLIST = frozenset(
    {
        "docs/release/locks/compatibility-lock.json",
        CLOSEOUT_DOCUMENT[0],
    }
)


@dataclass(frozen=True, slots=True)
class BundleRepository:
    role: str
    root: Path
    commit: str


def construct_release_bundle(
    output_directory: Path,
    *,
    runtime_pin: str,
    compatibility_lock: Path,
    artifact_directory: Path,
    evidence_directory: Path,
    closeout: BundleRepository,
    ollama_provider: BundleRepository,
    openai_provider: BundleRepository,
    public_text_link_filter: BundleRepository,
    agentic_engine: BundleRepository,
    memory: BundleRepository,
    macos_computer: BundleRepository,
    spatial_local_lexical: BundleRepository,
) -> Path:
    """Construct, self-verify, and atomically publish one exact closed bundle."""
    validate_release_inputs(runtime_pin=runtime_pin)
    lock, lock_bytes = _load_lock(compatibility_lock)
    _require_pin(lock, "core", runtime_pin)
    plugin_repositories = (
        ollama_provider,
        openai_provider,
        public_text_link_filter,
        agentic_engine,
        memory,
        macos_computer,
        spatial_local_lexical,
    )
    for repository in plugin_repositories:
        _require_pin(lock, repository.role, repository.commit)
    if closeout.role != "closeout":
        raise ReleaseValidationError("closeout repository role is invalid")
    validate_closeout_derivation(closeout, runtime_pin=runtime_pin)
    pinned_lock = _read_pinned_file(
        closeout,
        PurePosixPath("docs/release/locks/compatibility-lock.json"),
    )
    if pinned_lock != lock_bytes:
        raise ReleaseValidationError("compatibility lock is not the exact closeout Git blob")
    _validate_bundle_path_topology(lock)
    for repository in plugin_repositories:
        _validate_repository(repository)
    core = BundleRepository("core", REPOSITORY_ROOT, runtime_pin)
    _validate_repository(core)
    source_roots = tuple(
        repository.root.resolve() for repository in (core, closeout, *plugin_repositories)
    )
    artifact_directory = _canonical_external_input_directory(
        artifact_directory,
        label="artifact",
        forbidden_roots=source_roots,
    )
    evidence_directory = _canonical_external_input_directory(
        evidence_directory,
        label="acceptance evidence",
        forbidden_roots=source_roots,
    )
    if (
        artifact_directory == evidence_directory
        or artifact_directory in evidence_directory.parents
        or evidence_directory in artifact_directory.parents
    ):
        raise ReleaseValidationError("artifact and evidence directories must be disjoint")
    output = _canonical_absent_output(
        output_directory,
        forbidden_roots=source_roots + (artifact_directory, evidence_directory),
    )
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.stage-", dir=output.parent))
    os.chmod(stage, 0o700)
    try:
        _populate_bundle(
            stage,
            lock=lock,
            lock_bytes=lock_bytes,
            artifact_directory=artifact_directory,
            evidence_directory=evidence_directory,
            repositories={
                "core": core,
                "closeout": closeout,
                "ollama_provider": ollama_provider,
                "openai_provider": openai_provider,
                "public_text_link_filter": public_text_link_filter,
                "agentic_engine": agentic_engine,
                "memory": memory,
                "macos_computer_resource": macos_computer,
                "spatial_local_lexical": spatial_local_lexical,
            },
        )
        try:
            verified = verify_closed_bundle(stage)
        except CompatibilityLockError as exc:
            raise ReleaseValidationError(f"constructed release bundle is invalid: {exc}") from exc
        _require_pin(verified, "core", runtime_pin)
        _require_exact_bundle_lock(stage, verified, expected=lock_bytes)
        validate_release_inputs(runtime_pin=runtime_pin)
        validate_closeout_derivation(closeout, runtime_pin=runtime_pin)
        for repository in plugin_repositories:
            _validate_repository(repository)
        fsync_directory_tree(stage)
        try:
            final_stage_lock = verify_closed_bundle(stage)
        except CompatibilityLockError as exc:
            raise ReleaseValidationError(
                f"release bundle changed before publication: {exc}"
            ) from exc
        _require_pin(final_stage_lock, "core", runtime_pin)
        _require_exact_bundle_lock(stage, final_stage_lock, expected=lock_bytes)
        publish_directory_no_replace(stage, output)
        try:
            published_lock = verify_closed_bundle(output)
        except CompatibilityLockError as exc:
            raise ReleaseValidationError(
                "release bundle was published but failed its final integrity check; "
                "preserve it and treat it as unqualified"
            ) from exc
        _require_pin(published_lock, "core", runtime_pin)
        _require_exact_bundle_lock(output, published_lock, expected=lock_bytes)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return output


def verify_qualified_release_bundle(
    root: Path,
    *,
    runtime_pin: str,
    closeout: BundleRepository,
    ollama_provider_root: Path,
    openai_provider_root: Path,
    public_text_link_filter_root: Path,
    agentic_engine_root: Path,
    memory_root: Path,
    macos_computer_root: Path,
    spatial_local_lexical_root: Path,
) -> dict[str, object]:
    """Prove a closed bundle against R, K, and every external Git object."""

    if closeout.role != "closeout":
        raise ReleaseValidationError("closeout repository role is invalid")
    validate_closeout_derivation(closeout, runtime_pin=runtime_pin)
    try:
        lock = verify_closed_bundle(root)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"release bundle is invalid: {exc}") from exc
    _require_pin(lock, "core", runtime_pin)
    _validate_bundle_path_topology(lock)
    canonical_root = _canonical_existing_bundle_root(root)
    lock_bytes = _read_regular_input(
        canonical_root / "compatibility-lock.json",
        label="bundled compatibility lock",
    )
    pinned_lock = _read_pinned_file(
        closeout,
        PurePosixPath("docs/release/locks/compatibility-lock.json"),
    )
    if lock_bytes != pinned_lock or lock_bytes != canonical_json_bytes(lock):
        raise ReleaseValidationError("bundle lock is not the exact closeout Git blob")
    repositories = {
        "core": BundleRepository("core", REPOSITORY_ROOT, runtime_pin),
        "closeout": closeout,
        "ollama_provider": BundleRepository(
            "ollama_provider",
            ollama_provider_root,
            _pin(lock, "ollama_provider"),
        ),
        "openai_provider": BundleRepository(
            "openai_provider",
            openai_provider_root,
            _pin(lock, "openai_provider"),
        ),
        "public_text_link_filter": BundleRepository(
            "public_text_link_filter",
            public_text_link_filter_root,
            _pin(lock, "public_text_link_filter"),
        ),
        "agentic_engine": BundleRepository(
            "agentic_engine",
            agentic_engine_root,
            _pin(lock, "agentic_engine"),
        ),
        "memory": BundleRepository("memory", memory_root, _pin(lock, "memory")),
        "macos_computer_resource": BundleRepository(
            "macos_computer_resource",
            macos_computer_root,
            _pin(lock, "macos_computer_resource"),
        ),
        "spatial_local_lexical": BundleRepository(
            "spatial_local_lexical",
            spatial_local_lexical_root,
            _pin(lock, "spatial_local_lexical"),
        ),
    }
    for repository in repositories.values():
        _validate_repository(repository)
    _verify_bundle_sources(canonical_root, lock=lock, repositories=repositories)
    validate_closeout_derivation(closeout, runtime_pin=runtime_pin)
    try:
        final_lock = verify_closed_bundle(canonical_root)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"release bundle changed during qualification: {exc}") from exc
    if canonical_json_bytes(final_lock) != lock_bytes:
        raise ReleaseValidationError("release bundle lock changed during qualification")
    return lock


def _verify_bundle_sources(
    root: Path,
    *,
    lock: Mapping[str, object],
    repositories: Mapping[str, BundleRepository],
) -> None:
    _verify_dependency_lock_sources(root, lock=lock, core=repositories["core"])
    _verify_operator_document_sources(root, lock=lock, repositories=repositories)
    _verify_closeout_audit_source(root, closeout=repositories["closeout"])
    with tempfile.TemporaryDirectory(prefix="branespace-bundle-source-proof-") as temporary:
        proof = Path(temporary).resolve(strict=True)
        _stage_catalogs(proof, lock=lock, repositories=repositories)
        _verify_core_archives(root, proof=proof, lock=lock)


def _verify_closeout_audit_source(root: Path, *, closeout: BundleRepository) -> None:
    bundled = _read_regular_input(
        root / CLOSEOUT_DOCUMENT[1],
        label="bundled acceptance audit",
    )
    pinned = _read_pinned_file(closeout, PurePosixPath(CLOSEOUT_DOCUMENT[0]))
    if bundled != pinned:
        raise ReleaseValidationError("acceptance audit is not the exact closeout Git blob")


def _verify_dependency_lock_sources(
    root: Path,
    *,
    lock: Mapping[str, object],
    core: BundleRepository,
) -> None:
    records = _mapping(lock["dependency_locks"], label="dependency_locks")
    sources = {
        "server_macos_arm64_py314": "docs/release/locks/pylock.server-macos-arm64-py314.toml",
        "dev_macos_arm64_py314": "docs/release/locks/pylock.dev-macos-arm64-py314.toml",
    }
    for role, source in sources.items():
        record = _mapping(records[role], label=f"dependency_locks.{role}")
        bundled = _read_bundle_record(root, record, label=role)
        pinned = _read_pinned_file(core, PurePosixPath(source))
        if bundled != pinned:
            raise ReleaseValidationError(f"{role} is not the exact runtime Git blob")


def _verify_operator_document_sources(
    root: Path,
    *,
    lock: Mapping[str, object],
    repositories: Mapping[str, BundleRepository],
) -> None:
    records = _mapping(lock["operator_documents"], label="operator_documents")
    expected_roles = {role for role, _destination in BUNDLE_DOCUMENTS.values()}
    if set(records) != expected_roles:
        raise ReleaseValidationError("compatibility lock operator-document roles are invalid")
    for source, (role, destination) in BUNDLE_DOCUMENTS.items():
        record = _mapping(records[role], label=f"operator_documents.{role}")
        if record["bundle_path"] != destination:
            raise ReleaseValidationError(f"{role} bundle path breaks the operator-document set")
        bundled = _read_bundle_record(root, record, label=role)
        pinned = _read_pinned_file(repositories["core"], PurePosixPath(source))
        if bundled != pinned:
            raise ReleaseValidationError(f"{role} is not the exact runtime Git blob")


def _verify_core_archives(
    root: Path,
    *,
    proof: Path,
    lock: Mapping[str, object],
) -> None:
    records = _mapping(lock["artifacts"], label="artifacts")
    source_payloads = release_source_payloads_from_git(_pin(lock, "core"))
    paths: dict[str, Path] = {}
    for role in ("core_wheel", "core_sdist"):
        record = _mapping(records[role], label=f"artifacts.{role}")
        relative = _safe_relative(record["bundle_path"])
        name = PurePosixPath(relative).name
        contents = _read_bundle_record(root, record, label=role)
        destination = proof / "artifacts" / name
        _write_file_at(destination.parent, destination.name, contents)
        paths[role] = destination
    validate_wheel(paths["core_wheel"], source_payloads=source_payloads)
    validate_sdist(paths["core_sdist"], source_payloads=source_payloads)


def _read_bundle_record(
    root: Path,
    record: Mapping[str, object],
    *,
    label: str,
) -> bytes:
    relative = _safe_relative(record["bundle_path"])
    contents = _read_regular_input(_resolve_under(root, relative), label=label)
    _require_bytes_digest(contents, record["sha256"], label=label)
    return contents


def _populate_bundle(
    stage: Path,
    *,
    lock: dict[str, object],
    lock_bytes: bytes,
    artifact_directory: Path,
    evidence_directory: Path,
    repositories: Mapping[str, BundleRepository],
) -> None:
    _write_file(stage, "compatibility-lock.json", lock_bytes)
    _stage_core_artifacts(stage, lock=lock, artifact_directory=artifact_directory)
    _stage_dependency_locks(stage, lock=lock, core=repositories["core"])
    _stage_catalogs(stage, lock=lock, repositories=repositories)
    documents = _mapping(lock["operator_documents"], label="operator_documents")
    expected_roles = {role for role, _destination in BUNDLE_DOCUMENTS.values()}
    if set(documents) != expected_roles:
        raise ReleaseValidationError("compatibility lock operator-document roles are invalid")
    for source, (role, destination) in BUNDLE_DOCUMENTS.items():
        record = _mapping(documents[role], label=f"operator_documents.{role}")
        if record["bundle_path"] != destination:
            raise ReleaseValidationError(f"{role} bundle path breaks the operator-document set")
        contents = _read_pinned_file(repositories["core"], PurePosixPath(source))
        _require_bytes_digest(contents, record["sha256"], label=role)
        _write_file(stage, destination, contents)
    _stage_acceptance_material(
        stage,
        lock=lock,
        evidence_directory=evidence_directory,
        closeout=repositories["closeout"],
    )
    _write_bundle_checksums(stage)


def _stage_acceptance_material(
    stage: Path,
    *,
    lock: Mapping[str, object],
    evidence_directory: Path,
    closeout: BundleRepository,
) -> None:
    audit_bytes = _read_pinned_file(closeout, PurePosixPath(CLOSEOUT_DOCUMENT[0]))
    _write_file(stage, CLOSEOUT_DOCUMENT[1], audit_bytes)
    try:
        audit = load_acceptance_audit(stage / CLOSEOUT_DOCUMENT[1], lock=lock)
        procedures = load_acceptance_procedures(stage / ACCEPTANCE_PROCEDURES_BUNDLE_PATH)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"closeout acceptance material is invalid: {exc}") from exc
    source_root = _canonical_evidence_directory(evidence_directory)
    expected_names = {f"{gate_id}.json" for gate_id in acceptance_gate_names()}
    try:
        found_names = {
            path.name for path in source_root.iterdir() if path.is_file() and not path.is_symlink()
        }
        all_names = {path.name for path in source_root.iterdir()}
    except OSError as exc:
        raise ReleaseValidationError("acceptance evidence directory is unavailable") from exc
    if found_names != expected_names or all_names != expected_names:
        raise ReleaseValidationError(
            "acceptance evidence directory is not the exact gate inventory"
        )
    for gate_id in acceptance_gate_names():
        source = source_root / f"{gate_id}.json"
        contents = _read_regular_input(source, label=f"{gate_id} acceptance evidence")
        destination = f"evidence/{gate_id}.json"
        _write_file(stage, destination, contents)
        try:
            validate_acceptance_evidence(
                stage / destination,
                lock=lock,
                audit=audit,
                procedures=procedures,
                gate_id=gate_id,
            )
        except CompatibilityLockError as exc:
            raise ReleaseValidationError(
                f"{gate_id} acceptance evidence is invalid: {exc}"
            ) from exc


def _stage_core_artifacts(
    stage: Path,
    *,
    lock: Mapping[str, object],
    artifact_directory: Path,
) -> None:
    runtime_pin = _pin(lock, "core")
    source_payloads = release_source_payloads_from_git(runtime_pin)
    artifacts = artifacts_from_directory(artifact_directory)
    wheel_bytes = _read_regular_input(artifacts.wheel, label="core_wheel")
    sdist_bytes = _read_regular_input(artifacts.sdist, label="core_sdist")
    checksum_bytes = _read_regular_input(artifacts.checksums, label="core artifact checksums")
    expected_checksums = (
        f"{hashlib.sha256(wheel_bytes).hexdigest()}  {artifacts.wheel.name}\n"
        f"{hashlib.sha256(sdist_bytes).hexdigest()}  {artifacts.sdist.name}\n"
    ).encode("ascii")
    if checksum_bytes != expected_checksums:
        raise ReleaseValidationError("Core artifact SHA256SUMS does not match its inputs")
    records = _mapping(lock["artifacts"], label="artifacts")
    staged: dict[str, Path] = {}
    for role, source, contents in (
        ("core_wheel", artifacts.wheel, wheel_bytes),
        ("core_sdist", artifacts.sdist, sdist_bytes),
    ):
        record = _mapping(records[role], label=f"artifacts.{role}")
        _require_bytes_digest(contents, record["sha256"], label=role)
        relative = _safe_relative(record["bundle_path"])
        if PurePosixPath(relative).name != source.name:
            raise ReleaseValidationError(f"{role} bundle filename differs from the artifact")
        _write_file(stage, relative, contents)
        staged[role] = _resolve_under(stage, relative)
    validate_wheel(staged["core_wheel"], source_payloads=source_payloads)
    validate_sdist(staged["core_sdist"], source_payloads=source_payloads)


def _stage_dependency_locks(
    stage: Path,
    *,
    lock: Mapping[str, object],
    core: BundleRepository,
) -> None:
    records = _mapping(lock["dependency_locks"], label="dependency_locks")
    sources = {
        "server_macos_arm64_py314": "docs/release/locks/pylock.server-macos-arm64-py314.toml",
        "dev_macos_arm64_py314": "docs/release/locks/pylock.dev-macos-arm64-py314.toml",
    }
    for role, source_relative in sources.items():
        contents = _read_pinned_file(core, PurePosixPath(source_relative))
        record = _mapping(records[role], label=f"dependency_locks.{role}")
        _require_bytes_digest(contents, record["sha256"], label=role)
        _write_file(stage, _safe_relative(record["bundle_path"]), contents)


def _stage_catalogs(
    stage: Path,
    *,
    lock: Mapping[str, object],
    repositories: Mapping[str, BundleRepository],
) -> None:
    catalogs = _mapping(lock["catalogs"], label="catalogs")
    plugins = _mapping(lock["plugins"], label="plugins")
    seen_ids: set[str] = set()
    core_root = _catalog_root(stage, catalogs, "core")
    for directory, plugin_id in CORE_CATALOG_PLUGINS:
        _stage_manifest_plugin(
            repository=repositories["core"],
            source_root=PurePosixPath("plugins") / directory,
            destination=core_root / directory,
            expected_plugin_id=plugin_id,
            locked_plugin=None,
            seen_ids=seen_ids,
        )
    external = (
        ("ollama_provider", PurePosixPath("."), "ollama"),
        ("openai_provider", PurePosixPath("."), "openai"),
        (
            "public_text_link_filter",
            PurePosixPath("."),
            "public_text_link_filter",
        ),
        ("agentic_engine", PurePosixPath("."), "agentic_engine"),
        ("memory", PurePosixPath("."), "memory"),
        (
            "macos_computer_resource",
            PurePosixPath("plugins/provider.computer.local_macos"),
            "macos_computer_resource",
        ),
        (
            "spatial_local_lexical",
            PurePosixPath("."),
            "spatial_local_lexical",
        ),
    )
    for catalog_role, source_root, plugin_role in external:
        _stage_manifest_plugin(
            repository=repositories[catalog_role],
            source_root=source_root,
            destination=(
                _catalog_root(stage, catalogs, catalog_role)
                / EXPECTED_CATALOG_PLUGIN_DIRECTORIES[catalog_role][0]
            ),
            expected_plugin_id=str(_mapping(plugins[plugin_role], label=plugin_role)["plugin_id"]),
            locked_plugin=plugins[plugin_role],
            seen_ids=seen_ids,
        )
    for role in (
        "core",
        "ollama_provider",
        "openai_provider",
        "public_text_link_filter",
        "agentic_engine",
        "memory",
        "macos_computer_resource",
        "spatial_local_lexical",
    ):
        record = _mapping(catalogs[role], label=f"catalogs.{role}")
        root = _resolve_under(stage, _safe_relative(record["bundle_path"]))
        if catalog_tree_sha256(root) != record["tree_sha256"]:
            raise ReleaseValidationError(f"constructed {role} catalog digest differs from the lock")


def _stage_manifest_plugin(
    *,
    repository: BundleRepository,
    source_root: PurePosixPath,
    destination: Path,
    expected_plugin_id: str,
    locked_plugin: object | None,
    seen_ids: set[str],
) -> None:
    manifest_bytes = _read_pinned_file(repository, source_root / "plugin.json")
    manifest = _strict_json_object(manifest_bytes, label="plugin manifest")
    plugin_id = manifest.get("id")
    version = manifest.get("version")
    if plugin_id != expected_plugin_id or type(version) is not str or not version:
        raise ReleaseValidationError("a pinned catalog manifest has the wrong identity")
    if plugin_id in seen_ids:
        raise ReleaseValidationError("pinned catalogs contain a duplicate plugin identity")
    seen_ids.add(plugin_id)
    if locked_plugin is not None:
        record = _mapping(locked_plugin, label=f"plugins.{plugin_id}")
        if record["plugin_id"] != plugin_id or record["plugin_version"] != version:
            raise ReleaseValidationError("a pinned plugin identity differs from the lock")
        _require_bytes_digest(
            manifest_bytes,
            record["source_manifest_sha256"],
            label=f"{plugin_id} manifest",
        )
    declared = ["plugin.json"]
    for field in ("runtime_artifacts", "migrations"):
        values = manifest.get(field, [])
        if type(values) is not list or any(type(value) is not str for value in values):
            raise ReleaseValidationError("a pinned plugin has invalid artifact declarations")
        declared.extend(values)
    if len(declared) != len(set(declared)):
        raise ReleaseValidationError("a pinned plugin repeats an artifact declaration")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    for relative in declared:
        safe = _safe_relative(relative)
        _write_file_at(
            destination,
            safe,
            _read_pinned_file(repository, source_root / PurePosixPath(safe)),
        )


def _catalog_root(stage: Path, catalogs: Mapping[str, object], role: str) -> Path:
    record = _mapping(catalogs[role], label=f"catalogs.{role}")
    root = _resolve_under(stage, _safe_relative(record["bundle_path"]))
    if root.exists() or root.is_symlink():
        raise ReleaseValidationError("release catalog bundle paths overlap")
    root.mkdir(mode=0o700, parents=True)
    return root


def _write_bundle_checksums(root: Path) -> None:
    lines: list[str] = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        if relative == "SHA256SUMS":
            raise ReleaseValidationError("release bundle checksum path already exists")
        lines.append(f"{sha256_file(path)}  {relative}\n")
    _write_file(root, "SHA256SUMS", "".join(lines).encode("ascii"))


def _load_lock(path: Path) -> tuple[dict[str, object], bytes]:
    contents = _read_regular_input(path, label="compatibility lock")
    try:
        lock = load_compatibility_lock(path)
    except CompatibilityLockError as exc:
        raise ReleaseValidationError(f"compatibility lock is invalid: {exc}") from exc
    if contents != canonical_json_bytes(lock):
        raise ReleaseValidationError("compatibility lock changed while it was validated")
    try:
        four_role = load_four_role_lock(path)
    except FourRoleAcceptanceError as exc:
        raise ReleaseValidationError(
            "compatibility lock is not the exact four-role profile"
        ) from exc
    expected = f"sha256:{hashlib.sha256(contents).hexdigest()}"
    if four_role.sha256 != expected:
        raise ReleaseValidationError("compatibility lock changed during four-role validation")
    return lock, contents


def _require_pin(lock: Mapping[str, object], role: str, expected: str) -> None:
    found = _pin(lock, role)
    if found != expected:
        raise ReleaseValidationError(
            f"{role} source pin differs from the explicit bundle pin: "
            f"expected {expected}, found {found}"
        )


def _require_exact_bundle_lock(
    root: Path,
    lock: Mapping[str, object],
    *,
    expected: bytes,
) -> None:
    raw = _read_regular_input(root / "compatibility-lock.json", label="bundled lock")
    if raw != expected or canonical_json_bytes(lock) != expected:
        raise ReleaseValidationError("release bundle does not contain the authoritative lock bytes")


def _validate_bundle_path_topology(lock: Mapping[str, object]) -> None:
    try:
        evidence_paths = [f"evidence/{gate_id}.json" for gate_id in acceptance_gate_names()]
    except CompatibilityLockError as exc:
        raise ReleaseValidationError("acceptance evidence inventory is unavailable") from exc
    paths = [
        "compatibility-lock.json",
        "SHA256SUMS",
        ACCEPTANCE_AUDIT_BUNDLE_PATH,
        *evidence_paths,
    ]
    catalogs = _mapping(lock["catalogs"], label="catalogs")
    paths.extend(
        _safe_relative(_mapping(catalogs[role], label=f"catalogs.{role}")["bundle_path"])
        for role in catalogs
        if role != "digest_protocol"
    )
    for section_name in ("dependency_locks", "artifacts", "operator_documents"):
        section = _mapping(lock[section_name], label=section_name)
        paths.extend(
            _safe_relative(_mapping(record, label=section_name)["bundle_path"])
            for record in section.values()
        )
    if len(paths) != len(set(paths)):
        raise ReleaseValidationError("release bundle paths are not unique")
    parsed = tuple(PurePosixPath(path) for path in paths)
    for index, left in enumerate(parsed):
        for right in parsed[index + 1 :]:
            if (
                left.parts == right.parts[: len(left.parts)]
                or right.parts == left.parts[: len(right.parts)]
            ):
                raise ReleaseValidationError("release bundle paths overlap by ancestry")


def _pin(lock: Mapping[str, object], role: str) -> str:
    pins = _mapping(lock["source_pins"], label="source_pins")
    pin = _mapping(pins[role], label=f"source_pins.{role}")
    commit = pin["commit"]
    if type(commit) is not str:
        raise ReleaseValidationError("compatibility lock contains an invalid source pin")
    return commit


def _validate_repository(repository: BundleRepository) -> None:
    root = repository.root.expanduser()
    if root.is_symlink() or not root.is_dir():
        raise ReleaseValidationError(f"{repository.role} repository is unavailable")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{repository.role} repository is unavailable") from exc
    found_root = _git_text(resolved, "rev-parse", "--show-toplevel")
    try:
        canonical_found = Path(found_root).resolve(strict=True)
    except OSError as exc:
        raise ReleaseValidationError(f"{repository.role} Git root is unavailable") from exc
    if canonical_found != resolved:
        raise ReleaseValidationError(f"{repository.role} path is not its Git root")
    _git_bytes(resolved, "cat-file", "-e", f"{repository.commit}^{{commit}}")


def validate_clean_repository_pin(repository: BundleRepository) -> None:
    """Require one checkout to be clean at the exact named commit."""
    verify_exact_pinned_worktree(
        repository.root,
        repository.commit,
        f"{repository.role} repository",
    )


def validate_closeout_derivation(
    closeout: BundleRepository,
    *,
    runtime_pin: str,
) -> None:
    """Require clean K to descend from R with exactly the two closeout files."""
    validate_clean_repository_pin(closeout)
    if closeout.commit == runtime_pin:
        raise ReleaseValidationError("closeout K must be a distinct descendant of runtime R")
    root = closeout.root.resolve()
    runtime_tree, _ = _raw_commit_coordinates(root, runtime_pin)
    closeout_tree, closeout_parents = _raw_commit_coordinates(root, closeout.commit)
    if closeout_parents != (runtime_pin,):
        raise ReleaseValidationError("closeout K must be the single direct child of runtime R")
    runtime_entries = _raw_tree_entries(root, runtime_tree)
    closeout_entries = _raw_tree_entries(root, closeout_tree)
    changed = frozenset(
        path
        for path in runtime_entries.keys() | closeout_entries.keys()
        if runtime_entries.get(path) != closeout_entries.get(path)
    )
    if changed != CLOSEOUT_DIFF_ALLOWLIST:
        raise ReleaseValidationError(
            "closeout K changes files outside the exact closeout allowlist"
        )
    for path in CLOSEOUT_DIFF_ALLOWLIST:
        if path in runtime_entries or closeout_entries.get(path, ())[:2] != ("100644", "blob"):
            raise ReleaseValidationError("closeout K does not add both canonical closeout files")


def _raw_commit_coordinates(repository: Path, commit: str) -> tuple[str, tuple[str, ...]]:
    raw = _git_bytes(repository, "cat-file", "commit", commit)
    if len(raw) > 1024 * 1024 or b"\0" in raw or b"\r" in raw:
        raise ReleaseValidationError("release commit object is malformed")
    header, separator, _message = raw.partition(b"\n\n")
    if not separator:
        raise ReleaseValidationError("release commit object has no canonical header")
    lines = header.split(b"\n")
    try:
        trees = tuple(line[5:].decode("ascii") for line in lines if line.startswith(b"tree "))
        parents = tuple(line[7:].decode("ascii") for line in lines if line.startswith(b"parent "))
    except UnicodeError as exc:
        raise ReleaseValidationError("release commit coordinates are not ASCII") from exc
    if (
        not lines
        or not lines[0].startswith(b"tree ")
        or len(trees) != 1
        or any(
            len(value) != 40 or any(c not in "0123456789abcdef" for c in value)
            for value in (*trees, *parents)
        )
    ):
        raise ReleaseValidationError("release commit coordinates are malformed")
    return trees[0], parents


def _raw_tree_entries(
    repository: Path,
    tree: str,
) -> dict[str, tuple[str, str, str]]:
    records = tuple(
        record
        for record in _git_bytes(
            repository,
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            tree,
        ).split(b"\0")
        if record
    )
    entries: dict[str, tuple[str, str, str]] = {}
    for record in records:
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, kind, object_id = metadata.decode("ascii").split(" ")
            path = _safe_relative(encoded_path.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise ReleaseValidationError("release tree metadata is malformed") from exc
        if path in entries or mode not in {"100644", "100755"} or kind != "blob":
            raise ReleaseValidationError("release tree contains an unsupported entry")
        if len(object_id) != 40 or any(c not in "0123456789abcdef" for c in object_id):
            raise ReleaseValidationError("release tree contains an invalid object id")
        entries[path] = (mode, kind, object_id)
    return entries


def read_pinned_file(repository: BundleRepository, relative: PurePosixPath) -> bytes:
    """Read one bounded regular file directly from an exact Git object."""
    return _read_pinned_file(repository, relative)


def _strict_json_object(contents: bytes, *, label: str) -> dict[str, object]:
    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise ReleaseValidationError(f"{label} is not strict JSON") from exc
    if type(value) is not dict:
        raise ReleaseValidationError(f"{label} must be one JSON object")
    return value


def _require_bytes_digest(contents: bytes, expected: object, *, label: str) -> None:
    found = f"sha256:{hashlib.sha256(contents).hexdigest()}"
    if expected != found:
        raise ReleaseValidationError(f"{label} digest differs from the compatibility lock")


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if type(value) is not dict:
        raise ReleaseValidationError(f"{label} must be an object")
    return value


__all__: Sequence[str] = (
    "BundleRepository",
    "construct_release_bundle",
    "read_pinned_file",
    "validate_closeout_derivation",
    "validate_clean_repository_pin",
    "verify_qualified_release_bundle",
)
