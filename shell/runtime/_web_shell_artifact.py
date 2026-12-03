"""Manifest contract and descriptor-bound static-asset custody for the Web Shell."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from _web_shell_windows import Directory

SCHEMA_ID = "branespace.web_shell_artifact_manifest.v1"
SCHEMA_VERSION = 1
ARCHIVE_ROOT = "branespace-web-shell"
INTEGRATION_CONTRACT_BUNDLE_PATH = "docs/release/0.1.0rc1-web-shell-integration-v2.md"
STABLE_INTEGRATION_CONTRACT_BUNDLE_PATH = "docs/release/0.1.0-web-shell-integration-v2.md"
INTEGRATION_CONTRACT_ID = "branespace.web_shell.integration.v2"
LEGACY_SERVER_SOURCE_PATHS = (
    "_web_shell_artifact.py",
    "_web_shell_http.py",
    "server.py",
)
SERVER_SOURCE_PATHS = (*LEGACY_SERVER_SOURCE_PATHS[:-1], "_web_shell_windows.py", "server.py")

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ASSET_FILES = 4096
MAX_ASSET_FILE_BYTES = 32 * 1024 * 1024
MAX_ASSET_TREE_BYTES = 256 * 1024 * 1024
MAX_ASSET_PATH_BYTES = 240
MAX_ASSET_DEPTH = 24

_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")
_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
_SAFE_COMPONENT_PATTERN = re.compile(r"[A-Za-z0-9._+-]+\Z")


class ArtifactError(RuntimeError):
    """The selected Web Shell artifact is malformed, unsafe, or no longer exact."""


@dataclass(frozen=True, slots=True)
class FileRecord:
    path: str
    size: int
    sha256: str

    def as_manifest_value(self) -> dict[str, object]:
        return {"path": self.path, "sha256": self.sha256, "size": self.size}


AssetRecord = FileRecord


def canonical_json_bytes(value: object) -> bytes:
    """Encode one manifest value with the Core release canonical JSON profile."""

    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def record_tree_sha256(records: tuple[FileRecord, ...]) -> str:
    payload = [record.as_manifest_value() for record in records]
    return f"sha256:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"


asset_tree_sha256 = record_tree_sha256


def load_manifest_bytes(contents: bytes) -> dict[str, object]:
    """Load and fully validate the canonical artifact manifest."""

    if not contents or len(contents) > MAX_MANIFEST_BYTES:
        raise ArtifactError("Web Shell artifact manifest size is invalid")
    try:
        value = json.loads(
            contents.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_json_number,
            parse_float=_reject_json_number,
        )
    except (
        ArtifactError,
        RecursionError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
    ) as exc:
        raise ArtifactError("Web Shell artifact manifest is not strict JSON") from exc
    try:
        canonical = canonical_json_bytes(value)
    except (RecursionError, TypeError, UnicodeError, ValueError) as exc:
        raise ArtifactError("Web Shell artifact manifest is not canonical JSON") from exc
    if not isinstance(value, dict) or canonical != contents:
        raise ArtifactError("Web Shell artifact manifest is not canonical JSON")
    _validate_manifest(value)
    return value


def manifest_asset_records(manifest: dict[str, object]) -> tuple[AssetRecord, ...]:
    return _manifest_records(_object(manifest["assets"], label="assets")["files"], "asset")


def manifest_server_records(manifest: dict[str, object]) -> tuple[FileRecord, ...]:
    return _manifest_records(_object(manifest["server"], label="server")["files"], "server")


class ArtifactAssets:
    """Descriptor-bound, digest-verified access to one artifact asset tree."""

    def __init__(
        self,
        *,
        dist_descriptor: int,
        records: tuple[AssetRecord, ...],
        windows_directory: Directory | None = None,
        windows_stack: ExitStack | None = None,
    ) -> None:
        self._windows_directory = windows_directory
        self._windows_stack = windows_stack
        self._dist_descriptor = dist_descriptor
        self._records = {record.path: record for record in records}
        self._closed = False
        self._close_lock = threading.Lock()

    @classmethod
    def open(cls, artifact_root: Path) -> ArtifactAssets:
        if os.name == "nt":
            return cls._open_windows(artifact_root)
        root_descriptor = _open_root_directory(artifact_root)
        dist_descriptor = -1
        try:
            manifest_bytes = _read_named_regular(
                root_descriptor,
                "manifest.json",
                maximum=MAX_MANIFEST_BYTES,
            )
            manifest = load_manifest_bytes(manifest_bytes)
            dist_descriptor = _open_child_directory(root_descriptor, "dist")
            expected = manifest_asset_records(manifest)
            actual = _scan_asset_tree(dist_descriptor)
            if actual != expected:
                raise ArtifactError("Web Shell asset tree does not match its manifest")
            expected_digest = _object(manifest["assets"], label="assets")["tree_sha256"]
            if asset_tree_sha256(actual) != expected_digest:
                raise ArtifactError("Web Shell asset-tree digest does not match its manifest")
            return cls(dist_descriptor=dist_descriptor, records=actual)
        except Exception:
            if dist_descriptor >= 0:
                os.close(dist_descriptor)
            raise
        finally:
            os.close(root_descriptor)

    @classmethod
    def _open_windows(cls, artifact_root: Path) -> ArtifactAssets:
        from _web_shell_windows import Directory

        try:
            with ExitStack() as stack:
                root = Directory.open(artifact_root)
                stack.callback(root.close)
                manifest_bytes, _ = root.read("manifest.json", maximum=MAX_MANIFEST_BYTES)
                manifest = load_manifest_bytes(manifest_bytes)
                dist = stack.enter_context(root.child("dist"))
                actual = _scan_windows_asset_tree(dist)
                if actual != manifest_asset_records(manifest):
                    raise ArtifactError("Web Shell asset tree does not match its manifest")
                return cls(
                    dist_descriptor=-1,
                    records=actual,
                    windows_directory=dist,
                    windows_stack=stack.pop_all(),
                )
        except OSError as exc:
            raise ArtifactError("Web Shell Windows asset tree is unavailable or unsafe") from exc

    def close(self) -> None:
        with self._close_lock:
            if not self._closed:
                if self._windows_stack is not None:
                    self._windows_stack.close()
                else:
                    os.close(self._dist_descriptor)
                self._closed = True

    def contains(self, relative_path: str) -> bool:
        return relative_path in self._records

    def read(self, relative_path: str) -> tuple[bytes, AssetRecord]:
        with self._close_lock:
            return self._read(relative_path)

    def _read(self, relative_path: str) -> tuple[bytes, AssetRecord]:
        if self._closed:
            raise ArtifactError("Web Shell asset tree is closed")
        expected = self._records.get(relative_path)
        if expected is None:
            raise FileNotFoundError(relative_path)
        if self._windows_directory is not None:
            contents = _read_windows_relative(self._windows_directory, relative_path)
        else:
            contents = _read_relative_regular(
                self._dist_descriptor,
                relative_path,
                maximum=MAX_ASSET_FILE_BYTES,
            )
        observed = AssetRecord(
            path=relative_path,
            size=len(contents),
            sha256=f"sha256:{hashlib.sha256(contents).hexdigest()}",
        )
        if observed != expected:
            raise ArtifactError("Web Shell asset changed after artifact verification")
        return contents, expected


def _validate_manifest(manifest: dict[str, object]) -> None:
    _exact_keys(
        manifest,
        {
            "artifact",
            "assets",
            "build",
            "integration_contract",
            "legal",
            "schema_id",
            "schema_version",
            "server",
            "source",
            "support",
        },
        label="manifest",
    )
    version = manifest["schema_version"]
    if type(version) is not int or (manifest["schema_id"], version) not in (
        (SCHEMA_ID, SCHEMA_VERSION),
        ("branespace.web_shell_artifact_manifest.v2", 2),
    ):
        raise ArtifactError("Web Shell artifact manifest schema is unsupported")

    artifact = _object(manifest["artifact"], label="artifact")
    _exact_keys(artifact, {"version"}, label="artifact")
    _bounded_string(artifact["version"], label="artifact version")

    source = _object(manifest["source"], label="source")
    _exact_keys(source, {"commit"}, label="source")
    if not _COMMIT_PATTERN.fullmatch(_string(source["commit"], label="source commit")):
        raise ArtifactError("Web Shell source commit is invalid")

    build = _object(manifest["build"], label="build")
    _exact_keys(
        build,
        {
            "command",
            "dependency_sbom",
            "node",
            "npm",
            "package_json_path",
            "package_json_sha256",
            "package_lock_path",
            "package_lock_sha256",
            "qualified_build_receipt",
        },
        label="build",
    )
    if build["package_json_path"] != "provenance/package.json":
        raise ArtifactError("Web Shell package.json path is invalid")
    _digest(build["package_json_sha256"], label="package.json digest")
    if build["package_lock_path"] != "provenance/package-lock.json":
        raise ArtifactError("Web Shell package-lock path is invalid")
    _digest(build["package_lock_sha256"], label="package-lock digest")
    dependency_sbom = _object(build["dependency_sbom"], label="dependency SBOM")
    _exact_keys(dependency_sbom, {"format", "path", "sha256"}, label="dependency SBOM")
    if (
        dependency_sbom["format"] != "spdx-json-2.3"
        or dependency_sbom["path"] != "provenance/dependencies.spdx.json"
    ):
        raise ArtifactError("Web Shell dependency-SBOM coordinate is invalid")
    _digest(dependency_sbom["sha256"], label="dependency-SBOM digest")
    qualified_receipt = build["qualified_build_receipt"]
    if qualified_receipt is not None:
        receipt = _object(qualified_receipt, label="qualified-build receipt")
        _exact_keys(receipt, {"path", "sha256", "size"}, label="qualified-build receipt")
        if receipt["path"] != "provenance/qualified-build-receipt.json":
            raise ArtifactError("Web Shell qualified-build receipt path is invalid")
        _digest(receipt["sha256"], label="qualified-build receipt digest")
        receipt_size = _integer(receipt["size"], label="qualified-build receipt size")
        if not 1 <= receipt_size <= MAX_ASSET_FILE_BYTES:
            raise ArtifactError("Web Shell qualified-build receipt size is invalid")
    command = _array(build["command"], label="build.command")
    if not command or len(command) > 32:
        raise ArtifactError("Web Shell build command is invalid")
    for argument in command:
        _bounded_string(argument, label="build command argument", maximum=1024)
    _coordinate(build["node"], implementation="node", include_platform=True)
    _coordinate(build["npm"], implementation="npm", include_platform=False)

    assets = _object(manifest["assets"], label="assets")
    _exact_keys(
        assets,
        {"file_count", "files", "total_bytes", "tree_sha256"},
        label="assets",
    )
    records = manifest_asset_records(manifest)
    _validate_records(records, label="asset", require_index=True)
    total_bytes = sum(record.size for record in records)
    if assets["file_count"] != len(records) or assets["total_bytes"] != total_bytes:
        raise ArtifactError("Web Shell asset summary is invalid")
    _digest(assets["tree_sha256"], label="asset-tree digest")
    if assets["tree_sha256"] != asset_tree_sha256(records):
        raise ArtifactError("Web Shell asset-tree digest is invalid")

    server = _object(manifest["server"], label="server")
    _exact_keys(
        server,
        {"files", "path", "runtime", "source_sha256", "tree_sha256"},
        label="server",
    )
    if server["path"] != "server.py":
        raise ArtifactError("Web Shell server path is invalid")
    server_records = manifest_server_records(manifest)
    _validate_records(server_records, label="server", require_index=False)
    if tuple(record.path for record in server_records) not in (
        LEGACY_SERVER_SOURCE_PATHS,
        SERVER_SOURCE_PATHS,
    ):
        raise ArtifactError("Web Shell server source inventory is invalid")
    entry = next(record for record in server_records if record.path == "server.py")
    if server["source_sha256"] != entry.sha256:
        raise ArtifactError("Web Shell server entry digest is invalid")
    _digest(server["tree_sha256"], label="server tree digest")
    if server["tree_sha256"] != record_tree_sha256(server_records):
        raise ArtifactError("Web Shell server tree digest is invalid")
    _coordinate(server["runtime"], implementation="cpython", include_platform=True)

    integration = _object(manifest["integration_contract"], label="integration contract")
    _exact_keys(
        integration,
        {"bundle_path", "id", "sha256", "version"},
        label="integration contract",
    )
    if integration["id"] != INTEGRATION_CONTRACT_ID:
        raise ArtifactError("Web Shell integration-contract id is invalid")
    expected_contract = (
        STABLE_INTEGRATION_CONTRACT_BUNDLE_PATH
        if artifact["version"] == "0.1.0"
        else INTEGRATION_CONTRACT_BUNDLE_PATH
    )
    if integration["bundle_path"] != expected_contract:
        raise ArtifactError("Web Shell integration-contract bundle path is invalid")
    _digest(integration["sha256"], label="integration-contract digest")
    if _integer(integration["version"], label="integration contract version") != 2:
        raise ArtifactError("Web Shell integration-contract version is invalid")

    support = _object(manifest["support"], label="support")
    _exact_keys(
        support,
        {"browsers", "operating_systems"} | ({"profile_sha256"} if version == 2 else set()),
        label="support",
    )
    if version == 2:
        _digest(support["profile_sha256"], label="runtime support profile digest")
    _support_entries(
        support["operating_systems"],
        keys={"architecture", "name", "version"},
        label="operating systems",
    )
    browsers = _array(support["browsers"], label="browsers")
    if len(browsers) != 1:
        raise ArtifactError("Web Shell browsers envelope is invalid")
    validate_browser_coordinate(browsers[0], manifest_version=version)

    legal = _object(manifest["legal"], label="legal")
    legal_paths = {
        "dependency_bundle_manifest": "provenance/dependency-legal-bundle-manifest.json",
        "license": "legal/LICENSE",
        "copyright": "legal/COPYRIGHT",
        "licensing": "legal/LICENSING.md",
        "notice": "legal/NOTICE",
        "third_party_notices": "legal/THIRD_PARTY_NOTICES",
    }
    _exact_keys(legal, set(legal_paths) | {"license_texts"}, label="legal")
    for slot, expected_path in legal_paths.items():
        value = legal[slot]
        if value is None:
            continue
        entry_value = _object(value, label=f"legal.{slot}")
        _exact_keys(entry_value, {"path", "sha256", "size"}, label=f"legal.{slot}")
        if entry_value["path"] != expected_path:
            raise ArtifactError("Web Shell legal-file path is invalid")
        _digest(entry_value["sha256"], label="legal-file digest")
        size = _integer(entry_value["size"], label="legal-file size")
        if not 0 <= size <= MAX_ASSET_FILE_BYTES:
            raise ArtifactError("Web Shell legal-file size is invalid")
    license_texts = legal["license_texts"]
    if license_texts is not None:
        inventory = _object(license_texts, label="license texts")
        _exact_keys(
            inventory,
            {"file_count", "files", "root", "tree_sha256"},
            label="license texts",
        )
        if inventory["root"] != "legal/licenses":
            raise ArtifactError("Web Shell license-text root is invalid")
        records = _manifest_records(inventory["files"], "license text")
        _validate_records(records, label="license text", require_index=False)
        if inventory["file_count"] != len(records):
            raise ArtifactError("Web Shell license-text count is invalid")
        _digest(inventory["tree_sha256"], label="license-text tree digest")
        if inventory["tree_sha256"] != record_tree_sha256(records):
            raise ArtifactError("Web Shell license-text tree digest is invalid")


def _manifest_records(value: object, label: str) -> tuple[FileRecord, ...]:
    records: list[FileRecord] = []
    for item in _array(value, label=f"{label} files"):
        entry = _object(item, label=f"{label} file")
        _exact_keys(entry, {"path", "sha256", "size"}, label=f"{label} file")
        records.append(
            FileRecord(
                path=_string(entry["path"], label=f"{label} path"),
                size=_integer(entry["size"], label=f"{label} size"),
                sha256=_string(entry["sha256"], label=f"{label} digest"),
            )
        )
    return tuple(records)


def _validate_records(
    records: tuple[FileRecord, ...],
    *,
    label: str,
    require_index: bool,
) -> None:
    if not records or len(records) > MAX_ASSET_FILES:
        raise ArtifactError(f"Web Shell {label} file count is invalid")
    if tuple(sorted(records, key=lambda item: item.path)) != records:
        raise ArtifactError(f"Web Shell {label} file order is invalid")
    if len({record.path.casefold() for record in records}) != len(records):
        raise ArtifactError(f"Web Shell {label} paths collide")
    total_bytes = 0
    for record in records:
        _safe_relative_asset_path(record.path)
        if not 0 <= record.size <= MAX_ASSET_FILE_BYTES:
            raise ArtifactError(f"Web Shell {label} size is invalid")
        _digest(record.sha256, label=f"{label} digest")
        total_bytes += record.size
    if require_index and "index.html" not in {record.path for record in records}:
        raise ArtifactError("Web Shell artifact has no index.html")
    if total_bytes > MAX_ASSET_TREE_BYTES:
        raise ArtifactError(f"Web Shell {label} tree is too large")


def _coordinate(value: object, *, implementation: str, include_platform: bool) -> None:
    coordinate = _object(value, label=f"{implementation} coordinate")
    keys = {"implementation", "version"}
    if include_platform:
        keys |= {"architecture", "platform"}
    _exact_keys(coordinate, keys, label=f"{implementation} coordinate")
    if coordinate["implementation"] != implementation:
        raise ArtifactError(f"Web Shell {implementation} coordinate is invalid")
    for key in keys - {"implementation"}:
        _bounded_string(coordinate[key], label=f"{implementation} {key}")


def validate_browser_coordinate(value: object, *, manifest_version: int) -> dict[str, object]:
    """Validate exact browser evidence; native Firefox and Edge require v2."""
    browser = _object(value, label="browser")
    if browser.get("name") == "safari":
        digests = {
            "safari_executable_sha256",
            "safari_info_plist_sha256",
            "safaridriver_binary_sha256",
            "safaridriver_version_output_sha256",
        }
        keys = digests | {"name", "version", "build", "bundle_identifier", "safaridriver_version"}
    elif manifest_version == 2 and browser.get("name") == "firefox":
        digests = {
            "firefox_binary_sha256",
            "firefox_application_ini_sha256",
            "firefox_version_output_sha256",
            "geckodriver_binary_sha256",
            "geckodriver_version_output_sha256",
        }
        keys = digests | {
            "name",
            "version",
            "build",
            "platform",
            "architecture",
            "geckodriver_version",
        }
    elif manifest_version == 2 and browser.get("name") == "edge":
        digests = {
            "edge_binary_sha256",
            "msedgedriver_binary_sha256",
            "msedgedriver_version_output_sha256",
        }
        keys = digests | {"name", "version", "platform", "architecture", "msedgedriver_version"}
    else:
        raise ArtifactError("Web Shell browser envelope is unsupported")
    _support_entries([browser], keys=keys, label="browser")
    for key in digests:
        _digest(browser[key], label=f"browser {key}")
    if browser["name"] == "firefox" and (
        browser["platform"] != "linux"
        or browser["architecture"] not in {"arm64", "x86_64"}
        or re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", browser["version"]) is None
        or re.fullmatch(r"[0-9]{14}", browser["build"]) is None
        or re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", browser["geckodriver_version"]) is None
    ):
        raise ArtifactError("Web Shell Firefox coordinate is invalid")
    if browser["name"] == "edge":
        exact_version = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){3}"
        if (
            browser["platform"] != "win32"
            or browser["architecture"] not in {"x86_64", "arm64"}
            or re.fullmatch(exact_version, browser["version"]) is None
            or re.fullmatch(exact_version, browser["msedgedriver_version"]) is None
            or browser["version"].split(".")[:3] != browser["msedgedriver_version"].split(".")[:3]
        ):
            raise ArtifactError("Web Shell Edge coordinate is invalid")
    return dict(browser)


def _support_entries(value: object, *, keys: set[str], label: str) -> None:
    entries = tuple(_object(item, label=label) for item in _array(value, label=label))
    if len(entries) != 1:
        raise ArtifactError(f"Web Shell {label} envelope is invalid")
    for entry in entries:
        _exact_keys(entry, keys, label=label)
        for key in keys:
            _bounded_string(entry[key], label=f"{label} {key}")


def _read_windows_relative(root: Directory, relative: str) -> bytes:
    parts = _safe_relative_asset_path(relative).parts
    try:
        with ExitStack() as stack:
            directory = root
            for part in parts[:-1]:
                directory = stack.enter_context(directory.child(part))
            contents, _ = directory.read(parts[-1], maximum=MAX_ASSET_FILE_BYTES)
            return contents
    except OSError as exc:
        raise ArtifactError("Web Shell Windows asset is unavailable or unsafe") from exc


def _scan_windows_asset_tree(root: Directory) -> tuple[AssetRecord, ...]:
    records: list[AssetRecord] = []
    identities: set[tuple[int, bytes]] = set()
    total_bytes = 0

    def scan(directory: Directory, prefix: PurePosixPath, depth: int) -> None:
        nonlocal total_bytes
        if depth > MAX_ASSET_DEPTH:
            raise ArtifactError("Web Shell asset tree is too deep")
        before = directory.facts()
        entries = directory.entries(MAX_ASSET_FILES)
        if not entries and prefix.parts:
            raise ArtifactError("Web Shell asset tree contains an empty directory")
        for name, is_directory in entries:
            _safe_component(name)
            relative = prefix / name
            _safe_relative_asset_path(relative.as_posix())
            if is_directory:
                with directory.child(name) as child:
                    scan(child, relative, depth + 1)
            else:
                contents, facts = directory.read(name, maximum=MAX_ASSET_FILE_BYTES)
                if facts.identity in identities:
                    raise ArtifactError("Web Shell asset tree contains aliased files")
                identities.add(facts.identity)
                records.append(
                    AssetRecord(
                        relative.as_posix(),
                        len(contents),
                        f"sha256:{hashlib.sha256(contents).hexdigest()}",
                    )
                )
                total_bytes += len(contents)
                if len(records) > MAX_ASSET_FILES or total_bytes > MAX_ASSET_TREE_BYTES:
                    raise ArtifactError("Web Shell asset tree exceeds its resource bounds")
        if directory.facts() != before or directory.entries(MAX_ASSET_FILES) != entries:
            raise ArtifactError("Web Shell asset directory changed during verification")

    scan(root, PurePosixPath(), 0)
    return tuple(sorted(records, key=lambda item: item.path))


def _scan_asset_tree(root_descriptor: int) -> tuple[AssetRecord, ...]:
    records: list[AssetRecord] = []
    seen_files: set[tuple[int, int]] = set()
    total_bytes = 0

    def scan(directory_descriptor: int, prefix: PurePosixPath, depth: int) -> None:
        nonlocal total_bytes
        if depth > MAX_ASSET_DEPTH:
            raise ArtifactError("Web Shell asset tree is too deep")
        initial = os.fstat(directory_descriptor)
        names = sorted(os.listdir(directory_descriptor))
        if not names and prefix.parts:
            raise ArtifactError("Web Shell asset tree contains an empty directory")
        for name in names:
            _safe_component(name)
            status = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
            relative = prefix / name
            if stat.S_ISDIR(status.st_mode):
                child = _open_child_directory(directory_descriptor, name)
                try:
                    if _stable_file_state(os.fstat(child)) != _stable_file_state(status):
                        raise ArtifactError("Web Shell asset directory changed during verification")
                    scan(child, relative, depth + 1)
                    if _stable_file_state(os.fstat(child)) != _stable_file_state(status):
                        raise ArtifactError("Web Shell asset directory changed during verification")
                finally:
                    os.close(child)
            elif stat.S_ISREG(status.st_mode):
                if status.st_nlink != 1:
                    raise ArtifactError("Web Shell asset tree contains a linked file")
                inode = (status.st_dev, status.st_ino)
                if inode in seen_files:
                    raise ArtifactError("Web Shell asset tree contains aliased files")
                seen_files.add(inode)
                relative_text = relative.as_posix()
                _safe_relative_asset_path(relative_text)
                contents = _read_named_regular(
                    directory_descriptor,
                    name,
                    maximum=MAX_ASSET_FILE_BYTES,
                    expected=status,
                )
                records.append(
                    AssetRecord(
                        path=relative_text,
                        size=len(contents),
                        sha256=f"sha256:{hashlib.sha256(contents).hexdigest()}",
                    )
                )
                total_bytes += len(contents)
                if len(records) > MAX_ASSET_FILES or total_bytes > MAX_ASSET_TREE_BYTES:
                    raise ArtifactError("Web Shell asset tree exceeds its resource bounds")
            else:
                raise ArtifactError("Web Shell asset tree contains a non-regular entry")
        if _stable_file_state(os.fstat(directory_descriptor)) != _stable_file_state(initial):
            raise ArtifactError("Web Shell asset directory changed during verification")

    scan(root_descriptor, PurePosixPath(), 0)
    return tuple(sorted(records, key=lambda item: item.path))


def _open_root_directory(root: Path) -> int:
    try:
        path_status = root.lstat()
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ArtifactError("Web Shell artifact root is unavailable") from exc
    descriptor_status = os.fstat(descriptor)
    if not stat.S_ISDIR(path_status.st_mode) or _stable_file_state(
        path_status
    ) != _stable_file_state(descriptor_status):
        os.close(descriptor)
        raise ArtifactError("Web Shell artifact root is unsafe")
    return descriptor


def _open_child_directory(parent_descriptor: int, name: str) -> int:
    try:
        descriptor = os.open(
            name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=parent_descriptor,
        )
    except OSError as exc:
        raise ArtifactError("Web Shell artifact directory is unavailable") from exc
    if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ArtifactError("Web Shell artifact directory is unsafe")
    return descriptor


def _read_named_regular(
    directory_descriptor: int,
    name: str,
    *,
    maximum: int,
    expected: os.stat_result | None = None,
) -> bytes:
    try:
        named = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_descriptor)
    except OSError as exc:
        raise ArtifactError("Web Shell artifact file is unavailable") from exc
    try:
        opened = os.fstat(descriptor)
        baseline = named if expected is None else expected
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or _stable_file_state(opened) != _stable_file_state(named)
            or _stable_file_state(opened) != _stable_file_state(baseline)
            or opened.st_size > maximum
        ):
            raise ArtifactError("Web Shell artifact file is unsafe")
        chunks: list[bytes] = []
        remaining = opened.st_size
        while remaining:
            chunk = os.read(descriptor, min(64 * 1024, remaining))
            if not chunk:
                raise ArtifactError("Web Shell artifact file ended early")
            chunks.append(chunk)
            remaining -= len(chunk)
        if os.read(descriptor, 1):
            raise ArtifactError("Web Shell artifact file exceeds its declared size")
        if _stable_file_state(os.fstat(descriptor)) != _stable_file_state(opened):
            raise ArtifactError("Web Shell artifact file changed during verification")
        current = os.stat(name, dir_fd=directory_descriptor, follow_symlinks=False)
        if _stable_file_state(current) != _stable_file_state(opened):
            raise ArtifactError("Web Shell artifact file binding changed")
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _read_relative_regular(root_descriptor: int, relative: str, *, maximum: int) -> bytes:
    parts = _safe_relative_asset_path(relative).parts
    directory = os.dup(root_descriptor)
    try:
        for component in parts[:-1]:
            child = _open_child_directory(directory, component)
            os.close(directory)
            directory = child
        return _read_named_regular(directory, parts[-1], maximum=maximum)
    finally:
        os.close(directory)


def _safe_relative_asset_path(value: str) -> PurePosixPath:
    if not value or len(value.encode("utf-8")) > MAX_ASSET_PATH_BYTES or "\\" in value:
        raise ArtifactError("Web Shell asset path is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or len(path.parts) > MAX_ASSET_DEPTH:
        raise ArtifactError("Web Shell asset path is invalid")
    for component in path.parts:
        _safe_component(component)
    if path.as_posix() != value:
        raise ArtifactError("Web Shell asset path is not canonical")
    return path


def _safe_component(value: str) -> None:
    if (
        value in {"", ".", ".."}
        or not value.isascii()
        or not _SAFE_COMPONENT_PATTERN.fullmatch(value)
    ):
        raise ArtifactError("Web Shell artifact path component is invalid")


def _stable_file_state(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ArtifactError("JSON object contains duplicate keys")
        result[key] = value
    return result


def _reject_json_number(value: str) -> Any:
    raise ArtifactError(f"unsupported JSON number: {value}")


def _object(value: object, *, label: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ArtifactError(f"Web Shell {label} must be an object")
    return value


def _array(value: object, *, label: str) -> list[object]:
    if not isinstance(value, list):
        raise ArtifactError(f"Web Shell {label} must be an array")
    return value


def _string(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise ArtifactError(f"Web Shell {label} must be a string")
    return value


def _bounded_string(value: object, *, label: str, maximum: int = 256) -> str:
    text = _string(value, label=label)
    if not text or len(text.encode("utf-8")) > maximum or "\x00" in text:
        raise ArtifactError(f"Web Shell {label} is invalid")
    return text


def _integer(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArtifactError(f"Web Shell {label} must be an integer")
    return value


def _digest(value: object, *, label: str) -> str:
    text = _string(value, label=label)
    if not _DIGEST_PATTERN.fullmatch(text):
        raise ArtifactError(f"Web Shell {label} is invalid")
    return text


def _exact_keys(value: dict[str, object], expected: set[str], *, label: str) -> None:
    if set(value) != expected:
        raise ArtifactError(f"Web Shell {label} fields are invalid")
