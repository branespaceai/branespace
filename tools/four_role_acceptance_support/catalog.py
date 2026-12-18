"""Exact pin, host, Ollama, workspace, and source-catalog preflight."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from tools.compatibility.compatibility_lock import CompatibilityLockError, catalog_tree_sha256
from tools.four_role_acceptance_support.base import (
    AGENTIC_PLUGIN_ID,
    COMPUTER_PLUGIN_ID,
    CORE_PLUGIN_DIRECTORIES,
    INFERENCE_MODEL_DIGEST,
    INFERENCE_MODEL_ID,
    MAX_CAPTURE_BYTES,
    MEMORY_PLUGIN_ID,
    OLLAMA_PLUGIN_ID,
    PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
    SHA256_PATTERN,
    TARGET_EMBEDDING_DIMENSIONS,
    TARGET_EMBEDDING_MODEL_DIGEST,
    TARGET_EMBEDDING_MODEL_ID,
    AcceptanceConfig,
    CatalogEvidence,
    FourRoleAcceptanceError,
    PluginSourceEvidence,
    RepositoryPin,
    http_json,
    require_unpadded_identifier,
    required_mapping,
    run_process,
    subprocess_env,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.source_coordinates import (
    COMPACTION_PLUGIN_ID,
    COMPACTION_PROJECT,
    compaction_source_subpath,
)
from tools.release_foundation.trusted_tools import trusted_git_executable
from tools.release_support.identity import QUALIFIED_MACOS_BUILD, QUALIFIED_MACOS_VERSION

OLLAMA_CLIENT_EXECUTABLE = Path("/Applications/Ollama.app/Contents/Resources/ollama")
MAX_EXECUTABLE_BYTES = 512 * 1024 * 1024
# Git applies the launcher umask to materialized worktree entries. The checkout
# is enclosed by the private acceptance workspace, so normalize only the Git
# children while retaining the operator's restrictive parent umask.
_MATERIALIZATION_CHILD_UMASK = 0o022


@dataclass(frozen=True, slots=True)
class OllamaClientSnapshot:
    identity: tuple[int, ...]
    sha256: str


@contextmanager
def isolated_workspace(*, configured: str | None, keep: bool) -> Iterator[Path]:
    if configured is None:
        workspace = Path(tempfile.mkdtemp(prefix="branespace-four-role-")).resolve()
    else:
        requested = Path(configured).expanduser()
        if requested.exists() or requested.is_symlink():
            raise FourRoleAcceptanceError("Configured workspace must not already exist.")
        requested.mkdir(mode=0o700, parents=True)
        workspace = requested.resolve()
    try:
        os.chmod(workspace, 0o700)
        yield workspace
    finally:
        if not keep:
            _remove_new_workspace(workspace)


def _remove_new_workspace(workspace: Path) -> None:
    try:
        for directory, _, _ in os.walk(workspace):
            os.chmod(directory, 0o700)
        shutil.rmtree(workspace)
    except OSError as exc:
        raise FourRoleAcceptanceError("Isolated workspace cleanup failed.") from exc


def _repository_pins(config: AcceptanceConfig) -> dict[str, RepositoryPin]:
    return {
        "core": config.core,
        "ollama_provider": config.ollama_provider,
        "public_text_link_filter": config.public_text_link_filter,
        "agentic_engine": config.agentic_engine,
        "memory": config.memory,
        "computer": config.computer,
    }


def verify_all_repository_pins(config: AcceptanceConfig) -> None:
    # Each scan covers the whole checkout, including siblings outside a role's subpath.
    checked: dict[Path, str] = {}
    for pin in _repository_pins(config).values():
        if pin.repository not in checked:
            verify_repository_pin(pin)
            checked[pin.repository] = pin.expected_commit
        elif checked[pin.repository] != pin.expected_commit:
            raise FourRoleAcceptanceError("One checkout has conflicting source pins.")


def verify_repository_pin(pin: RepositoryPin) -> None:
    try:
        verify_exact_pinned_worktree(pin.repository, pin.expected_commit, pin.role)
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError(
            f"{pin.role} qualified checkout is not exactly clean."
        ) from exc


def materialize_clean_checkouts(config: AcceptanceConfig) -> AcceptanceConfig:
    verify_all_repository_pins(config)
    try:
        git = trusted_git_executable()
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Trusted system Git is unavailable.") from exc
    checkout_root = config.workspace / "checkouts"
    checkout_root.mkdir(mode=0o700)
    clone = [git, "-c", "fetch.fsckObjects=true", "clone", "--quiet", "--no-local", "--no-checkout"]
    replacements: dict[str, RepositoryPin] = {}
    projects: dict[Path, Path] = {}
    for field_name, pin in _repository_pins(config).items():
        # Share the pinned source checkout. Each role stages its own catalog.
        if pin.source_subpath != "." and pin.repository in projects:
            replacements[field_name] = replace(pin, repository=projects[pin.repository])
            continue
        destination = checkout_root / field_name
        run_process(
            [*clone, str(pin.repository), str(destination)],
            cwd=config.workspace,
            label=f"{pin.role} clean checkout materialization",
            child_umask=_MATERIALIZATION_CHILD_UMASK,
        )
        run_process(
            [git, "checkout", "--quiet", "--detach", pin.expected_commit],
            cwd=destination,
            label=f"{pin.role} exact checkout materialization",
            child_umask=_MATERIALIZATION_CHILD_UMASK,
        )
        if pin.source_subpath != ".":
            projects[pin.repository] = destination
        replacements[field_name] = replace(pin, repository=destination)
    qualified = replace(config, **replacements)
    verify_all_repository_pins(qualified)
    return qualified


def stage_catalog(config: AcceptanceConfig) -> CatalogEvidence:
    config.release_catalogs.mkdir(mode=0o700)
    role_roots = {
        role: config.release_catalogs / role
        for role in (
            "core",
            "ollama_provider",
            "public_text_link_filter",
            "agentic_engine",
            "memory",
            "macos_computer_resource",
        )
    }
    for root in role_roots.values():
        root.mkdir(mode=0o700)
    staged: list[PluginSourceEvidence] = []
    for dirname in CORE_PLUGIN_DIRECTORIES:
        staged.append(
            stage_manifest_plugin(
                pin=config.core,
                source_relative=PurePosixPath("plugins") / dirname,
                destination=role_roots["core"] / dirname,
                expected_id=f"ai.branespace.{dirname}",
            )
        )
    staged.append(
        stage_manifest_plugin(
            pin=config.ollama_provider,
            source_relative=PurePosixPath("."),
            destination=role_roots["ollama_provider"] / "provider.ollama",
            expected_id=OLLAMA_PLUGIN_ID,
        )
    )
    staged.append(
        stage_manifest_plugin(
            pin=config.public_text_link_filter,
            source_relative=PurePosixPath("."),
            destination=role_roots["public_text_link_filter"] / "provider.public_text_link_filter",
            expected_id=PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
        )
    )
    staged.append(
        stage_manifest_plugin(
            pin=config.agentic_engine,
            source_relative=PurePosixPath("."),
            destination=role_roots["agentic_engine"] / "agentic_engine",
            expected_id=AGENTIC_PLUGIN_ID,
        )
    )
    staged.append(
        stage_manifest_plugin(
            pin=config.memory,
            source_relative=PurePosixPath("."),
            destination=role_roots["memory"] / "memory",
            expected_id=MEMORY_PLUGIN_ID,
        )
    )
    staged.append(
        stage_manifest_plugin(
            pin=config.computer,
            source_relative=PurePosixPath("plugins/provider.computer.local_macos"),
            destination=role_roots["macos_computer_resource"] / "provider.computer.local_macos",
            expected_id=COMPUTER_PLUGIN_ID,
        )
    )
    agentic = config.agentic_engine
    staged.append(
        stage_manifest_plugin(
            pin=replace(agentic, source_subpath=compaction_source_subpath(agentic.source_subpath)),
            source_relative=PurePosixPath("."),
            destination=role_roots["agentic_engine"] / COMPACTION_PROJECT,
            expected_id=COMPACTION_PLUGIN_ID,
        )
    )
    staged_ids = tuple(item.plugin_id for item in staged)
    if len(staged_ids) != len(set(staged_ids)):
        raise FourRoleAcceptanceError("Staged catalog contains a duplicate plugin identity.")
    role_digests = current_role_catalog_digests(config)
    _assemble_runtime_catalog(config=config, role_roots=role_roots)
    return CatalogEvidence(
        combined_tree_sha256=_catalog_tree_sha256(config.catalog),
        role_tree_sha256=role_digests,
        plugin_sources=tuple(staged),
    )


def _assemble_runtime_catalog(
    *,
    config: AcceptanceConfig,
    role_roots: Mapping[str, Path],
) -> None:
    config.catalog.mkdir(mode=0o700)
    for root in role_roots.values():
        for source in sorted(root.iterdir()):
            shutil.copytree(source, config.catalog / source.name)


def _catalog_tree_sha256(root: Path) -> str:
    try:
        return catalog_tree_sha256(root)
    except CompatibilityLockError as exc:
        raise FourRoleAcceptanceError("Staged catalog tree is invalid.") from exc


def current_role_catalog_digests(config: AcceptanceConfig) -> tuple[tuple[str, str], ...]:
    return tuple(
        (role, _catalog_tree_sha256(config.release_catalogs / role))
        for role in (
            "core",
            "ollama_provider",
            "public_text_link_filter",
            "agentic_engine",
            "memory",
            "macos_computer_resource",
        )
    )


def current_runtime_catalog_digest(config: AcceptanceConfig) -> str:
    return _catalog_tree_sha256(config.catalog)


def stage_manifest_plugin(
    *,
    pin: RepositoryPin,
    source_relative: PurePosixPath,
    destination: Path,
    expected_id: str,
) -> PluginSourceEvidence:
    source_relative = safe_manifest_source_root(source_relative)
    manifest_bytes = read_pinned_regular_file(
        pin,
        source_relative / "plugin.json",
    )
    manifest = decode_json_object(manifest_bytes)
    if manifest.get("id") != expected_id:
        raise FourRoleAcceptanceError("A staged plugin has the wrong identity.")
    plugin_version = require_unpadded_identifier(
        manifest.get("version"),
        label="plugin version",
    )
    declared = ["plugin.json"]
    for field_name in ("runtime_artifacts", "migrations"):
        values = manifest.get(field_name, [])
        if type(values) is not list or any(type(value) is not str for value in values):
            raise FourRoleAcceptanceError("A staged plugin has invalid artifact declarations.")
        declared.extend(values)
    if len(declared) != len(set(declared)):
        raise FourRoleAcceptanceError("A staged plugin repeats an artifact declaration.")
    destination.mkdir(mode=0o700)
    for relative in declared:
        safe_relative = safe_manifest_relative_path(relative)
        target = destination.joinpath(*safe_relative.parts)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(read_pinned_regular_file(pin, source_relative / safe_relative))
        os.chmod(target, 0o600)
    actual = {
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if path.is_file()
    }
    if actual != set(declared):
        raise FourRoleAcceptanceError("Staged plugin artifact whitelist is not exact.")
    return PluginSourceEvidence(
        plugin_id=expected_id,
        plugin_version=plugin_version,
        source_manifest_sha256="sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
    )


def safe_manifest_source_root(value: PurePosixPath) -> PurePosixPath:
    if value == PurePosixPath("."):
        return value
    return safe_manifest_relative_path(value.as_posix())


def decode_json_object(value: bytes) -> dict[str, object]:
    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = item
        return result

    try:
        decoded = json.loads(
            value.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise FourRoleAcceptanceError("A pinned plugin manifest is invalid.") from exc
    return required_mapping(decoded, "pinned plugin manifest")


def read_pinned_regular_file(pin: RepositoryPin, relative: PurePosixPath) -> bytes:
    relative = safe_manifest_relative_path(relative.as_posix())
    relative = safe_manifest_source_root(PurePosixPath(pin.source_subpath)) / relative
    tree = _run_git_bytes(
        pin,
        ["ls-tree", "-z", pin.expected_commit, "--", relative.as_posix()],
        label="pinned catalog mode inspection",
    )
    records = tuple(item for item in tree.split(b"\0") if item)
    if len(records) != 1:
        raise FourRoleAcceptanceError("A declared plugin artifact is absent from its exact pin.")
    try:
        metadata, encoded_path = records[0].split(b"\t", 1)
        mode, kind, _object_id = metadata.split(b" ", 2)
        decoded_path = encoded_path.decode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise FourRoleAcceptanceError("Pinned catalog metadata is invalid.") from exc
    if mode not in {b"100644", b"100755"} or kind != b"blob" or decoded_path != relative.as_posix():
        raise FourRoleAcceptanceError("A declared plugin artifact is not a regular pinned file.")
    return _run_git_bytes(
        pin,
        ["cat-file", "blob", f"{pin.expected_commit}:{relative.as_posix()}"],
        label="pinned catalog artifact read",
    )


def _run_git_bytes(pin: RepositoryPin, args: list[str], *, label: str) -> bytes:
    try:
        git = trusted_git_executable()
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("Trusted system Git is unavailable.") from exc
    try:
        completed = run_captured_process_result(
            (git, *args),
            cwd=pin.repository,
            environment=subprocess_env(),
            timeout_seconds=30,
            label=label,
            maximum_stdout_bytes=MAX_CAPTURE_BYTES,
            maximum_stderr_bytes=MAX_CAPTURE_BYTES,
        )
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError(f"{label} could not complete.") from exc
    if completed.returncode != 0 or completed.stderr:
        raise FourRoleAcceptanceError(f"{label} failed.")
    return completed.stdout


def validate_ollama_client_executable(
    *,
    expected_path: str,
    expected_sha256: str,
    expected_snapshot: OllamaClientSnapshot | None = None,
) -> OllamaClientSnapshot:
    if expected_path != OLLAMA_CLIENT_EXECUTABLE.as_posix():
        raise FourRoleAcceptanceError("The Ollama client path does not match the lock.")
    descriptor = -1
    try:
        named_before = OLLAMA_CLIENT_EXECUTABLE.lstat()
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(OLLAMA_CLIENT_EXECUTABLE, flags)
        before = os.fstat(descriptor)
        if before.st_size < 0 or before.st_size > MAX_EXECUTABLE_BYTES:
            raise FourRoleAcceptanceError("The Ollama client executable is too large.")
        digest = hashlib.sha256()
        size = 0
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_EXECUTABLE_BYTES:
                raise FourRoleAcceptanceError("The Ollama client executable is too large.")
            digest.update(chunk)
        after = os.fstat(descriptor)
        named_after = OLLAMA_CLIENT_EXECUTABLE.lstat()
    except FourRoleAcceptanceError:
        raise
    except OSError as exc:
        raise FourRoleAcceptanceError("The Ollama client executable is unavailable.") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    identity = _file_identity(before)
    snapshot = OllamaClientSnapshot(
        identity=identity,
        sha256=f"sha256:{digest.hexdigest()}",
    )
    if (
        _file_identity(named_before) != identity
        or _file_identity(named_after) != identity
        or _file_identity(after) != identity
        or stat.S_ISLNK(named_before.st_mode)
        or not stat.S_ISREG(named_before.st_mode)
        or named_before.st_uid != os.geteuid()
        or named_before.st_nlink != 1
        or stat.S_IMODE(named_before.st_mode) & 0o022
        or not stat.S_IMODE(named_before.st_mode) & 0o111
        or size != named_before.st_size
        or snapshot.sha256 != expected_sha256
        or (expected_snapshot is not None and snapshot != expected_snapshot)
    ):
        raise FourRoleAcceptanceError("The Ollama client executable does not match the lock.")
    return snapshot


def _file_identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_uid,
        value.st_gid,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def safe_manifest_relative_path(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        not value
        or value != value.strip()
        or path.is_absolute()
        or value != path.as_posix()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise FourRoleAcceptanceError("Plugin artifact path is unsafe.")
    return path


@contextmanager
def private_ollama_client_environment(
    config: AcceptanceConfig,
) -> Iterator[dict[str, str]]:
    """Provide Ollama one private HOME outside every qualified source checkout."""

    home = config.workspace / "ollama-client-home"
    try:
        home.mkdir(mode=0o700)
        before = home.lstat()
    except OSError as exc:
        raise FourRoleAcceptanceError("The private Ollama client home is unavailable.") from exc
    if (
        not stat.S_ISDIR(before.st_mode)
        or stat.S_IMODE(before.st_mode) != 0o700
        or before.st_uid != os.geteuid()
        or home.resolve() != home
        or home.is_relative_to(config.core.repository)
        or home.is_relative_to(config.agentic_engine.repository)
        or home.is_relative_to(config.memory.repository)
        or home.is_relative_to(config.computer.repository)
    ):
        raise FourRoleAcceptanceError("The private Ollama client home is unsafe.")
    identity = (
        before.st_dev,
        before.st_ino,
        before.st_uid,
        before.st_gid,
        stat.S_IMODE(before.st_mode),
    )
    environment = subprocess_env()
    environment["HOME"] = str(home)
    try:
        yield environment
    finally:
        try:
            after = home.lstat()
        except OSError as exc:
            raise FourRoleAcceptanceError(
                "The private Ollama client home changed during inspection."
            ) from exc
        current = (
            after.st_dev,
            after.st_ino,
            after.st_uid,
            after.st_gid,
            stat.S_IMODE(after.st_mode),
        )
        if not stat.S_ISDIR(after.st_mode) or current != identity:
            raise FourRoleAcceptanceError(
                "The private Ollama client home changed during inspection."
            )


def preflight_runtime(
    config: AcceptanceConfig,
    *,
    expected_ollama_client_version: str,
    expected_ollama_server_version: str,
    expected_ollama_client_path: str,
    expected_ollama_client_sha256: str,
    expected_source_dimensions: int,
    expected_target_dimensions: int,
) -> tuple[int, int, OllamaClientSnapshot]:
    ollama_snapshot = validate_ollama_client_executable(
        expected_path=expected_ollama_client_path,
        expected_sha256=expected_ollama_client_sha256,
    )
    host = run_process(
        [
            str(config.python),
            "-I",
            "-B",
            "-c",
            (
                "import json,platform,sys;"
                "print(json.dumps([platform.python_implementation(),sys.platform,platform.machine(),"
                "list(sys.version_info[:3]),platform.mac_ver()[0]]))"
            ),
        ],
        cwd=config.core.repository,
        label="qualified Python inspection",
    )
    try:
        host_identity = json.loads(host.stdout)
    except json.JSONDecodeError as exc:
        raise FourRoleAcceptanceError("Qualified Python inspection was invalid.") from exc
    if host_identity != ["CPython", "darwin", "arm64", [3, 14, 5], QUALIFIED_MACOS_VERSION]:
        raise FourRoleAcceptanceError(
            f"The live gate requires macOS {QUALIFIED_MACOS_VERSION} arm64 with CPython 3.14.5."
        )
    build = run_process(
        ["/usr/bin/sw_vers", "-buildVersion"],
        cwd=config.core.repository,
        label="qualified macOS build inspection",
    ).stdout.strip()
    if build != QUALIFIED_MACOS_BUILD:
        raise FourRoleAcceptanceError(
            f"The live gate requires macOS build {QUALIFIED_MACOS_BUILD}."
        )
    pip = run_process(
        [str(config.python), "-I", "-B", "-m", "pip", "--version"],
        cwd=config.core.repository,
        label="qualified pip inspection",
    ).stdout
    if not pip.startswith("pip 26.1.1 "):
        raise FourRoleAcceptanceError("The live gate requires pip 26.1.1.")

    with private_ollama_client_environment(config) as ollama_environment:
        ollama_client = run_process(
            [expected_ollama_client_path, "--version"],
            cwd=config.core.repository,
            label="qualified Ollama client inspection",
            environment=ollama_environment,
        )
    versions = set(
        re.findall(
            r"(?:client version is|ollama version is) ([0-9A-Za-z][0-9A-Za-z.+_-]*)",
            ollama_client.stdout + ollama_client.stderr,
        )
    )
    if versions != {expected_ollama_client_version}:
        raise FourRoleAcceptanceError("The Ollama client version does not match the lock.")
    server = http_json("GET", f"{config.ollama_base_url}/api/version", timeout=30)
    server_body = required_mapping(server.body, "Ollama server version")
    if server.status != 200 or server_body != {"version": expected_ollama_server_version}:
        raise FourRoleAcceptanceError("The Ollama server version does not match the lock.")

    inventory = ollama_inventory(config.ollama_base_url)
    requirements = (
        (INFERENCE_MODEL_ID, INFERENCE_MODEL_DIGEST, "completion"),
        (config.source_embedding_model_id, config.source_embedding_model_digest, "embedding"),
        (TARGET_EMBEDDING_MODEL_ID, TARGET_EMBEDDING_MODEL_DIGEST, "embedding"),
    )
    dimensions: dict[str, int] = {}
    for model_id, expected_digest, capability in requirements:
        if inventory.get(model_id) != expected_digest:
            raise FourRoleAcceptanceError("A required Ollama model digest does not match.")
        show = http_json(
            "POST",
            f"{config.ollama_base_url}/api/show",
            body={"model": model_id},
            timeout=30,
        )
        show_body = required_mapping(show.body, "Ollama show response")
        capabilities = show_body.get("capabilities")
        if show.status != 200 or type(capabilities) is not list or capability not in capabilities:
            raise FourRoleAcceptanceError("A required Ollama model capability is unavailable.")
        if capability == "embedding":
            dimensions[model_id] = ollama_embedding_dimensions(show_body)
    source_dimensions = dimensions[config.source_embedding_model_id]
    target_dimensions = dimensions[TARGET_EMBEDDING_MODEL_ID]
    if (
        source_dimensions != expected_source_dimensions
        or target_dimensions != expected_target_dimensions
        or target_dimensions != TARGET_EMBEDDING_DIMENSIONS
    ):
        raise FourRoleAcceptanceError("The Ollama embedding dimensions do not match the lock.")
    if (
        validate_ollama_client_executable(
            expected_path=expected_ollama_client_path,
            expected_sha256=expected_ollama_client_sha256,
        )
        != ollama_snapshot
    ):
        raise FourRoleAcceptanceError("The Ollama client changed during preflight.")
    return source_dimensions, target_dimensions, ollama_snapshot


def ollama_inventory(base_url: str) -> dict[str, str]:
    result = http_json("GET", f"{base_url}/api/tags", timeout=30)
    body = required_mapping(result.body, "Ollama inventory")
    models = body.get("models")
    if result.status != 200 or type(models) is not list:
        raise FourRoleAcceptanceError("Local Ollama inventory is unavailable.")
    inventory: dict[str, str] = {}
    for item in models:
        record = required_mapping(item, "Ollama model record")
        model_id = record.get("model")
        digest = record.get("digest")
        if (
            type(model_id) is not str
            or type(digest) is not str
            or SHA256_PATTERN.fullmatch(digest) is None
            or model_id in inventory
        ):
            raise FourRoleAcceptanceError("Local Ollama inventory contains an invalid record.")
        inventory[model_id] = digest
    return inventory


def ollama_embedding_dimensions(show: Mapping[str, object]) -> int:
    model_info = show.get("model_info")
    if type(model_info) is not dict:
        raise FourRoleAcceptanceError("Ollama embedding model metadata is unavailable.")
    candidates = {
        value
        for key, value in model_info.items()
        if type(key) is str
        and key.endswith(".embedding_length")
        and type(value) is int
        and 1 <= value <= 8_192
    }
    if len(candidates) != 1:
        raise FourRoleAcceptanceError("Ollama embedding dimensions are ambiguous.")
    return candidates.pop()


__all__ = (
    "isolated_workspace",
    "materialize_clean_checkouts",
    "ollama_embedding_dimensions",
    "ollama_inventory",
    "preflight_runtime",
    "current_role_catalog_digests",
    "current_runtime_catalog_digest",
    "read_pinned_regular_file",
    "safe_manifest_relative_path",
    "stage_catalog",
    "stage_manifest_plugin",
    "verify_all_repository_pins",
    "verify_repository_pin",
)
