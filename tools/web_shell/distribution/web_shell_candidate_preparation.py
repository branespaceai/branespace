#!/usr/bin/env python3
"""Prepare one initial strict Web Shell candidate from captured authorities.

The production entry point accepts source/toolchain/cache coordinates and optional
declared v2 support bounds. It derives exact observations, the build receipt, legal evidence, and
strict artifact itself, then atomically publishes the receipt/archive pair in
one absent private directory.  No caller-authored receipt or manifest fields
are admitted.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
sys.dont_write_bytecode = True

from branespace.app.runtime.web_shell.runtime_support import (  # noqa: E402
    PLATFORMS,
    RuntimeHost,
    SupportProfileError,
    architecture,
    current_host,
    require_supported_host,
    validate_observations,
    validate_profile,
)
from tools.release_foundation.errors import ReleaseValidationError  # noqa: E402
from tools.release_foundation.process import run_captured_process_bytes  # noqa: E402
from tools.release_foundation.repository import verify_exact_pinned_worktree  # noqa: E402
from tools.release_gate_runner.materialization import materialize_pinned_checkout  # noqa: E402
from tools.release_support.identity import (  # noqa: E402
    CORE_VERSION,
    QUALIFIED_MACHINE,
    QUALIFIED_MACOS_VERSION,
    QUALIFIED_PLATFORM,
    QUALIFIED_PYTHON,
    SOURCE_DATE_EPOCH,
)
from tools.release_support.inputs import validate_qualified_host  # noqa: E402
from tools.web_shell.artifact.web_shell_artifact import (  # noqa: E402
    ArtifactSpec,
    WebShellArtifactError,
    build_artifact,
    validate_artifact,
)
from tools.web_shell.artifact.web_shell_build_receipt import (  # noqa: E402
    COMMANDS,
    PACKAGE_JSON_PATH,
    PACKAGE_LOCK_PATH,
    QualifiedBuildReceiptError,
    canonical_json_bytes,
    tarball_inventory_sha256,
    validate_qualified_build_receipt_bytes,
)
from tools.web_shell.distribution.web_shell_candidate_publication import (  # noqa: E402
    _MAX_ARCHIVE_BYTES,
    ARTIFACT_FILENAME,
    RECEIPT_FILENAME,
    WebShellCandidatePreparationError,
    _capture_published_pair,
    _move_private_tree,
    _new_output_directory,
    _publish_pair,
    _require_output_authority_current,
    _write_new_file,
)
from tools.web_shell.distribution.web_shell_input_tree import (  # noqa: E402
    capture_web_shell_input_tree,
)
from tools.web_shell.distribution.web_shell_offline_npm import (  # noqa: E402
    WebShellOfflineNpmError,
    closed_npm_environment,
    install_locked_dependencies,
    run_locked_build,
)
from tools.web_shell.distribution.web_shell_release_target import (  # noqa: E402
    EXPECTED_SAFARI_BUILD,
    EXPECTED_SAFARI_BUNDLE_ID,
    EXPECTED_SAFARI_VERSION,
)
from tools.web_shell.legal import web_shell_legal  # noqa: E402
from tools.web_shell.legal import web_shell_legal_manifest as legal_manifest  # noqa: E402
from tools.web_shell.legal.web_shell_legal import (  # noqa: E402
    LegalBundleSpec,
    _ProjectLegalPolicy,
    build_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_inventory import load_lock  # noqa: E402
from tools.web_shell.legal.web_shell_legal_redistribution import capture_dist  # noqa: E402
from tools.web_shell.legal.web_shell_legal_scope import portable_build_target  # noqa: E402
from tools.web_shell.legal.web_shell_legal_support import (  # noqa: E402
    LegalInputError,
    canonical_existing_path,
    capture_regular_file,
    capture_tree,
    digest,
    mapping,
    strict_json,
)
from tools.web_shell_browser_support.web_shell_browser import (  # noqa: E402
    SafariRuntimeCoordinates,
    WebShellBrowserError,
    capture_safari_runtime_coordinates,
)

ARTIFACT_VERSION = CORE_VERSION


@dataclass(frozen=True, slots=True)
class WebShellCandidatePreparationSpec:
    runtime_pin: str
    node_executable: Path
    npm_cli: Path
    npm_cache: Path
    output_directory: Path
    support_profile: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class WebShellCandidateIdentity:
    output_directory: Path
    source_commit: str
    qualified_build_receipt_sha256: str
    archive_sha256: str
    artifact_manifest_sha256: str


@dataclass(frozen=True, slots=True)
class _HostToolchain:
    node: dict[str, str]
    npm: dict[str, str]
    build_target: dict[str, object] | None = None


def prepare_web_shell_candidate(
    spec: WebShellCandidatePreparationSpec,
    *,
    _source_repository: Path = REPOSITORY_ROOT,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
    _safari_coordinates: SafariRuntimeCoordinates | None = None,
    _validate_host: bool = True,
) -> WebShellCandidateIdentity:
    """Build and atomically publish one receipt/archive pair from real inputs."""

    if type(spec) is not WebShellCandidatePreparationSpec:
        raise WebShellCandidatePreparationError("Web Shell candidate specification is invalid")
    try:
        _require_project_legal_assignment(_project_legal_policy)
        support = (
            validate_profile(
                strict_json(canonical_json_bytes(spec.support_profile), role="support profile")
            )
            if spec.support_profile is not None
            else None
        )
        observed = _capture_v2_target(support, _safari_coordinates) if support is not None else None
        if _validate_host and support is None:
            validate_qualified_host()
        output_authority = _new_output_directory(spec.output_directory)
        source = verify_exact_pinned_worktree(
            _source_repository,
            spec.runtime_pin,
            "initial Web Shell candidate source",
        )
        node = _canonical_regular(spec.node_executable, label="Node executable", executable=True)
        npm = _canonical_regular(spec.npm_cli, label="npm CLI", executable=False)
        cache = canonical_existing_path(spec.npm_cache, role="Web Shell npm cache")
        if not cache.is_dir() or cache.is_symlink():
            raise WebShellCandidatePreparationError("Web Shell npm cache is invalid")
        cache_identity = capture_web_shell_input_tree(cache)
        node_bytes = _capture(node, label="Node executable")
        npm_bytes = _capture(npm, label="npm CLI")
        with tempfile.TemporaryDirectory(prefix="branespace-web-shell-candidate-") as raw:
            workspace = Path(raw).resolve()
            os.chmod(workspace, 0o700)
            environment = _closed_environment(workspace)
            host_toolchain = _capture_host_toolchain(
                node,
                npm,
                node_bytes=node_bytes,
                npm_bytes=npm_bytes,
                workspace=workspace,
                capture_target=support is not None,
            )
            if observed is not None:
                native, _ = observed
                if host_toolchain.build_target != portable_build_target(
                    platform=PLATFORMS[native.operating_system],
                    architecture={"arm64": "arm64", "x86_64": "x64"}[
                        architecture(native.architecture)
                    ],
                    libc=None,
                ):
                    raise WebShellCandidatePreparationError(
                        "Node and runtime host coordinates differ"
                    )
            checkout = materialize_pinned_checkout(
                source,
                expected_commit=spec.runtime_pin,
                role="web_shell_candidate",
                workspace=workspace,
                environment=environment,
            )
            web_root = checkout / "shell/web"
            npm_home = workspace / "npm-home"
            npm_home.mkdir(mode=0o700)
            node_modules = install_locked_dependencies(
                node_executable=node,
                npm_cli=npm,
                npm_cache=cache,
                web_root=web_root,
                private_home=npm_home,
            )
            installed_toolchain = _capture_installed_toolchain(web_root, node_modules)
            dist = run_locked_build(
                node_executable=node,
                web_root=web_root,
                private_home=npm_home,
                source_date_epoch=SOURCE_DATE_EPOCH,
            )
            retained = workspace / "retained"
            retained.mkdir(mode=0o700)
            retained_node_modules = retained / "node_modules"
            retained_dist = retained / "dist"
            _move_private_tree(node_modules, retained_node_modules)
            _move_private_tree(dist, retained_dist)
            node_modules = retained_node_modules
            dist = retained_dist
            verify_exact_pinned_worktree(
                checkout,
                spec.runtime_pin,
                "initial Web Shell candidate materialized source",
            )
            legal_root = workspace / "legal"
            legal = build_legal_bundle(
                LegalBundleSpec(
                    output=legal_root,
                    source_root=checkout,
                    npm_cache=cache,
                    node_modules=node_modules,
                    dist_root=dist,
                    source_date_epoch=SOURCE_DATE_EPOCH,
                    document_namespace=(
                        f"https://branespace.ai/spdx/web-shell/{CORE_VERSION}/" + spec.runtime_pin
                    ),
                    build_target=host_toolchain.build_target,
                ),
                _project_legal_policy=_project_legal_policy,
            )
            receipt_bytes = _build_receipt_bytes(
                checkout=checkout,
                dist=dist,
                legal_root=legal_root,
                expected_legal_manifest_sha256=legal.manifest_sha256,
                host=host_toolchain,
                installed=installed_toolchain,
            )
            receipt_path = workspace / RECEIPT_FILENAME
            _write_new_file(receipt_path, receipt_bytes, mode=0o600)
            if observed is None:
                safari = (
                    capture_safari_runtime_coordinates(timeout_seconds=10.0)
                    if _safari_coordinates is None
                    else _safari_coordinates
                )
                _require_qualified_safari(safari)
                native = RuntimeHost(
                    "macos",
                    QUALIFIED_MACOS_VERSION,
                    QUALIFIED_MACHINE,
                    "CPython",
                    ".".join(str(item) for item in QUALIFIED_PYTHON),
                )
            else:
                native, safari = observed
            node_target = host_toolchain.build_target or {
                "platform": QUALIFIED_PLATFORM,
                "architecture": QUALIFIED_MACHINE,
            }
            archive_path = workspace / ARTIFACT_FILENAME
            artifact = build_artifact(
                ArtifactSpec(
                    output=archive_path,
                    dist_root=dist,
                    dependency_sbom=None,
                    artifact_version=ARTIFACT_VERSION,
                    build_command=tuple(COMMANDS[-1]["argv"]),
                    node={
                        "architecture": node_target["architecture"],
                        "implementation": "node",
                        "platform": node_target["platform"],
                        "version": host_toolchain.node["version"],
                    },
                    npm={
                        "implementation": "npm",
                        "version": host_toolchain.npm["version"],
                    },
                    server_runtime={
                        "architecture": native.architecture,
                        "implementation": "cpython",
                        "platform": PLATFORMS[native.operating_system],
                        "version": native.python_version,
                    },
                    operating_systems=(
                        {
                            "architecture": native.architecture,
                            "name": native.operating_system,
                            "version": native.os_version,
                        },
                    ),
                    browsers=(_browser_coordinate(safari),),
                    legal_files={
                        "license": None,
                        "copyright": None,
                        "licensing": None,
                        "notice": None,
                        "third_party_notices": None,
                    },
                    license_texts_root=None,
                    dependency_legal_bundle=legal_root,
                    dependency_node_modules=node_modules,
                    qualified_build_receipt=receipt_path,
                    dependency_npm_cache=cache,
                    strict_public=True,
                    support_profile=support,
                ),
                _project_legal_policy=_project_legal_policy,
                _source_repository_root=checkout,
            )
            validated = validate_artifact(
                archive_path,
                strict_public=True,
                dependency_npm_cache=cache,
                dependency_node_modules=node_modules,
                _project_legal_policy=_project_legal_policy,
            )
            if validated != artifact:
                raise WebShellCandidatePreparationError(
                    "Web Shell candidate identity changed during validation"
                )
            _require_authorities_current(
                source=source,
                runtime_pin=spec.runtime_pin,
                cache=cache,
                cache_identity=cache_identity,
                node=node,
                node_bytes=node_bytes,
                npm=npm,
                npm_bytes=npm_bytes,
                host_toolchain=host_toolchain,
                workspace=workspace,
            )
            if (
                observed is not None
                and _capture_v2_target(support, _safari_coordinates) != observed
            ):
                raise WebShellCandidatePreparationError("Runtime or browser observations changed")
            archive_bytes = _capture(
                archive_path,
                label="strict Web Shell candidate archive",
            )
            published = _publish_pair(
                output_authority,
                receipt_bytes=receipt_bytes,
                archive_bytes=archive_bytes,
            )
            published_pair = _capture_published_pair(published)
            published_receipt = published_pair.receipt_bytes
            published_archive = published_pair.archive_bytes
            if published_receipt != receipt_bytes or published_archive != archive_bytes:
                raise WebShellCandidatePreparationError(
                    "published Web Shell candidate bytes differ"
                )
            validate_qualified_build_receipt_bytes(published_receipt)
            published_identity = validate_artifact(
                published / ARTIFACT_FILENAME,
                strict_public=True,
                dependency_npm_cache=cache,
                dependency_node_modules=node_modules,
                _project_legal_policy=_project_legal_policy,
            )
            if (
                published_identity.artifact_sha256 != artifact.artifact_sha256
                or published_identity.manifest_sha256 != artifact.manifest_sha256
                or published_identity.asset_tree_sha256 != artifact.asset_tree_sha256
                or published_identity.manifest_bytes != artifact.manifest_bytes
            ):
                raise WebShellCandidatePreparationError(
                    "published Web Shell candidate identity differs"
                )
            _require_output_authority_current(output_authority, published=True)
            _require_authorities_current(
                source=source,
                runtime_pin=spec.runtime_pin,
                cache=cache,
                cache_identity=cache_identity,
                node=node,
                node_bytes=node_bytes,
                npm=npm,
                npm_bytes=npm_bytes,
                host_toolchain=host_toolchain,
                workspace=workspace,
            )
            if (
                observed is not None
                and _capture_v2_target(support, _safari_coordinates) != observed
            ):
                raise WebShellCandidatePreparationError("Published candidate observations changed")
        _require_output_authority_current(output_authority, published=True)
        if _capture_published_pair(published) != published_pair:
            raise WebShellCandidatePreparationError(
                "published Web Shell candidate changed before final return"
            )
        return WebShellCandidateIdentity(
            output_directory=published,
            source_commit=spec.runtime_pin,
            qualified_build_receipt_sha256=digest(receipt_bytes),
            archive_sha256=artifact.artifact_sha256,
            artifact_manifest_sha256=artifact.manifest_sha256,
        )
    except WebShellCandidatePreparationError:
        raise
    except SupportProfileError as exc:
        raise WebShellCandidatePreparationError(str(exc)) from exc
    except (
        LegalInputError,
        QualifiedBuildReceiptError,
        ReleaseValidationError,
        WebShellArtifactError,
        WebShellBrowserError,
        WebShellOfflineNpmError,
        OSError,
    ) as exc:
        raise WebShellCandidatePreparationError(
            "initial strict Web Shell candidate preparation failed"
        ) from exc


def _build_receipt_bytes(
    *,
    checkout: Path,
    dist: Path,
    legal_root: Path,
    expected_legal_manifest_sha256: str,
    host: _HostToolchain,
    installed: dict[str, object],
) -> bytes:
    package_json = _capture(checkout / PACKAGE_JSON_PATH, label="Web Shell package.json")
    package_lock = _capture(checkout / PACKAGE_LOCK_PATH, label="Web Shell package lock")
    manifest_bytes = _capture(
        legal_root / "manifest.json",
        label="Web Shell legal bundle manifest",
    )
    if digest(manifest_bytes) != expected_legal_manifest_sha256:
        raise WebShellCandidatePreparationError("Web Shell legal manifest identity differs")
    manifest = strict_json(manifest_bytes, role="Web Shell legal bundle manifest")
    inputs = legal_manifest.validate_inputs(manifest.get("inputs"))
    if host.build_target is not None and inputs["build_target"] != host.build_target:
        raise WebShellCandidatePreparationError(
            "Legal build target differs from captured Node facts"
        )
    source = mapping(manifest.get("source"), role="Web Shell legal source")
    cache = mapping(inputs["npm_cache"], role="Web Shell legal npm cache")
    closure = mapping(inputs["node_modules"], role="Web Shell installed closure")
    records = cache["tarballs"]
    if type(records) is not list:
        raise WebShellCandidatePreparationError("Web Shell cache record inventory is invalid")
    dist_capture = capture_dist(dist)
    receipt = {
        "commands": COMMANDS,
        "offline_cache": {
            "inventory_sha256": tarball_inventory_sha256(records),
            "protocol": "branespace.npm_cache_tarball_inventory.v1",
            "records": records,
            "tarball_count": len(records),
            "total_size": sum(record["size"] for record in records),
        },
        "output": {
            "files_count": len(dist_capture.files),
            "protocol": "branespace.regular_file_tree.v1",
            "root": "dist",
            "total_size": dist_capture.total_bytes,
            "tree_sha256": dist_capture.tree_sha256,
        },
        "profile_id": "branespace.web_shell.offline_locked_build.v1",
        "schema_id": "branespace.web_shell_qualified_build_receipt.v1",
        "schema_version": 1,
        "source": {
            "commit": source.get("commit"),
            "package_json": {
                "path": PACKAGE_JSON_PATH,
                "sha256": digest(package_json),
                "size": len(package_json),
            },
            "package_lock": {
                "path": PACKAGE_LOCK_PATH,
                "sha256": digest(package_lock),
                "size": len(package_lock),
            },
            "repository_id": "branespace",
            "root": "shell/web",
        },
        "source_date_epoch": SOURCE_DATE_EPOCH,
        "toolchain": {
            "architecture": host.build_target["architecture"]
            if host.build_target
            else QUALIFIED_MACHINE,
            "installed_lock_closure_protocol": closure["schema_id"],
            "installed_lock_closure_tree_sha256": closure["tree_sha256"],
            "node": host.node,
            "npm": host.npm,
            "platform": host.build_target["platform"] if host.build_target else QUALIFIED_PLATFORM,
            **installed,
        },
    }
    raw = canonical_json_bytes(receipt)
    validated = validate_qualified_build_receipt_bytes(raw)
    if validated != receipt:
        raise WebShellCandidatePreparationError("Web Shell receipt changed during validation")
    return raw


def _capture_host_toolchain(
    node: Path,
    npm: Path,
    *,
    node_bytes: bytes,
    npm_bytes: bytes,
    workspace: Path,
    capture_target: bool = False,
    allow_linux: bool = False,
) -> _HostToolchain:
    if node.parent.name != "bin" or npm.parent.name != "bin" or npm.name != "npm-cli.js":
        raise WebShellCandidatePreparationError("Web Shell toolchain layout is invalid")
    node_output = _version_output((str(node), "--version"), workspace=workspace)
    npm_output = _version_output((str(node), str(npm), "--version"), workspace=workspace)
    node_version = node_output.decode("utf-8").strip().removeprefix("v")
    npm_version = npm_output.decode("utf-8").strip()
    build_target = None
    if capture_target:
        observed = strict_json(
            _version_output(
                (
                    str(node),
                    "--print",
                    "JSON.stringify({platform:process.platform,architecture:process.arch})",
                ),
                workspace=workspace,
            ),
            role="Node host coordinates",
        )
        platforms = ("darwin", "linux") if allow_linux else ("darwin",)
        if set(observed) != {"platform", "architecture"} or observed["platform"] not in platforms:
            raise WebShellCandidatePreparationError("Node host is outside this build path")
        libc = None
        if observed["platform"] == "linux":
            # The hosted builder uses glibc. Do not infer musl from missing evidence.
            glibc = (
                _version_output(
                    (
                        str(node),
                        "--print",
                        "process.report.getReport().header.glibcVersionRuntime || ''",
                    ),
                    workspace=workspace,
                )
                .decode("utf-8")
                .strip()
            )
            if not glibc or not all(part.isdecimal() for part in glibc.split(".")):
                raise WebShellCandidatePreparationError("Linux Node must report its glibc runtime")
            libc = "glibc"
        build_target = portable_build_target(
            platform=observed["platform"], architecture=observed["architecture"], libc=libc
        )
        if (
            node_version != build_target["node_version"]
            or npm_version != build_target["npm_version"]
        ):
            raise WebShellCandidatePreparationError(
                "Node/npm versions differ from the build profile"
            )
    return _HostToolchain(
        build_target=build_target,
        node={
            "distribution_tree_sha256": capture_tree(
                node.parent.parent,
                role="Node distribution",
                maximum_file_bytes=512 * 1024 * 1024,
            ).tree_sha256,
            "executable_sha256": digest(node_bytes),
            "implementation": "node",
            "version": node_version,
            "version_output_sha256": digest(node_output),
        },
        npm={
            "cli_path": "bin/npm-cli.js",
            "cli_sha256": digest(npm_bytes),
            "implementation": "npm",
            "package_tree_sha256": capture_tree(
                npm.parent.parent,
                role="npm package tree",
            ).tree_sha256,
            "version": npm_version,
            "version_output_sha256": digest(npm_output),
        },
    )


def _capture_installed_toolchain(web_root: Path, node_modules: Path) -> dict[str, object]:
    package_json = _capture(web_root / "package.json", label="Web Shell package.json")
    package_lock = _capture(web_root / "package-lock.json", label="Web Shell package lock")
    lock = load_lock(package_lock, package_json)
    return {
        "typescript": _package_tool(
            node_modules,
            lock=lock,
            package_name="typescript",
            entrypoint="bin/tsc",
        ),
        "vite": _package_tool(
            node_modules,
            lock=lock,
            package_name="vite",
            entrypoint="bin/vite.js",
        ),
        "vite_plugin_solid": _package_tool(
            node_modules,
            lock=lock,
            package_name="vite-plugin-solid",
            entrypoint=None,
        ),
    }


def _package_tool(
    node_modules: Path,
    *,
    lock: object,
    package_name: str,
    entrypoint: str | None,
) -> dict[str, object]:
    lock_path = f"node_modules/{package_name}"
    entry = lock.entries.get(lock_path)
    if type(entry) is not dict:
        raise WebShellCandidatePreparationError("Web Shell build tool lock entry is missing")
    root = node_modules / package_name
    package = strict_json(
        _capture(root / "package.json", label=f"Web Shell {package_name} package.json"),
        role=f"Web Shell {package_name} package.json",
    )
    value: dict[str, object] = {
        "lock_integrity": entry.get("integrity"),
        "package_tree_sha256": capture_tree(
            root,
            role=f"Web Shell {package_name} package",
        ).tree_sha256,
        "version": package.get("version"),
    }
    if entrypoint is not None:
        value.update(
            {
                "entrypoint_path": f"node_modules/{package_name}/{entrypoint}",
                "entrypoint_sha256": digest(
                    _capture(root / entrypoint, label=f"Web Shell {package_name} entrypoint")
                ),
            }
        )
    return value


def _browser_coordinate(safari: SafariRuntimeCoordinates) -> dict[str, str]:
    return {
        "build": safari.safari_build,
        "bundle_identifier": safari.safari_bundle_identifier,
        "name": "safari",
        "safari_executable_sha256": safari.safari_executable_sha256,
        "safari_info_plist_sha256": safari.safari_info_plist_sha256,
        "safaridriver_binary_sha256": safari.safaridriver_binary_sha256,
        "safaridriver_version": safari.safaridriver_version,
        "safaridriver_version_output_sha256": safari.safaridriver_version_output_sha256,
        "version": safari.safari_version,
    }


def _require_qualified_safari(safari: SafariRuntimeCoordinates) -> None:
    if (
        type(safari) is not SafariRuntimeCoordinates
        or safari.safari_version != EXPECTED_SAFARI_VERSION
        or safari.safari_build != EXPECTED_SAFARI_BUILD
        or safari.safari_bundle_identifier != EXPECTED_SAFARI_BUNDLE_ID
    ):
        raise WebShellCandidatePreparationError("Web Shell Safari coordinate is not qualified")


def _capture_v2_target(
    support: dict, safari_override: SafariRuntimeCoordinates | None
) -> tuple[RuntimeHost, SafariRuntimeCoordinates]:
    if support["operating_system"]["name"] != "macos" or support["browser"]["name"] != "safari":
        raise WebShellCandidatePreparationError(
            "Native candidate preparation currently captures macOS/Safari; other observers remain unimplemented"
        )
    host = current_host()
    require_supported_host(support, host)
    safari = safari_override or capture_safari_runtime_coordinates(timeout_seconds=10.0)
    if (
        type(safari) is not SafariRuntimeCoordinates
        or safari.safari_bundle_identifier != EXPECTED_SAFARI_BUNDLE_ID
    ):
        raise WebShellCandidatePreparationError("Safari runtime identity differs")
    validate_observations(
        profile=support,
        envelope={
            "runtime": {
                "implementation": "cpython",
                "version": host.python_version,
                "platform": PLATFORMS[host.operating_system],
                "architecture": host.architecture,
            },
            "operating_system": {
                "name": host.operating_system,
                "version": host.os_version,
                "architecture": host.architecture,
            },
            "browser": _browser_coordinate(safari),
        },
        host={
            "operating_system": host.operating_system,
            "operating_system_version": host.os_version,
            "architecture": host.architecture,
            "python_implementation": host.python_implementation,
            "python_version": host.python_version,
        },
    )
    return host, safari


def support_profile_argument(value: str) -> dict:
    """Parse declared bounds for both CLIs; observed coordinates remain tool-owned."""
    try:
        return validate_profile(strict_json(value.encode(), role="support profile"))
    except (LegalInputError, SupportProfileError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _require_authorities_current(
    *,
    source: Path,
    runtime_pin: str,
    cache: Path,
    cache_identity: str,
    node: Path,
    node_bytes: bytes,
    npm: Path,
    npm_bytes: bytes,
    host_toolchain: _HostToolchain,
    workspace: Path,
) -> None:
    if (
        verify_exact_pinned_worktree(source, runtime_pin, "initial Web Shell candidate source")
        != source
        or capture_web_shell_input_tree(cache) != cache_identity
        or _capture(node, label="Node executable") != node_bytes
        or _capture(npm, label="npm CLI") != npm_bytes
        or _capture_host_toolchain(
            node,
            npm,
            node_bytes=node_bytes,
            npm_bytes=npm_bytes,
            workspace=workspace,
            capture_target=host_toolchain.build_target is not None,
        )
        != host_toolchain
    ):
        raise WebShellCandidatePreparationError("Web Shell candidate authority changed")


def _require_project_legal_assignment(policy: _ProjectLegalPolicy | None) -> None:
    if policy is not None:
        return
    if (
        web_shell_legal.PROJECT_LICENSE_SHA256 is None
        or web_shell_legal.PROJECT_COPYRIGHT_SHA256 is None
        or web_shell_legal.PROJECT_LICENSING_SHA256 is None
        or web_shell_legal.PROJECT_NOTICE_SHA256 is None
    ):
        raise WebShellCandidatePreparationError("Web Shell project legal identity is unassigned")


def _canonical_regular(path: Path, *, label: str, executable: bool) -> Path:
    resolved = canonical_existing_path(path, role=label)
    status = resolved.lstat()
    if (
        not resolved.is_file()
        or resolved.is_symlink()
        or status.st_nlink != 1
        or (executable and not os.access(resolved, os.X_OK))
    ):
        raise WebShellCandidatePreparationError(f"{label} is invalid")
    return resolved


def _capture(path: Path, *, label: str) -> bytes:
    return capture_regular_file(path, role=label, maximum=_MAX_ARCHIVE_BYTES)


def _version_output(arguments: tuple[str, ...], *, workspace: Path) -> bytes:
    raw = run_captured_process_bytes(
        arguments,
        cwd=REPOSITORY_ROOT,
        environment=_closed_environment(workspace),
        timeout_seconds=15,
        label="Web Shell toolchain version",
        maximum_bytes=4096,
        child_umask=0o077,
    )
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        raise WebShellCandidatePreparationError("Web Shell toolchain version is invalid") from exc
    if not text.strip() or "\0" in text or "\r" in text or "\n" in text.strip():
        raise WebShellCandidatePreparationError("Web Shell toolchain version is invalid")
    return raw


def _closed_environment(root: Path) -> dict[str, str]:
    temporary = root / "tmp"
    temporary.mkdir(mode=0o700, exist_ok=True)
    return closed_npm_environment(home=root, temporary=temporary)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-pin", required=True)
    parser.add_argument("--node-executable", required=True, type=Path)
    parser.add_argument("--npm-cli", required=True, type=Path)
    parser.add_argument("--npm-cache", required=True, type=Path)
    parser.add_argument("--output-directory", required=True, type=Path)
    parser.add_argument("--support-profile-json", type=support_profile_argument)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        identity = prepare_web_shell_candidate(
            WebShellCandidatePreparationSpec(
                runtime_pin=args.runtime_pin,
                node_executable=args.node_executable,
                npm_cli=args.npm_cli,
                npm_cache=args.npm_cache,
                output_directory=args.output_directory,
                support_profile=args.support_profile_json,
            )
        )
    except WebShellCandidatePreparationError:
        print("Initial strict Web Shell candidate preparation failed closed.", file=sys.stderr)
        return 2
    print(
        "Initial strict Web Shell candidate prepared: "
        f"archive={identity.archive_sha256} "
        f"receipt={identity.qualified_build_receipt_sha256}"
    )
    return 0


__all__ = (
    "ARTIFACT_FILENAME",
    "RECEIPT_FILENAME",
    "WebShellCandidateIdentity",
    "WebShellCandidatePreparationError",
    "WebShellCandidatePreparationSpec",
    "prepare_web_shell_candidate",
)


if __name__ == "__main__":
    raise SystemExit(main())
