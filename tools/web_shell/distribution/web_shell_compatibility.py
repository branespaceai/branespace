"""Validate one canonical Web Shell artifact/Core compatibility record.

The v1 record contains no caller-controlled file path. Its sole logical path is
the fixed integration-contract bundle path; actual file roles are supplied
explicitly by the caller. The record's own digest is returned as external
evidence rather than embedded in the record and creating a self-reference.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.web_shell.installed_core import (
    DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
    WebShellReleaseError,
    release_observed_host,
    require_desktop_observed_support,
    strict_canonical_object,
    validate_desktop_release_inputs,
)
from branespace.app.runtime.web_shell.runtime_support import (
    SupportProfileError,
    validate_observations,
    validate_profile,
)
from tools.compatibility.compatibility_lock import validate_compatibility_lock_bytes
from tools.compatibility.compatibility_primitives import (
    MAX_RELEASE_FILE_BYTES,
    CompatibilityLockError,
    canonical_json_bytes,
    mapping,
    parse_json_object,
    read_regular_file,
    validate_schema_value,
)
from tools.release_foundation.durable_record import publish_durable_record
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.artifact._web_shell_artifact_support import runtime_module
from tools.web_shell.artifact.web_shell_artifact import (
    ArtifactIdentity,
    WebShellArtifactError,
    validate_artifact_bytes,
    validate_manifest_bytes,
)
from tools.web_shell.legal.web_shell_legal import _ProjectLegalPolicy

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = REPOSITORY_ROOT / "docs/release/schemas/web-shell-compatibility-v1.schema.json"
SCHEMA_ID = "branespace.web_shell_compatibility.v1"
MANIFEST_SCHEMA_ID = "branespace.web_shell_artifact_manifest.v1"
INTEGRATION_CONTRACT_ID = "branespace.web_shell.integration.v2"
INTEGRATION_CONTRACT_BUNDLE_PATH = "docs/release/0.1.0rc1-web-shell-integration-v2.md"
INTEGRATION_CONTRACT_PATH = REPOSITORY_ROOT / INTEGRATION_CONTRACT_BUNDLE_PATH

_GIT_COMMIT = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
_MACOS_RUNTIME_PLATFORM = "darwin"


class WebShellCompatibilityError(RuntimeError):
    """Raised when Web Shell release coordinates do not close exactly."""


@dataclass(frozen=True, slots=True)
class ValidatedWebShellCompatibilityRecord:
    """One validated immutable byte snapshot and its externally usable digest."""

    canonical_bytes: bytes
    sha256: str

    @property
    def value(self) -> dict[str, object]:
        """Return a fresh mapping so callers cannot mutate the validated snapshot."""

        return parse_json_object(
            self.canonical_bytes,
            label="validated Web Shell compatibility record",
        )


@dataclass(frozen=True, slots=True)
class _FileSnapshot:
    role: str
    path: Path
    resolved_path: Path
    device: int
    inode: int
    mode: int
    links: int
    uid: int
    gid: int
    size: int
    modified_ns: int
    changed_ns: int
    contents: bytes

    @property
    def sha256(self) -> str:
        return _digest(self.contents)


def create_web_shell_compatibility_record_bytes(
    *,
    compatibility_lock_bytes: bytes,
    shell_archive_bytes: bytes,
    integration_contract_bytes: bytes,
    browser_runtime_coordinates: Mapping[str, object],
    dependency_npm_cache: Path,
    dependency_node_modules: Path,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
    support_profile: dict[str, object] | None = None,
) -> bytes:
    """Derive canonical record bytes from validated release inputs without hand editing."""

    try:
        lock = _validate_core_inputs(compatibility_lock_bytes)
        artifact_identity = validate_artifact_bytes(
            shell_archive_bytes,
            strict_public=True,
            dependency_npm_cache=dependency_npm_cache,
            dependency_node_modules=dependency_node_modules,
            _project_legal_policy=_project_legal_policy,
        )
        manifest = validate_manifest_bytes(artifact_identity.manifest_bytes)
        _require_canonical_integration_contract(
            integration_contract_bytes, mapping(manifest["artifact"], path="artifact")["version"]
        )
        browser_identity = _stable_browser_identity(browser_runtime_coordinates)
        record = _derived_record_value(
            lock=lock,
            compatibility_lock_bytes=compatibility_lock_bytes,
            artifact_identity=artifact_identity,
            manifest=manifest,
            integration_contract_bytes=integration_contract_bytes,
            browser_identity=browser_identity,
            support_profile=support_profile,
        )
        raw = canonical_json_bytes(record)
        _validate_record_bytes(
            raw,
            compatibility_lock_bytes=compatibility_lock_bytes,
            shell_archive_bytes=shell_archive_bytes,
            integration_contract_bytes=integration_contract_bytes,
            browser_identity=browser_identity,
            dependency_npm_cache=dependency_npm_cache,
            dependency_node_modules=dependency_node_modules,
            _project_legal_policy=_project_legal_policy,
            expected_record_sha256=None,
        )
        return raw
    except WebShellCompatibilityError:
        raise
    except (CompatibilityLockError, WebShellArtifactError) as exc:
        raise WebShellCompatibilityError("Web Shell compatibility inputs are invalid") from exc


def publish_web_shell_compatibility_record(
    output_path: Path,
    *,
    compatibility_lock_path: Path,
    shell_archive_path: Path,
    integration_contract_path: Path,
    browser_runtime_coordinates: Mapping[str, object],
    dependency_npm_cache: Path,
    dependency_node_modules: Path,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
    support_profile: dict[str, object] | None = None,
) -> ValidatedWebShellCompatibilityRecord:
    """Construct or crash-recover, publish without replacement, and revalidate."""

    output = _canonical_output(output_path)
    paths: dict[str, Path] = {
        "Core compatibility lock": compatibility_lock_path,
        "Shell archive": shell_archive_path,
        "integration contract": integration_contract_path,
    }
    captured = {role: _capture_file(path, role=role) for role, path in paths.items()}
    _validate_distinct_file_roles(captured)
    if output in {snapshot.resolved_path for snapshot in captured.values()}:
        raise WebShellCompatibilityError("Web Shell compatibility output overlaps an input")
    browser_coordinates = dict(browser_runtime_coordinates)
    raw = create_web_shell_compatibility_record_bytes(
        compatibility_lock_bytes=captured["Core compatibility lock"].contents,
        shell_archive_bytes=captured["Shell archive"].contents,
        integration_contract_bytes=captured["integration contract"].contents,
        browser_runtime_coordinates=browser_coordinates,
        dependency_npm_cache=dependency_npm_cache,
        dependency_node_modules=dependency_node_modules,
        _project_legal_policy=_project_legal_policy,
        support_profile=support_profile,
    )
    for role, path in paths.items():
        if _capture_file(path, role=role) != captured[role]:
            raise WebShellCompatibilityError(f"{role} changed before record publication")

    def validate_candidate(candidate: bytes) -> None:
        validate_web_shell_compatibility_record_bytes(
            candidate,
            compatibility_lock_bytes=captured["Core compatibility lock"].contents,
            shell_archive_bytes=captured["Shell archive"].contents,
            integration_contract_bytes=captured["integration contract"].contents,
            browser_runtime_coordinates=browser_coordinates,
            dependency_npm_cache=dependency_npm_cache,
            dependency_node_modules=dependency_node_modules,
            _project_legal_policy=_project_legal_policy,
        )

    try:
        published_path, published_bytes = publish_durable_record(
            output,
            create_bytes=lambda: raw,
            validate_bytes=validate_candidate,
        )
    except ReleaseValidationError as exc:
        raise WebShellCompatibilityError(
            "Web Shell compatibility record was not published"
        ) from exc
    if published_path != output or published_bytes != raw:
        raise WebShellCompatibilityError("published Web Shell compatibility record differs")

    published = _capture_file(output, role="published Web Shell compatibility record")
    if (
        published.contents != raw
        or published.uid != os.geteuid()
        or stat.S_IMODE(published.mode) != 0o600
    ):
        raise WebShellCompatibilityError("published Web Shell compatibility record is unsafe")
    result = validate_web_shell_compatibility_record_bytes(
        published.contents,
        compatibility_lock_bytes=captured["Core compatibility lock"].contents,
        shell_archive_bytes=captured["Shell archive"].contents,
        integration_contract_bytes=captured["integration contract"].contents,
        browser_runtime_coordinates=browser_coordinates,
        dependency_npm_cache=dependency_npm_cache,
        dependency_node_modules=dependency_node_modules,
        _project_legal_policy=_project_legal_policy,
        expected_record_sha256=published.sha256,
    )
    if _capture_file(output, role="published Web Shell compatibility record") != published:
        raise WebShellCompatibilityError(
            "published Web Shell compatibility record changed during verification"
        )
    for role, path in paths.items():
        if _capture_file(path, role=role) != captured[role]:
            raise WebShellCompatibilityError(f"{role} changed during record publication")
    return result


def load_web_shell_compatibility_record(
    record_path: Path,
    *,
    compatibility_lock_path: Path,
    shell_archive_path: Path,
    integration_contract_path: Path,
    browser_runtime_coordinates: Mapping[str, object],
    dependency_npm_cache: Path,
    dependency_node_modules: Path,
    expected_record_sha256: str | None = None,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> ValidatedWebShellCompatibilityRecord:
    """Read distinct absolute files and validate their exact compatibility record."""

    paths: dict[str, Path] = {
        "record": record_path,
        "Core compatibility lock": compatibility_lock_path,
        "Shell archive": shell_archive_path,
        "integration contract": integration_contract_path,
    }
    try:
        captured = {role: _capture_file(path, role=role) for role, path in paths.items()}
        _validate_distinct_file_roles(captured)
        result = validate_web_shell_compatibility_record_bytes(
            captured["record"].contents,
            compatibility_lock_bytes=captured["Core compatibility lock"].contents,
            shell_archive_bytes=captured["Shell archive"].contents,
            integration_contract_bytes=captured["integration contract"].contents,
            browser_runtime_coordinates=browser_runtime_coordinates,
            dependency_npm_cache=dependency_npm_cache,
            dependency_node_modules=dependency_node_modules,
            expected_record_sha256=expected_record_sha256,
            _project_legal_policy=_project_legal_policy,
        )
        for role, path in paths.items():
            if _capture_file(path, role=role) != captured[role]:
                raise WebShellCompatibilityError(f"{role} changed during verification")
        return result
    except WebShellCompatibilityError:
        raise
    except CompatibilityLockError as exc:
        raise WebShellCompatibilityError(str(exc)) from exc


def validate_web_shell_compatibility_record_bytes(
    raw: bytes,
    *,
    compatibility_lock_bytes: bytes,
    shell_archive_bytes: bytes,
    integration_contract_bytes: bytes,
    browser_runtime_coordinates: Mapping[str, object],
    dependency_npm_cache: Path,
    dependency_node_modules: Path,
    expected_record_sha256: str | None = None,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
) -> ValidatedWebShellCompatibilityRecord:
    """Validate already captured bytes for use by release gates and receipts."""

    try:
        browser_identity = _stable_browser_identity(browser_runtime_coordinates)
        return _validate_record_bytes(
            raw,
            compatibility_lock_bytes=compatibility_lock_bytes,
            shell_archive_bytes=shell_archive_bytes,
            integration_contract_bytes=integration_contract_bytes,
            browser_identity=browser_identity,
            dependency_npm_cache=dependency_npm_cache,
            dependency_node_modules=dependency_node_modules,
            expected_record_sha256=expected_record_sha256,
            _project_legal_policy=_project_legal_policy,
        )
    except WebShellCompatibilityError:
        raise
    except CompatibilityLockError as exc:
        raise WebShellCompatibilityError(str(exc)) from exc


def _validate_record_bytes(
    raw: bytes,
    *,
    compatibility_lock_bytes: bytes,
    shell_archive_bytes: bytes,
    integration_contract_bytes: bytes,
    browser_identity: Mapping[str, object],
    dependency_npm_cache: Path,
    dependency_node_modules: Path,
    expected_record_sha256: str | None,
    _project_legal_policy: _ProjectLegalPolicy | None,
) -> ValidatedWebShellCompatibilityRecord:
    record = parse_json_object(raw, label="Web Shell compatibility record")
    if raw != canonical_json_bytes(record):
        raise WebShellCompatibilityError(
            "Web Shell compatibility record bytes are not canonical JSON"
        )

    schema_path = SCHEMA_PATH
    if record.get("schema_id") == "branespace.web_shell_compatibility.v2":
        schema_path = SCHEMA_PATH.with_name("web-shell-compatibility-v2.schema.json")
    artifact_version = mapping(record.get("shell"), path="$.shell").get("version")
    _require_canonical_integration_contract(integration_contract_bytes, artifact_version)
    if artifact_version == "0.1.0":
        schema_path = schema_path.parent / "0.1.0" / schema_path.name
    schema = parse_json_object(
        read_regular_file(schema_path, label="Web Shell compatibility schema"),
        label="Web Shell compatibility schema",
    )
    validate_schema_value(record, schema=schema, root=schema, path="$", depth=0)

    record_sha256 = _digest(raw)
    if expected_record_sha256 is not None:
        _require_digest(expected_record_sha256, label="expected record digest")
        if expected_record_sha256 != record_sha256:
            raise WebShellCompatibilityError("Web Shell compatibility record digest differs")

    core = mapping(record["core"], path="$.core")
    shell = mapping(record["shell"], path="$.shell")
    artifact = mapping(shell["artifact"], path="$.shell.artifact")
    integration = mapping(record["integration_contract"], path="$.integration_contract")
    envelope = mapping(record["envelope"], path="$.envelope")

    if core["compatibility_lock_sha256"] != _digest(compatibility_lock_bytes):
        raise WebShellCompatibilityError("Core compatibility-lock digest differs")
    try:
        artifact_identity = validate_artifact_bytes(
            shell_archive_bytes,
            strict_public=True,
            dependency_npm_cache=dependency_npm_cache,
            dependency_node_modules=dependency_node_modules,
            _project_legal_policy=_project_legal_policy,
        )
        manifest = validate_manifest_bytes(artifact_identity.manifest_bytes)
    except WebShellArtifactError as exc:
        raise WebShellCompatibilityError("Web Shell archive is invalid") from exc

    if artifact["archive_sha256"] != artifact_identity.artifact_sha256:
        raise WebShellCompatibilityError("Shell archive digest differs")
    if artifact["manifest_sha256"] != artifact_identity.manifest_sha256:
        raise WebShellCompatibilityError("Shell manifest digest differs")
    if artifact["asset_tree_sha256"] != artifact_identity.asset_tree_sha256:
        raise WebShellCompatibilityError("Shell asset-tree digest differs")
    if integration["sha256"] != _digest(integration_contract_bytes):
        raise WebShellCompatibilityError("Web Shell integration-contract digest differs")

    lock = _validate_core_inputs(compatibility_lock_bytes)

    _validate_core_and_shell_coordinates(record, lock=lock, manifest=manifest)
    _validate_manifest_correlations(
        artifact=artifact,
        integration=integration,
        envelope=envelope,
        manifest=manifest,
    )
    if mapping(envelope.get("browser"), path="$.envelope.browser") != browser_identity:
        raise WebShellCompatibilityError("Web Shell browser evidence differs from record")
    _validate_host_correlations(envelope=envelope, lock=lock)

    return ValidatedWebShellCompatibilityRecord(
        canonical_bytes=raw,
        sha256=record_sha256,
    )


def _validate_core_inputs(raw: bytes) -> dict:
    value = parse_json_object(raw, label="Core release inputs")
    if value.get("schema_id") != DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
        return validate_compatibility_lock_bytes(raw)
    try:
        return validate_desktop_release_inputs(
            strict_canonical_object(raw, label="Desktop release inputs")
        )
    except WebShellReleaseError as error:
        raise WebShellCompatibilityError(str(error)) from error


def _derived_record_value(
    *,
    lock: Mapping[str, object],
    compatibility_lock_bytes: bytes,
    artifact_identity: ArtifactIdentity,
    manifest: Mapping[str, object],
    integration_contract_bytes: bytes,
    browser_identity: Mapping[str, object],
    support_profile: dict[str, object] | None = None,
) -> dict[str, object]:
    if (
        lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID
        and manifest.get("schema_version") != 2
    ):
        raise WebShellCompatibilityError("Desktop release inputs require a v2 Shell tuple")
    source_pins = mapping(lock.get("source_pins"), path="compatibility lock source_pins")
    core_pin = mapping(source_pins.get("core"), path="compatibility lock core source pin")
    artifact = mapping(manifest.get("artifact"), path="Shell manifest artifact")
    source = mapping(manifest.get("source"), path="Shell manifest source")
    build = mapping(manifest.get("build"), path="Shell manifest build")
    server = mapping(manifest.get("server"), path="Shell manifest server")
    runtime = mapping(server.get("runtime"), path="Shell manifest server runtime")
    integration = mapping(
        manifest.get("integration_contract"), path="Shell manifest integration contract"
    )
    support = mapping(manifest.get("support"), path="Shell manifest support")
    operating_systems = support.get("operating_systems")
    browsers = support.get("browsers")
    command = build.get("command")
    if (
        type(operating_systems) is not list
        or len(operating_systems) != 1
        or type(operating_systems[0]) is not dict
        or type(browsers) is not list
        or browsers != [dict(browser_identity)]
        or type(command) is not list
    ):
        raise WebShellCompatibilityError("Web Shell manifest envelope is not one exact v1 profile")
    source_commit = source.get("commit")
    if source_commit != core_pin.get("commit"):
        raise WebShellCompatibilityError("Core and Web Shell source coordinates differ")
    profile_fields = {}
    record_version = manifest.get("schema_version")
    if record_version == 2:
        try:
            validate_profile(support_profile)
        except SupportProfileError as error:
            raise WebShellCompatibilityError(str(error)) from error
        if support.get("profile_sha256") != _digest(canonical_json_bytes(support_profile)):
            raise WebShellCompatibilityError("Support profile differs from the Shell artifact")
        profile_fields["support_profile"] = support_profile
    elif support_profile is not None:
        raise WebShellCompatibilityError("Legacy artifacts cannot select a runtime support profile")
    return {
        "schema_id": f"branespace.web_shell_compatibility.v{record_version}",
        "schema_version": record_version,
        "core": {
            "compatibility_lock_sha256": _digest(compatibility_lock_bytes),
            "source_repository_id": core_pin.get("repository_id"),
            "source_commit": core_pin.get("commit"),
        },
        "shell": {
            "version": artifact.get("version"),
            "source_repository_id": core_pin.get("repository_id"),
            "source_revision": source_commit,
            "artifact": {
                "archive_sha256": artifact_identity.artifact_sha256,
                "manifest_schema_id": manifest.get("schema_id"),
                "manifest_sha256": artifact_identity.manifest_sha256,
                "asset_tree_sha256": artifact_identity.asset_tree_sha256,
            },
        },
        "integration_contract": {
            "id": integration.get("id"),
            "version": integration.get("version"),
            "bundle_path": integration.get("bundle_path"),
            "sha256": _digest(integration_contract_bytes),
        },
        "envelope": {
            **profile_fields,
            "build": {
                "package_lock_sha256": build.get("package_lock_sha256"),
                "command_sha256": _digest(canonical_json_bytes(command)),
                "node": build.get("node"),
                "npm": build.get("npm"),
            },
            "runtime": {
                **dict(runtime),
                "server_tree_sha256": server.get("tree_sha256"),
            },
            "browser": dict(browser_identity),
            "operating_system": dict(operating_systems[0]),
        },
    }


def _validate_core_and_shell_coordinates(
    record: Mapping[str, object],
    *,
    lock: Mapping[str, object],
    manifest: Mapping[str, object],
) -> None:
    if (
        lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID
        and manifest.get("schema_version") != 2
    ):
        raise WebShellCompatibilityError("Desktop release inputs require a v2 Shell tuple")
    source_pins = mapping(lock.get("source_pins"), path="compatibility lock source_pins")
    core_pin = mapping(source_pins.get("core"), path="compatibility lock core source pin")
    core = mapping(record["core"], path="$.core")
    shell = mapping(record["shell"], path="$.shell")
    manifest_source = mapping(manifest.get("source"), path="Shell manifest source")
    manifest_artifact = mapping(manifest.get("artifact"), path="Shell manifest artifact")

    expected_core = {
        "source_repository_id": core_pin.get("repository_id"),
        "source_commit": core_pin.get("commit"),
    }
    if {key: core.get(key) for key in expected_core} != expected_core:
        raise WebShellCompatibilityError("Core source coordinate differs from its lock")
    commit = core_pin.get("commit")
    if type(commit) is not str or _GIT_COMMIT.fullmatch(commit) is None:
        raise WebShellCompatibilityError("Core source pin is not an exact Git commit")
    if (
        shell.get("source_repository_id") != core_pin.get("repository_id")
        or shell.get("source_revision") != commit
        or manifest_source.get("commit") != commit
    ):
        raise WebShellCompatibilityError("Core and Web Shell source coordinates differ")
    if shell.get("version") != manifest_artifact.get("version"):
        raise WebShellCompatibilityError("Web Shell version differs from its manifest")


def _validate_manifest_correlations(
    *,
    artifact: Mapping[str, object],
    integration: Mapping[str, object],
    envelope: Mapping[str, object],
    manifest: Mapping[str, object],
) -> None:
    assets = mapping(manifest.get("assets"), path="Shell manifest assets")
    manifest_integration = mapping(
        manifest.get("integration_contract"), path="Shell manifest integration contract"
    )
    build = mapping(manifest.get("build"), path="Shell manifest build")
    server = mapping(manifest.get("server"), path="Shell manifest server")
    support = mapping(manifest.get("support"), path="Shell manifest support")

    if manifest.get("schema_version") == 2:
        profile = mapping(envelope.get("support_profile"), path="runtime support profile")
        if support.get("profile_sha256") != _digest(canonical_json_bytes(profile)):
            raise WebShellCompatibilityError("Support profile differs from the Shell artifact")
    elif "support_profile" in envelope:
        raise WebShellCompatibilityError("Legacy artifacts cannot select a runtime support profile")

    if artifact.get("manifest_schema_id") != manifest.get("schema_id"):
        raise WebShellCompatibilityError("Shell manifest schema identity differs")
    if artifact.get("asset_tree_sha256") != assets.get("tree_sha256"):
        raise WebShellCompatibilityError("Shell asset-tree digest differs from its manifest")
    if dict(integration) != dict(manifest_integration):
        raise WebShellCompatibilityError("Web Shell integration coordinate differs from manifest")

    record_build = mapping(envelope.get("build"), path="$.envelope.build")
    manifest_command = build.get("command")
    if (
        type(manifest_command) is not list
        or not manifest_command
        or any(type(item) is not str or not item for item in manifest_command)
    ):
        raise WebShellCompatibilityError("Shell manifest build command is invalid")
    expected_build = {
        "package_lock_sha256": build.get("package_lock_sha256"),
        "command_sha256": _digest(canonical_json_bytes(manifest_command)),
        "node": build.get("node"),
        "npm": build.get("npm"),
    }
    if dict(record_build) != expected_build:
        raise WebShellCompatibilityError("Web Shell build envelope differs from manifest")

    runtime = mapping(server.get("runtime"), path="Shell manifest server runtime")
    expected_runtime = dict(runtime)
    expected_runtime["server_tree_sha256"] = server.get("tree_sha256")
    if dict(mapping(envelope.get("runtime"), path="$.envelope.runtime")) != expected_runtime:
        raise WebShellCompatibilityError("Web Shell runtime envelope differs from manifest")

    browsers = support.get("browsers")
    operating_systems = support.get("operating_systems")
    if type(browsers) is not list or len(browsers) != 1 or type(browsers[0]) is not dict:
        raise WebShellCompatibilityError("Web Shell v1 requires one browser coordinate")
    if (
        type(operating_systems) is not list
        or len(operating_systems) != 1
        or type(operating_systems[0]) is not dict
    ):
        raise WebShellCompatibilityError("Web Shell v1 requires one operating-system coordinate")
    if dict(mapping(envelope.get("browser"), path="$.envelope.browser")) != browsers[0]:
        raise WebShellCompatibilityError("Web Shell browser envelope differs from manifest")
    if (
        dict(mapping(envelope.get("operating_system"), path="$.envelope.operating_system"))
        != operating_systems[0]
    ):
        raise WebShellCompatibilityError(
            "Web Shell operating-system envelope differs from manifest"
        )

    _require_digest(artifact.get("asset_tree_sha256"), label="Shell asset-tree digest")
    _require_digest(record_build.get("package_lock_sha256"), label="Shell package-lock digest")
    _require_digest(
        mapping(envelope.get("runtime"), path="$.envelope.runtime").get("server_tree_sha256"),
        label="Shell server-tree digest",
    )


def _validate_host_correlations(
    *,
    envelope: Mapping[str, object],
    lock: Mapping[str, object],
) -> None:
    try:
        host = release_observed_host(lock)
    except WebShellReleaseError as error:
        raise WebShellCompatibilityError(str(error)) from error
    if "support_profile" in envelope:
        try:
            validate_observations(profile=envelope["support_profile"], envelope=envelope, host=host)
            if lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
                require_desktop_observed_support(lock, envelope["support_profile"])
        except SupportProfileError as error:
            raise WebShellCompatibilityError(str(error)) from error
        return
    build = mapping(envelope.get("build"), path="$.envelope.build")
    node = mapping(build.get("node"), path="$.envelope.build.node")
    runtime = mapping(envelope.get("runtime"), path="$.envelope.runtime")
    operating_system = mapping(envelope.get("operating_system"), path="$.envelope.operating_system")

    if (
        operating_system.get("name") != host.get("operating_system")
        or operating_system.get("version") != host.get("operating_system_version")
        or operating_system.get("architecture") != host.get("architecture")
    ):
        raise WebShellCompatibilityError("Web Shell OS envelope differs from Core host")
    expected_platform = _MACOS_RUNTIME_PLATFORM if host.get("operating_system") == "macos" else None
    if (
        runtime.get("implementation") != str(host.get("python_implementation")).casefold()
        or runtime.get("version") != host.get("python_version")
        or runtime.get("platform") != expected_platform
        or runtime.get("architecture") != host.get("architecture")
    ):
        raise WebShellCompatibilityError("Web Shell runtime envelope differs from Core host")
    if node.get("platform") != runtime.get("platform") or node.get("architecture") != runtime.get(
        "architecture"
    ):
        raise WebShellCompatibilityError("Web Shell build and runtime hosts differ")


def _stable_browser_identity(coordinates: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(coordinates, Mapping):
        raise WebShellCompatibilityError("Browser runtime coordinates must be a mapping")
    if "identity" in coordinates:
        runtime = runtime_module()
        try:
            identity = runtime.validate_browser_coordinate(
                coordinates["identity"], manifest_version=2
            )
        except runtime.ArtifactError as error:
            raise WebShellCompatibilityError("Native browser coordinates are invalid") from error
        if identity["name"] not in ("firefox", "edge"):
            raise WebShellCompatibilityError("Native browser coordinates are invalid")
        return identity
    required = {
        "safari_version",
        "safari_build",
        "safari_bundle_identifier",
        "safari_executable_sha256",
        "safaridriver_version",
        "safaridriver_binary_sha256",
        "safaridriver_version_output_sha256",
        "safari_info_plist_sha256",
    }
    if any(name not in coordinates for name in required):
        raise WebShellCompatibilityError("Safari runtime coordinates are incomplete")
    return {
        "name": "safari",
        "version": coordinates["safari_version"],
        "build": coordinates["safari_build"],
        "bundle_identifier": coordinates["safari_bundle_identifier"],
        "safari_executable_sha256": coordinates["safari_executable_sha256"],
        "safaridriver_version": coordinates["safaridriver_version"],
        "safaridriver_binary_sha256": coordinates["safaridriver_binary_sha256"],
        "safaridriver_version_output_sha256": coordinates["safaridriver_version_output_sha256"],
        "safari_info_plist_sha256": coordinates["safari_info_plist_sha256"],
    }


def _capture_file(path: Path, *, role: str) -> _FileSnapshot:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellCompatibilityError(f"{role} path must be absolute")
    spelling = os.fspath(path)
    if "\x00" in spelling or spelling != os.path.normpath(spelling):
        raise WebShellCompatibilityError(f"{role} path is ambiguous")

    descriptor = -1
    try:
        named_before = os.lstat(path)
        resolved = path.resolve(strict=True)
        if resolved != path:
            raise WebShellCompatibilityError(f"{role} path is not canonical")
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        opened_before = os.fstat(descriptor)
        _validate_file_status(opened_before, role=role)
        if _status_snapshot(named_before) != _status_snapshot(opened_before):
            raise WebShellCompatibilityError(f"{role} path identity changed during capture")
        contents = _pread_exact(descriptor, opened_before.st_size)
        opened_after = os.fstat(descriptor)
        named_after = os.lstat(path)
        if (
            _status_snapshot(opened_after) != _status_snapshot(opened_before)
            or _status_snapshot(named_after) != _status_snapshot(opened_before)
            or len(contents) != opened_before.st_size
        ):
            raise WebShellCompatibilityError(f"{role} changed during capture")
        return _FileSnapshot(
            role=role,
            path=path,
            resolved_path=resolved,
            device=opened_before.st_dev,
            inode=opened_before.st_ino,
            mode=opened_before.st_mode,
            links=opened_before.st_nlink,
            uid=opened_before.st_uid,
            gid=opened_before.st_gid,
            size=opened_before.st_size,
            modified_ns=opened_before.st_mtime_ns,
            changed_ns=opened_before.st_ctime_ns,
            contents=contents,
        )
    except WebShellCompatibilityError:
        raise
    except OSError as exc:
        raise WebShellCompatibilityError(f"{role} is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _validate_file_status(value: os.stat_result, *, role: str) -> None:
    if (
        not stat.S_ISREG(value.st_mode)
        or value.st_nlink != 1
        or value.st_size < 0
        or value.st_size > MAX_RELEASE_FILE_BYTES
    ):
        raise WebShellCompatibilityError(f"{role} must be one bounded non-symlink regular file")


def _pread_exact(descriptor: int, expected_size: int) -> bytes:
    chunks: list[bytes] = []
    offset = 0
    while offset < expected_size:
        chunk = os.pread(descriptor, min(1024 * 1024, expected_size - offset), offset)
        if not chunk:
            break
        chunks.append(chunk)
        offset += len(chunk)
    return b"".join(chunks)


def _validate_distinct_file_roles(captured: Mapping[str, _FileSnapshot]) -> None:
    resolved_paths: set[Path] = set()
    file_identities: set[tuple[int, int]] = set()
    for snapshot in captured.values():
        identity = (snapshot.device, snapshot.inode)
        if snapshot.resolved_path in resolved_paths or identity in file_identities:
            raise WebShellCompatibilityError("Web Shell verification file roles overlap")
        resolved_paths.add(snapshot.resolved_path)
        file_identities.add(identity)


def _status_snapshot(value: os.stat_result) -> tuple[int, ...]:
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


def _canonical_output(path: Path) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellCompatibilityError("Web Shell compatibility output path must be absolute")
    spelling = os.fspath(path)
    if "\x00" in spelling or spelling != os.path.normpath(spelling) or path.name in {"", ".", ".."}:
        raise WebShellCompatibilityError("Web Shell compatibility output path is ambiguous")
    try:
        path.name.encode("ascii")
        parent = path.parent.resolve(strict=True)
    except (OSError, UnicodeError) as exc:
        raise WebShellCompatibilityError(
            "Web Shell compatibility output parent is unavailable"
        ) from exc
    if parent != path.parent:
        raise WebShellCompatibilityError("Web Shell compatibility output parent is aliased")
    return path


def _require_digest(value: object, *, label: str) -> str:
    if type(value) is not str or _SHA256.fullmatch(value) is None:
        raise WebShellCompatibilityError(f"{label} is not canonical SHA-256")
    return value


def canonical_integration_contract_bytes(artifact_version: object) -> bytes:
    """Capture the repository contract selected for this Shell artifact version."""
    path = INTEGRATION_CONTRACT_PATH
    if artifact_version == "0.1.0":
        path = path.with_name("0.1.0-web-shell-integration-v2.md")
    return _capture_file(path, role="canonical Web Shell integration contract v2").contents


def _require_canonical_integration_contract(contents: bytes, artifact_version: object) -> None:
    if contents != canonical_integration_contract_bytes(artifact_version):
        raise WebShellCompatibilityError(
            "Web Shell integration-contract bytes differ from the canonical v2 bundle"
        )


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"
