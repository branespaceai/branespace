"""Installed-release and archive custody for one production Web Shell launch."""

from __future__ import annotations

import io
import os
import platform
import re
import secrets
import shutil
import stat
import sys
import tarfile
import tempfile
import zlib
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.app.runtime.web_shell.installed_core import (
    DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
    MAX_RELEASE_INPUT_BYTES,
    CapturedReleaseFile,
    WebShellReleaseError,
    capture_release_file,
    release_observed_host,
    require_desktop_observed_support,
    require_desktop_runtime_binding,
    validate_desktop_release_inputs,
    windows_release_directory,
)
from branespace.app.runtime.web_shell.installed_core import (
    _capture_regular_file as _capture_materialized_file,
)
from branespace.app.runtime.web_shell.installed_core import (
    canonical_json_bytes as _canonical_json_bytes,
)
from branespace.app.runtime.web_shell.installed_core import (
    mapping as _mapping,
)
from branespace.app.runtime.web_shell.installed_core import (
    require_digest as _require_digest,
)
from branespace.app.runtime.web_shell.installed_core import (
    require_distinct_roles as _require_distinct_roles,
)
from branespace.app.runtime.web_shell.installed_core import (
    require_installed_core_matches_wheel as _require_installed_core_matches_wheel,
)
from branespace.app.runtime.web_shell.installed_core import (
    sha256 as _sha256,
)
from branespace.app.runtime.web_shell.installed_core import (
    strict_canonical_object as _strict_canonical_object,
)
from branespace.app.runtime.web_shell.runtime_support import (
    SupportProfileError,
    current_host,
    host_architecture,
    require_supported_host,
    validate_observations,
)

WEB_SHELL_COMPATIBILITY_SCHEMA_ID = "branespace.web_shell_compatibility.v1"
WEB_SHELL_MANIFEST_SCHEMA_ID = "branespace.web_shell_artifact_manifest.v1"
CORE_COMPATIBILITY_LOCK_SCHEMA_ID = "branespace.release_compatibility_lock.v1"
WEB_SHELL_ARCHIVE_ROOT = "branespace-web-shell"
WEB_SHELL_INTEGRATION_CONTRACT_ID = "branespace.web_shell.integration.v2"
WEB_SHELL_INTEGRATION_CONTRACT_PATH = "docs/release/0.1.0rc1-web-shell-integration-v2.md"

MAX_WEB_SHELL_UNCOMPRESSED_BYTES = 384 * 1024 * 1024
MAX_WEB_SHELL_ARCHIVE_MEMBERS = 8192
MAX_WEB_SHELL_MEMBER_BYTES = 32 * 1024 * 1024
MAX_WEB_SHELL_PATH_BYTES = 255

_COMMIT = re.compile(r"[0-9a-f]{40}\Z")
_LEGACY_SERVER_FILES = ("_web_shell_artifact.py", "_web_shell_http.py", "server.py")
_SERVER_FILES = (*_LEGACY_SERVER_FILES[:-1], "_web_shell_windows.py", "server.py")
_RECORD_FIELDS = {
    "core",
    "envelope",
    "integration_contract",
    "schema_id",
    "schema_version",
    "shell",
}


@dataclass(frozen=True, slots=True, repr=False)
class VerifiedWebShellRelease:
    compatibility_record: CapturedReleaseFile
    compatibility_lock: CapturedReleaseFile
    shell_archive: CapturedReleaseFile
    core_wheel: CapturedReleaseFile
    integration_contract: CapturedReleaseFile
    archive_payloads: Mapping[str, bytes]
    manifest: Mapping[str, object]
    core_version: str

    def __repr__(self) -> str:
        return (
            "VerifiedWebShellRelease(compatibility_record=<captured>, "
            "compatibility_lock=<captured>, shell_archive=<captured>, "
            "core_wheel=<captured>, integration_contract=<captured>, payloads=<redacted>)"
        )


@dataclass(slots=True)
class MaterializedWebShell:
    """One private disposable materialization of a verified Shell artifact."""

    root: Path
    _closed: bool = False

    @property
    def server_path(self) -> Path:
        return self.root / "server.py"

    def close(self) -> None:
        if self._closed:
            return
        for directory, names, files in os.walk(self.root):
            current = Path(directory)
            if _indirect(current) or any(_indirect(current / name) for name in (*names, *files)):
                raise WebShellReleaseError("Web Shell materialization cleanup is unsafe.")
            if os.name == "nt":
                with windows_release_directory(current) as (api, directory_handle):
                    if api.security.inspect(directory_handle) != "mutable":
                        raise WebShellReleaseError("Web Shell materialization is not private.")
                    for name in files:
                        with api.opened(directory_handle, name, directory=False) as handle:
                            if api.security.inspect(handle) != "mutable":
                                raise WebShellReleaseError(
                                    "Web Shell materialization is not private."
                                )
                            api.no_named_streams(handle, api.facts(handle))
                        # Match POSIX's owner-controlled cleanup of read-only
                        # materialized files. Same-user compromise is excluded.
                        os.chmod(current / name, 0o600)
            os.chmod(current, 0o700)
        shutil.rmtree(self.root)
        self._closed = True

    def __enter__(self) -> MaterializedWebShell:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def verify_web_shell_release(
    *,
    compatibility_record_path: Path,
    expected_compatibility_record_sha256: str,
    compatibility_lock_path: Path,
    shell_archive_path: Path,
    core_wheel_path: Path,
    integration_contract_path: Path,
    distribution_name: str = "branespace",
) -> VerifiedWebShellRelease:
    """Capture and close one exact installed Core/Shell release selection."""

    expected_record_digest = _require_digest(
        expected_compatibility_record_sha256,
        label="expected compatibility-record digest",
    )
    paths = {
        "Web Shell compatibility record": compatibility_record_path,
        "Core compatibility lock": compatibility_lock_path,
        "Web Shell archive": shell_archive_path,
        "Core wheel": core_wheel_path,
        "Web Shell integration contract": integration_contract_path,
    }
    captured = {role: capture_release_file(path, role=role) for role, path in paths.items()}
    _require_distinct_roles(captured)
    record_file = captured["Web Shell compatibility record"]
    lock_file = captured["Core compatibility lock"]
    archive_file = captured["Web Shell archive"]
    wheel_file = captured["Core wheel"]
    contract_file = captured["Web Shell integration contract"]
    if record_file.sha256 != expected_record_digest:
        raise WebShellReleaseError("Web Shell compatibility-record digest differs.")

    record = _strict_canonical_object(record_file.contents, label="Web Shell compatibility record")
    lock = _strict_canonical_object(lock_file.contents, label="Core compatibility lock")
    payloads, manifest = _validate_shell_archive(archive_file.contents)
    _validate_release_correlations(
        record=record,
        lock=lock,
        archive=archive_file,
        manifest=manifest,
        integration_contract=contract_file,
        core_wheel=wheel_file,
    )
    core_version = _require_installed_core_matches_wheel(
        wheel_file.contents,
        expected_wheel_sha256=wheel_file.sha256,
        distribution_name=distribution_name,
    )
    release = _mapping(lock.get("release"), label="Core release")
    if release.get("version") != core_version:
        raise WebShellReleaseError("installed Core version differs from its compatibility lock.")
    _validate_runtime_envelope(record=record, lock=lock)
    if lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
        require_desktop_runtime_binding(lock, Path(sys.prefix).resolve(strict=True))

    for role, path in paths.items():
        if capture_release_file(path, role=role) != captured[role]:
            raise WebShellReleaseError(f"{role} changed during release verification.")
    return VerifiedWebShellRelease(
        compatibility_record=record_file,
        compatibility_lock=lock_file,
        shell_archive=archive_file,
        core_wheel=wheel_file,
        integration_contract=contract_file,
        archive_payloads=dict(payloads),
        manifest=dict(manifest),
        core_version=core_version,
    )


def materialize_verified_web_shell(
    release: VerifiedWebShellRelease,
    *,
    parent: Path,
) -> MaterializedWebShell:
    """Write only the verified regular-file inventory beneath a private root."""

    if type(release) is not VerifiedWebShellRelease:
        raise WebShellReleaseError("verified Web Shell release is unavailable.")
    if os.name == "nt":
        return _materialize_windows_shell(release, parent=parent)
    parent_path = _require_private_parent(parent)
    root = Path(tempfile.mkdtemp(prefix="web-shell-", dir=parent_path))
    os.chmod(root, 0o700)
    try:
        for relative, contents in sorted(release.archive_payloads.items()):
            path = PurePosixPath(relative)
            if not path.parts or path.parts[0] != WEB_SHELL_ARCHIVE_ROOT:
                raise WebShellReleaseError("Web Shell materialization path is invalid.")
            destination_relative = PurePosixPath(*path.parts[1:])
            destination = root.joinpath(*destination_relative.parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor = os.open(
                destination,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o400,
            )
            try:
                view = memoryview(contents)
                while view:
                    written = os.write(descriptor, view)
                    if written <= 0:
                        raise WebShellReleaseError("Web Shell materialization write failed.")
                    view = view[written:]
                os.fsync(descriptor)
                observed = os.fstat(descriptor)
                if observed.st_size != len(contents) or observed.st_nlink != 1:
                    raise WebShellReleaseError("Web Shell materialization changed.")
            finally:
                os.close(descriptor)
        for directory, _names, _files in os.walk(root, topdown=False):
            os.chmod(directory, 0o500)
        _revalidate_materialization(root, release.archive_payloads)
        return MaterializedWebShell(root=root)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def create_runtime_parent() -> Path:
    """Create private disposable custody, not an inherited Windows directory ACL."""
    if os.name != "nt":
        return Path(tempfile.mkdtemp(prefix="branespace-web-shell-"))
    parent = Path(tempfile.gettempdir()).resolve(strict=True)
    name = "branespace-web-shell-" + secrets.token_hex(16)
    with (
        windows_release_directory(parent) as (api, directory),
        api.security.descriptor("mutable") as descriptor,
        api.opened(directory, name, directory=True, create=True, descriptor=descriptor) as root,
    ):
        if api.security.inspect(root) != "mutable":
            raise WebShellReleaseError("Web Shell runtime parent is not private.")
    return parent / name


def _indirect(path: Path) -> bool:
    return path.is_symlink() or (os.name == "nt" and path.is_junction())


def _materialize_windows_shell(
    release: VerifiedWebShellRelease, *, parent: Path
) -> MaterializedWebShell:
    from branespace.bootstrap.windows.custody import _component
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    # Check every prefix before creating anything: NTFS aliases, device names
    # and alternate streams are not separate members of a portable archive.
    aliases: dict[str, str] = {}
    contents = {}
    try:
        for relative, raw in release.archive_payloads.items():
            path = PurePosixPath(_require_archive_path(relative))
            parts = path.parts[1:]
            if not parts:
                raise WebShellReleaseError("Web Shell materialization path is invalid.")
            for index, name in enumerate(parts):
                _component(name)
                prefix = "/".join(parts[: index + 1])
                if aliases.setdefault(prefix.casefold(), prefix) != prefix:
                    raise WebShellReleaseError("Web Shell archive contains a Windows alias.")
            contents[parts] = raw
    except CoreStorageUnavailable as exc:
        raise WebShellReleaseError("Web Shell archive path is invalid on Windows.") from exc
    root_path = parent / ("web-shell-" + secrets.token_hex(16))
    materialized = MaterializedWebShell(root=root_path)
    created = False
    try:
        with windows_release_directory(parent) as (api, directory), ExitStack() as held:
            if api.security.inspect(directory) != "mutable":
                raise WebShellReleaseError("Web Shell materialization parent is not private.")
            with api.security.descriptor("mutable") as descriptor:
                root = held.enter_context(
                    api.opened(
                        directory,
                        root_path.name,
                        directory=True,
                        create=True,
                        descriptor=descriptor,
                    )
                )
                created = True
                directories = {(): root}
                for parts, raw in sorted(contents.items()):
                    for length in range(1, len(parts)):
                        prefix = parts[:length]
                        if prefix not in directories:
                            directories[prefix] = held.enter_context(
                                api.opened(
                                    directories[prefix[:-1]],
                                    prefix[-1],
                                    directory=True,
                                    create=True,
                                    descriptor=descriptor,
                                )
                            )
                    with api.opened(
                        directories[parts[:-1]],
                        parts[-1],
                        directory=False,
                        create=True,
                        descriptor=descriptor,
                    ) as handle:
                        api.write(handle, raw)
                        api.flush(handle)
                        before = api.facts(handle)
                        api.no_named_streams(handle, before)
                        if (
                            api.security.inspect(handle) != "mutable"
                            or api.read(handle, len(raw)) != raw
                            or api.facts(handle) != before
                        ):
                            raise WebShellReleaseError("Web Shell materialization changed.")
                    os.chmod(root_path.joinpath(*parts), 0o400)
            _revalidate_materialization(root_path, release.archive_payloads)
        return materialized
    except BaseException:
        if created:
            materialized.close()
        raise


def _validate_release_correlations(
    *,
    record: Mapping[str, object],
    lock: Mapping[str, object],
    archive: CapturedReleaseFile,
    manifest: Mapping[str, object],
    integration_contract: CapturedReleaseFile,
    core_wheel: CapturedReleaseFile,
) -> None:
    if (
        type(record.get("schema_version")) is not int
        or (record.get("schema_id"), record.get("schema_version"))
        not in (
            (WEB_SHELL_COMPATIBILITY_SCHEMA_ID, 1),
            ("branespace.web_shell_compatibility.v2", 2),
        )
        or set(record) != _RECORD_FIELDS
    ):
        raise WebShellReleaseError("Web Shell compatibility-record schema is unsupported.")
    if lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
        validate_desktop_release_inputs(lock)
        if record["schema_version"] != 2:
            raise WebShellReleaseError("Desktop release inputs require a v2 Shell tuple.")
    elif (
        lock.get("schema_id") != CORE_COMPATIBILITY_LOCK_SCHEMA_ID
        or lock.get("schema_version") != 1
    ):
        raise WebShellReleaseError("Core compatibility-lock schema is unsupported.")
    core = _mapping(record.get("core"), label="Web Shell compatibility Core coordinate")
    shell = _mapping(record.get("shell"), label="Web Shell compatibility Shell coordinate")
    artifact = _mapping(shell.get("artifact"), label="Web Shell artifact coordinate")
    integration = _mapping(
        record.get("integration_contract"),
        label="Web Shell integration coordinate",
    )
    if (
        set(core) != {"compatibility_lock_sha256", "source_commit", "source_repository_id"}
        or set(shell) != {"artifact", "source_repository_id", "source_revision", "version"}
        or set(artifact)
        != {"archive_sha256", "asset_tree_sha256", "manifest_schema_id", "manifest_sha256"}
        or set(integration) != {"bundle_path", "id", "sha256", "version"}
    ):
        raise WebShellReleaseError("Web Shell compatibility-record shape is invalid.")
    if core.get("compatibility_lock_sha256") != _sha256(_canonical_json_bytes(lock)):
        raise WebShellReleaseError("Core compatibility-lock digest differs.")
    if artifact.get("archive_sha256") != archive.sha256:
        raise WebShellReleaseError("Web Shell archive digest differs.")
    manifest_bytes = _canonical_json_bytes(manifest)
    if (
        artifact.get("manifest_schema_id")
        != f"branespace.web_shell_artifact_manifest.v{record['schema_version']}"
        or manifest.get("schema_id") != artifact.get("manifest_schema_id")
        or artifact.get("manifest_sha256") != _sha256(manifest_bytes)
        or artifact.get("asset_tree_sha256")
        != _mapping(manifest.get("assets"), label="Web Shell assets").get("tree_sha256")
    ):
        raise WebShellReleaseError("Web Shell manifest coordinate differs.")
    manifest_integration = _mapping(
        manifest.get("integration_contract"),
        label="Web Shell manifest integration coordinate",
    )
    if (
        integration.get("id") != WEB_SHELL_INTEGRATION_CONTRACT_ID
        or integration.get("version") != 2
        or integration.get("bundle_path")
        != (
            "docs/release/0.1.0-web-shell-integration-v2.md"
            if shell.get("version") == "0.1.0"
            else WEB_SHELL_INTEGRATION_CONTRACT_PATH
        )
        or integration.get("sha256") != integration_contract.sha256
        or dict(integration) != dict(manifest_integration)
    ):
        raise WebShellReleaseError("Web Shell integration coordinate differs.")
    lock_artifacts = _mapping(lock.get("artifacts"), label="Core artifact coordinates")
    wheel_coordinate = _mapping(lock_artifacts.get("core_wheel"), label="Core wheel coordinate")
    if wheel_coordinate.get("sha256") != core_wheel.sha256:
        raise WebShellReleaseError("Core wheel digest differs from its compatibility lock.")
    source_pins = _mapping(lock.get("source_pins"), label="Core source pins")
    core_pin = _mapping(source_pins.get("core"), label="Core source pin")
    manifest_source = _mapping(manifest.get("source"), label="Web Shell source coordinate")
    commit = core_pin.get("commit")
    if (
        core_pin.get("repository_id") != "branespace"
        or type(commit) is not str
        or _COMMIT.fullmatch(commit) is None
        or core.get("source_repository_id") != "branespace"
        or core.get("source_commit") != commit
        or shell.get("source_repository_id") != "branespace"
        or shell.get("source_revision") != commit
        or manifest_source.get("commit") != commit
    ):
        raise WebShellReleaseError("Core and Web Shell source coordinates differ.")
    manifest_artifact = _mapping(
        manifest.get("artifact"),
        label="Web Shell manifest artifact coordinate",
    )
    if shell.get("version") != manifest_artifact.get("version"):
        raise WebShellReleaseError("Web Shell version differs from its manifest.")
    _validate_manifest_envelope(record=record, manifest=manifest)


def _validate_runtime_envelope(*, record: Mapping[str, object], lock: Mapping[str, object]) -> None:
    envelope = _mapping(record.get("envelope"), label="Web Shell runtime envelope")
    if record.get("schema_id") == "branespace.web_shell_compatibility.v2":
        if set(envelope) != {"browser", "build", "operating_system", "runtime", "support_profile"}:
            raise WebShellReleaseError("Web Shell runtime envelope is invalid.")
        try:
            validate_observations(
                profile=envelope["support_profile"],
                envelope=envelope,
                host=release_observed_host(lock),
            )
            if lock.get("schema_id") == DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
                require_desktop_observed_support(lock, envelope["support_profile"])
            require_supported_host(envelope["support_profile"], current_host())
        except SupportProfileError as error:
            raise WebShellReleaseError(str(error)) from error
        return
    if set(envelope) != {"browser", "build", "operating_system", "runtime"}:
        raise WebShellReleaseError("Web Shell runtime envelope is invalid.")
    build = _mapping(envelope.get("build"), label="Web Shell build envelope")
    node = _mapping(build.get("node"), label="Web Shell Node coordinate")
    runtime = _mapping(envelope.get("runtime"), label="Web Shell Python runtime")
    operating_system = _mapping(
        envelope.get("operating_system"),
        label="Web Shell operating-system coordinate",
    )
    host = _mapping(lock.get("qualified_host"), label="Core qualified host")
    current_platform = sys.platform
    current_architecture = host_architecture().lower()
    current_python = platform.python_version()
    current_operating_system = (
        "macos" if current_platform == "darwin" else platform.system().lower()
    )
    current_operating_system_version = (
        platform.mac_ver()[0] if current_platform == "darwin" else platform.release()
    )
    if (
        not current_architecture
        or runtime.get("implementation") != "cpython"
        or runtime.get("version") != current_python
        or runtime.get("platform") != current_platform
        or str(runtime.get("architecture", "")).lower() != current_architecture
        or host.get("python_implementation") != "CPython"
        or host.get("python_version") != current_python
        or str(host.get("architecture", "")).lower() != current_architecture
        or host.get("operating_system") != current_operating_system
        or host.get("operating_system_version") != current_operating_system_version
        or operating_system.get("name") != host.get("operating_system")
        or operating_system.get("version") != host.get("operating_system_version")
        or operating_system.get("architecture") != host.get("architecture")
        or node.get("platform") != runtime.get("platform")
        or node.get("architecture") != runtime.get("architecture")
    ):
        raise WebShellReleaseError("current interpreter or host differs from the release envelope.")


def _validate_manifest_envelope(
    *,
    record: Mapping[str, object],
    manifest: Mapping[str, object],
) -> None:
    envelope = _mapping(record.get("envelope"), label="Web Shell runtime envelope")
    record_build = _mapping(envelope.get("build"), label="Web Shell build envelope")
    manifest_build = _mapping(manifest.get("build"), label="Web Shell manifest build")
    command = manifest_build.get("command")
    if (
        type(command) is not list
        or not command
        or any(type(item) is not str or not item for item in command)
    ):
        raise WebShellReleaseError("Web Shell manifest build command is invalid.")
    expected_build = {
        "command_sha256": _sha256(_canonical_json_bytes(command)),
        "node": manifest_build.get("node"),
        "npm": manifest_build.get("npm"),
        "package_lock_sha256": manifest_build.get("package_lock_sha256"),
    }
    if dict(record_build) != expected_build:
        raise WebShellReleaseError("Web Shell build envelope differs from its manifest.")
    server = _mapping(manifest.get("server"), label="Web Shell manifest server")
    expected_runtime = dict(
        _mapping(server.get("runtime"), label="Web Shell manifest server runtime")
    )
    expected_runtime["server_tree_sha256"] = server.get("tree_sha256")
    if (
        dict(_mapping(envelope.get("runtime"), label="Web Shell runtime envelope"))
        != expected_runtime
    ):
        raise WebShellReleaseError("Web Shell runtime envelope differs from its manifest.")
    support = _mapping(manifest.get("support"), label="Web Shell support envelope")
    if record.get("schema_version") == 2:
        profile = _mapping(envelope.get("support_profile"), label="runtime support profile")
        if set(support) != {"browsers", "operating_systems", "profile_sha256"} or support.get(
            "profile_sha256"
        ) != _sha256(_canonical_json_bytes(profile)):
            raise WebShellReleaseError(
                "Runtime support profile differs from its manifest commitment."
            )
    elif set(support) != {"browsers", "operating_systems"}:
        raise WebShellReleaseError("Legacy Web Shell support envelope is invalid.")
    browsers = support.get("browsers")
    operating_systems = support.get("operating_systems")
    if (
        type(browsers) is not list
        or len(browsers) != 1
        or type(browsers[0]) is not dict
        or type(operating_systems) is not list
        or len(operating_systems) != 1
        or type(operating_systems[0]) is not dict
        or dict(_mapping(envelope.get("browser"), label="Web Shell browser envelope"))
        != browsers[0]
        or dict(
            _mapping(
                envelope.get("operating_system"),
                label="Web Shell operating-system envelope",
            )
        )
        != operating_systems[0]
    ):
        raise WebShellReleaseError("Web Shell support envelope differs from its manifest.")


def _validate_shell_archive(contents: bytes) -> tuple[dict[str, bytes], dict[str, object]]:
    if not contents or len(contents) > MAX_RELEASE_INPUT_BYTES:
        raise WebShellReleaseError("Web Shell archive size is invalid.")
    raw = _decompress_one_gzip_member(contents)
    try:
        payloads, directories = _read_tar_payloads(raw)
    except tarfile.TarError as exc:
        raise WebShellReleaseError("Web Shell archive is invalid.") from exc

    manifest_path = f"{WEB_SHELL_ARCHIVE_ROOT}/manifest.json"
    try:
        manifest_bytes = payloads[manifest_path]
    except KeyError as exc:
        raise WebShellReleaseError("Web Shell archive manifest is missing.") from exc
    manifest = _strict_canonical_object(manifest_bytes, label="Web Shell artifact manifest")
    if type(manifest.get("schema_version")) is not int or (
        manifest.get("schema_id"),
        manifest.get("schema_version"),
    ) not in (
        (WEB_SHELL_MANIFEST_SCHEMA_ID, 1),
        ("branespace.web_shell_artifact_manifest.v2", 2),
    ):
        raise WebShellReleaseError("Web Shell artifact manifest schema is unsupported.")
    expected_files = _expected_manifest_files(manifest)
    if set(payloads) != expected_files or directories != _parent_directories(expected_files):
        raise WebShellReleaseError("Web Shell archive inventory differs from its manifest.")
    _validate_manifest_payloads(manifest=manifest, payloads=payloads)
    return payloads, manifest


def _read_tar_payloads(raw: bytes) -> tuple[dict[str, bytes], set[str]]:
    payloads: dict[str, bytes] = {}
    directories: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        members = archive.getmembers()
        if not members or len(members) > MAX_WEB_SHELL_ARCHIVE_MEMBERS:
            raise WebShellReleaseError("Web Shell archive member count is invalid.")
        names = tuple(member.name for member in members)
        if names != tuple(sorted(names)) or len(names) != len(set(names)):
            raise WebShellReleaseError("Web Shell archive inventory is not canonical.")
        for member in members:
            _validate_archive_member(member)
            if member.isdir():
                directories.add(member.name)
                continue
            stream = archive.extractfile(member)
            if stream is None:
                raise WebShellReleaseError("Web Shell archive member is unreadable.")
            payload = stream.read(MAX_WEB_SHELL_MEMBER_BYTES + 1)
            if len(payload) != member.size or len(payload) > MAX_WEB_SHELL_MEMBER_BYTES:
                raise WebShellReleaseError("Web Shell archive member size is invalid.")
            payloads[member.name] = payload
    return payloads, directories


def _expected_manifest_files(manifest: Mapping[str, object]) -> set[str]:
    expected = {f"{WEB_SHELL_ARCHIVE_ROOT}/manifest.json"}
    assets = _mapping(manifest.get("assets"), label="Web Shell assets")
    server = _mapping(manifest.get("server"), label="Web Shell server")
    build = _mapping(manifest.get("build"), label="Web Shell build")
    dependency_sbom = _mapping(build.get("dependency_sbom"), label="dependency SBOM")
    qualified_receipt = _mapping(
        build.get("qualified_build_receipt"),
        label="qualified-build receipt",
    )
    asset_records = _records(assets.get("files"), label="asset")
    server_records = _records(server.get("files"), label="server")
    if tuple(record["path"] for record in server_records) not in (
        _LEGACY_SERVER_FILES,
        _SERVER_FILES,
    ):
        raise WebShellReleaseError("Web Shell server inventory is invalid.")
    expected.update(f"{WEB_SHELL_ARCHIVE_ROOT}/dist/{record['path']}" for record in asset_records)
    expected.update(f"{WEB_SHELL_ARCHIVE_ROOT}/{record['path']}" for record in server_records)
    for path in (
        build.get("package_json_path"),
        build.get("package_lock_path"),
        dependency_sbom.get("path"),
        qualified_receipt.get("path"),
    ):
        expected.add(f"{WEB_SHELL_ARCHIVE_ROOT}/{_require_safe_relative_path(path)}")
    legal = _mapping(manifest.get("legal"), label="Web Shell legal inventory")
    for slot in (
        "dependency_bundle_manifest",
        "license",
        "copyright",
        "licensing",
        "notice",
        "third_party_notices",
    ):
        value = _mapping(legal.get(slot), label=f"Web Shell legal {slot}")
        expected.add(f"{WEB_SHELL_ARCHIVE_ROOT}/{_require_safe_relative_path(value.get('path'))}")
    license_texts = _mapping(legal.get("license_texts"), label="Web Shell license texts")
    root = _require_safe_relative_path(license_texts.get("root"))
    for record in _records(license_texts.get("files"), label="license text"):
        expected.add(f"{WEB_SHELL_ARCHIVE_ROOT}/{root}/{record['path']}")
    return expected


def _validate_manifest_payloads(
    *,
    manifest: Mapping[str, object],
    payloads: Mapping[str, bytes],
) -> None:
    assets = _mapping(manifest.get("assets"), label="Web Shell assets")
    records = _records(assets.get("files"), label="asset")
    observed = []
    total = 0
    for record in records:
        payload = payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/dist/{record['path']}"]
        _require_payload_record(record, payload, label="asset")
        observed.append(record)
        total += len(payload)
    if (
        assets.get("file_count") != len(records)
        or assets.get("total_bytes") != total
        or assets.get("tree_sha256") != _record_tree_sha256(records)
        or not any(record["path"] == "index.html" for record in records)
    ):
        raise WebShellReleaseError("Web Shell asset summary is invalid.")
    server = _mapping(manifest.get("server"), label="Web Shell server")
    server_records = _records(server.get("files"), label="server")
    for record in server_records:
        _require_payload_record(
            record,
            payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{record['path']}"],
            label="server",
        )
    if server.get("tree_sha256") != _record_tree_sha256(server_records):
        raise WebShellReleaseError("Web Shell server-tree digest is invalid.")
    entry = next(record for record in server_records if record["path"] == "server.py")
    if server.get("source_sha256") != entry["sha256"]:
        raise WebShellReleaseError("Web Shell server-entry digest is invalid.")
    build = _mapping(manifest.get("build"), label="Web Shell build")
    package_json_path = _require_safe_relative_path(build.get("package_json_path"))
    if _sha256(payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{package_json_path}"]) != build.get(
        "package_json_sha256"
    ):
        raise WebShellReleaseError("Web Shell package-json digest differs.")
    lock_path = _require_safe_relative_path(build.get("package_lock_path"))
    if _sha256(payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{lock_path}"]) != build.get(
        "package_lock_sha256"
    ):
        raise WebShellReleaseError("Web Shell package-lock digest differs.")
    sbom = _mapping(build.get("dependency_sbom"), label="Web Shell dependency SBOM")
    sbom_path = _require_safe_relative_path(sbom.get("path"))
    if _sha256(payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{sbom_path}"]) != sbom.get("sha256"):
        raise WebShellReleaseError("Web Shell dependency-SBOM digest differs.")
    qualified_receipt = _mapping(
        build.get("qualified_build_receipt"),
        label="qualified-build receipt",
    )
    qualified_receipt_path = _require_safe_relative_path(qualified_receipt.get("path"))
    _require_payload_record(
        qualified_receipt,
        payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{qualified_receipt_path}"],
        label="qualified-build receipt",
    )
    legal = _mapping(manifest.get("legal"), label="Web Shell legal inventory")
    for slot in (
        "dependency_bundle_manifest",
        "license",
        "copyright",
        "licensing",
        "notice",
        "third_party_notices",
    ):
        record = _mapping(legal.get(slot), label=f"Web Shell legal {slot}")
        payload = payloads[
            f"{WEB_SHELL_ARCHIVE_ROOT}/{_require_safe_relative_path(record.get('path'))}"
        ]
        _require_payload_record(record, payload, label=f"legal {slot}")
    license_texts = _mapping(legal.get("license_texts"), label="Web Shell license texts")
    license_records = _records(license_texts.get("files"), label="license text")
    license_root = _require_safe_relative_path(license_texts.get("root"))
    for record in license_records:
        _require_payload_record(
            record,
            payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{license_root}/{record['path']}"],
            label="license text",
        )
    if license_texts.get("file_count") != len(license_records) or license_texts.get(
        "tree_sha256"
    ) != _record_tree_sha256(license_records):
        raise WebShellReleaseError("Web Shell license-text inventory is invalid.")


def _validate_archive_member(member: tarfile.TarInfo) -> None:
    expected_mode = 0o755 if member.isdir() else 0o644
    if (
        not (member.isdir() or member.isfile())
        or member.mode != expected_mode
        or member.mtime != 0
        or member.uid != 0
        or member.gid != 0
        or member.uname != ""
        or member.gname != ""
        or member.pax_headers
    ):
        raise WebShellReleaseError("Web Shell archive member metadata is unsafe.")
    _require_archive_path(member.name)


def _decompress_one_gzip_member(contents: bytes) -> bytes:
    if len(contents) < 18 or contents[:10] != b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff":
        raise WebShellReleaseError("Web Shell archive compression is not normalized.")
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        raw = inflater.decompress(contents, MAX_WEB_SHELL_UNCOMPRESSED_BYTES + 1)
        if inflater.unconsumed_tail or len(raw) > MAX_WEB_SHELL_UNCOMPRESSED_BYTES:
            raise WebShellReleaseError("Web Shell archive exceeds its expansion bound.")
        raw += inflater.flush(MAX_WEB_SHELL_UNCOMPRESSED_BYTES + 1 - len(raw))
    except zlib.error as exc:
        raise WebShellReleaseError("Web Shell archive compression is invalid.") from exc
    if (
        len(raw) > MAX_WEB_SHELL_UNCOMPRESSED_BYTES
        or not inflater.eof
        or inflater.unconsumed_tail
        or inflater.unused_data
    ):
        raise WebShellReleaseError("Web Shell archive compression is unsafe.")
    return raw


def _require_archive_path(value: str) -> str:
    if (
        not value.isascii()
        or len(value.encode("ascii")) > MAX_WEB_SHELL_PATH_BYTES
        or "\\" in value
    ):
        raise WebShellReleaseError("Web Shell archive path is invalid.")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or not path.parts
        or path.parts[0] != WEB_SHELL_ARCHIVE_ROOT
        or path.as_posix() != value
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise WebShellReleaseError("Web Shell archive path is invalid.")
    return value


def _require_safe_relative_path(value: object) -> str:
    if type(value) is not str or not value or not value.isascii() or "\\" in value:
        raise WebShellReleaseError("Web Shell manifest path is invalid.")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path.as_posix() != value
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise WebShellReleaseError("Web Shell manifest path is invalid.")
    return value


def _records(value: object, *, label: str) -> tuple[dict[str, object], ...]:
    if type(value) is not list or not value:
        raise WebShellReleaseError(f"Web Shell {label} inventory is invalid.")
    records: list[dict[str, object]] = []
    for item in value:
        record = _mapping(item, label=f"Web Shell {label} record")
        if set(record) != {"path", "sha256", "size"}:
            raise WebShellReleaseError(f"Web Shell {label} record is invalid.")
        path = _require_safe_relative_path(record.get("path"))
        digest = _require_digest(record.get("sha256"), label=f"Web Shell {label} digest")
        size = record.get("size")
        if type(size) is not int or not 0 <= size <= MAX_WEB_SHELL_MEMBER_BYTES:
            raise WebShellReleaseError(f"Web Shell {label} size is invalid.")
        records.append({"path": path, "sha256": digest, "size": size})
    if tuple(record["path"] for record in records) != tuple(
        sorted(record["path"] for record in records)
    ) or len({str(record["path"]).casefold() for record in records}) != len(records):
        raise WebShellReleaseError(f"Web Shell {label} inventory is not canonical.")
    return tuple(records)


def _require_payload_record(record: Mapping[str, object], payload: bytes, *, label: str) -> None:
    if record.get("size") != len(payload) or record.get("sha256") != _sha256(payload):
        raise WebShellReleaseError(f"Web Shell {label} payload differs from its manifest.")


def _record_tree_sha256(records: tuple[dict[str, object], ...]) -> str:
    return _sha256(_canonical_json_bytes(list(records)))


def _parent_directories(files: set[str]) -> set[str]:
    directories = {WEB_SHELL_ARCHIVE_ROOT}
    for value in files:
        parent = PurePosixPath(value).parent
        while parent.as_posix() != ".":
            directories.add(parent.as_posix())
            parent = parent.parent
    return directories


def _revalidate_materialization(root: Path, payloads: Mapping[str, bytes]) -> None:
    expected = {str(PurePosixPath(path).relative_to(WEB_SHELL_ARCHIVE_ROOT)) for path in payloads}
    observed = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    if observed != expected:
        raise WebShellReleaseError("Web Shell materialization inventory differs.")
    for relative in sorted(expected):
        path = root / relative
        if os.name == "nt":
            captured = _capture_materialized_file(
                path, role="Web Shell materialization", allow_empty=True
            )
            if captured.contents != payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{relative}"]:
                raise WebShellReleaseError("Web Shell materialization payload differs.")
            continue
        named = path.lstat()
        if not stat.S_ISREG(named.st_mode) or named.st_nlink != 1:
            raise WebShellReleaseError("Web Shell materialization contains an unsafe file.")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            contents = b""
            remaining = named.st_size
            chunks: list[bytes] = []
            while remaining:
                chunk = os.read(descriptor, min(64 * 1024, remaining))
                if not chunk:
                    raise WebShellReleaseError("Web Shell materialization ended early.")
                chunks.append(chunk)
                remaining -= len(chunk)
            contents = b"".join(chunks)
            if contents != payloads[f"{WEB_SHELL_ARCHIVE_ROOT}/{relative}"]:
                raise WebShellReleaseError("Web Shell materialization payload differs.")
        finally:
            os.close(descriptor)


def _require_private_parent(parent: Path) -> Path:
    if (
        not isinstance(parent, Path)
        or not parent.is_absolute()
        or parent != Path(os.path.normpath(parent))
    ):
        raise WebShellReleaseError("Web Shell materialization parent must be absolute.")
    try:
        status = parent.lstat()
    except OSError as exc:
        raise WebShellReleaseError("Web Shell materialization parent is unavailable.") from exc
    if (
        not stat.S_ISDIR(status.st_mode)
        or status.st_uid != os.geteuid()
        or stat.S_IMODE(status.st_mode) & 0o077
    ):
        raise WebShellReleaseError("Web Shell materialization parent is not private.")
    return parent
