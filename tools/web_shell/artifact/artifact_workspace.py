"""Private deterministic A/B Web Shell build and strict artifact custody."""

from __future__ import annotations

import io
import os
import tarfile
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_gate_runner.materialization import materialize_pinned_checkout
from tools.release_support.identity import CORE_VERSION
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.artifact.web_shell_artifact import (
    ArtifactIdentity,
    ArtifactSpec,
    WebShellArtifactError,
    build_artifact,
    validate_artifact_bytes,
    validate_manifest_bytes,
)
from tools.web_shell.artifact.web_shell_build_receipt import (
    QualifiedBuildReceiptError,
    validate_qualified_build_receipt_bytes,
)
from tools.web_shell.distribution.web_shell_input_tree import capture_web_shell_input_tree
from tools.web_shell.distribution.web_shell_offline_npm import (
    WebShellOfflineNpmError,
    closed_npm_environment,
    install_locked_dependencies,
    run_locked_build,
)
from tools.web_shell.legal import web_shell_legal
from tools.web_shell.legal.web_shell_legal import (
    LegalBundleSpec,
    _ProjectLegalPolicy,
    build_legal_bundle,
)
from tools.web_shell.legal.web_shell_legal_inventory import load_lock
from tools.web_shell.legal.web_shell_legal_redistribution import capture_dist
from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    capture_regular_file,
    capture_tree,
    digest,
    strict_json,
)

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_ARCHIVE_RECEIPT = "branespace-web-shell/provenance/qualified-build-receipt.json"
_ARTIFACT_VERSION = CORE_VERSION


@dataclass(frozen=True, slots=True)
class ArtifactBuildRecord:
    """One exact private build result and the fields admitted to phase evidence."""

    package_json_sha256: str
    package_lock_sha256: str
    authenticated_cache_inventory_sha256: str
    installed_lock_closure_tree_sha256: str
    dist_tree_sha256: str
    legal_bundle_manifest_sha256: str
    qualified_build_receipt_sha256: str
    archive_sha256: str
    manifest_sha256: str
    archive_path: Path = field(repr=False)
    npm_cache: Path = field(repr=False)
    node_modules: Path = field(repr=False)
    source_root: Path = field(repr=False)

    def evidence(self, build_id: str) -> dict[str, str]:
        return {
            f"build_{build_id}_{name}": value
            for name, value in (
                ("package_json_sha256", self.package_json_sha256),
                ("package_lock_sha256", self.package_lock_sha256),
                (
                    "authenticated_cache_inventory_sha256",
                    self.authenticated_cache_inventory_sha256,
                ),
                (
                    "installed_lock_closure_tree_sha256",
                    self.installed_lock_closure_tree_sha256,
                ),
                ("dist_tree_sha256", self.dist_tree_sha256),
                ("legal_bundle_manifest_sha256", self.legal_bundle_manifest_sha256),
                (
                    "qualified_build_receipt_sha256",
                    self.qualified_build_receipt_sha256,
                ),
                ("archive_sha256", self.archive_sha256),
                ("manifest_sha256", self.manifest_sha256),
            )
        }


@dataclass(slots=True)
class WebShellArtifactQualificationWorkspace:
    """One private workspace whose qualified A build serves later strict rows."""

    context: AcceptanceContext = field(repr=False)
    root: Path = field(repr=False)
    _project_legal_policy: _ProjectLegalPolicy | None = field(default=None, repr=False)
    _repository_root: Path = field(default=_REPOSITORY_ROOT, repr=False)
    _builds: tuple[ArtifactBuildRecord, ArtifactBuildRecord] | None = field(
        default=None,
        init=False,
        repr=False,
    )
    _qualified_source_root: Path | None = field(default=None, init=False, repr=False)
    _qualified_cache_sha256: str | None = field(default=None, init=False, repr=False)

    @property
    def selected_npm_cache(self) -> Path:
        return self._selected().npm_cache

    @property
    def selected_node_modules(self) -> Path:
        return self._selected().node_modules

    def validate_selected_artifact(self, contents: bytes) -> ArtifactIdentity:
        """Strictly revalidate captured selected bytes against qualified private custody."""

        selected = self._selected()
        source_root = self._qualified_source_root
        cache_sha256 = self._qualified_cache_sha256
        if source_root is None or cache_sha256 is None:
            raise WebShellAcceptanceError("Web Shell artifact authority is not qualified")
        self._require_authorities_current(source_root, cache_sha256)
        try:
            identity = validate_artifact_bytes(
                contents,
                strict_public=True,
                dependency_npm_cache=selected.npm_cache,
                dependency_node_modules=selected.node_modules,
                _project_legal_policy=self._project_legal_policy,
            )
        except WebShellArtifactError as exc:
            raise WebShellAcceptanceError(
                "selected Web Shell artifact strict validation failed"
            ) from exc
        if identity.artifact_sha256 != selected.archive_sha256:
            raise WebShellAcceptanceError("selected Web Shell artifact identity changed")
        return identity

    def qualify(self) -> dict[str, str | bool]:
        """Run exact A/B builds once and bind both to the caller-selected archive."""

        if self._builds is not None:
            raise WebShellAcceptanceError("Web Shell artifact qualification was reused")
        self._require_project_legal_assignment()
        source_root = self._require_source_current()
        cache_sha256 = self._capture_cache()
        selected_bytes = self.context.captures["shell_archive"].contents
        try:
            try:
                selected_identity = validate_artifact_bytes(selected_bytes)
                selected_manifest = validate_manifest_bytes(selected_identity.manifest_bytes)
            except WebShellArtifactError as exc:
                raise WebShellAcceptanceError("selected Web Shell archive is invalid") from exc
            receipt_bytes = _receipt_bytes(selected_bytes, selected_manifest)
            try:
                receipt = validate_qualified_build_receipt_bytes(receipt_bytes)
            except QualifiedBuildReceiptError as exc:
                raise WebShellAcceptanceError(
                    "selected Web Shell build receipt is invalid"
                ) from exc
            self._require_selected_coordinates(selected_manifest, receipt)
            first = self._build_one("a", selected_manifest, receipt, receipt_bytes)
            second = self._build_one("b", selected_manifest, receipt, receipt_bytes)
            self._require_equal_selected(first, second, selected_bytes, selected_identity)
            self._builds = (first, second)
            self._qualified_source_root = source_root
            self._qualified_cache_sha256 = cache_sha256
            return {
                **first.evidence("a"),
                **second.evidence("b"),
                "selected_archive_byte_identical": True,
                "selected_manifest_byte_identical": True,
                "build_receipt_byte_identical": True,
                "dist_byte_identical": True,
                "legal_bundle_byte_identical": True,
            }
        finally:
            self._require_authorities_current(source_root, cache_sha256)

    def _selected(self) -> ArtifactBuildRecord:
        if self._builds is None:
            raise WebShellAcceptanceError("Web Shell artifact custody is not qualified")
        return self._builds[0]

    def _require_project_legal_assignment(self) -> None:
        if self._project_legal_policy is not None:
            return
        if (
            web_shell_legal.PROJECT_LICENSE_SHA256 is None
            or web_shell_legal.PROJECT_COPYRIGHT_SHA256 is None
            or web_shell_legal.PROJECT_LICENSING_SHA256 is None
            or web_shell_legal.PROJECT_NOTICE_SHA256 is None
        ):
            raise WebShellAcceptanceError("Web Shell project legal identity is unassigned")

    def _require_source_current(self) -> Path:
        try:
            return verify_exact_pinned_worktree(
                self._repository_root,
                self.context.spec.runtime_pin,
                "Web Shell A/B source",
            )
        except ReleaseValidationError as exc:
            raise WebShellAcceptanceError("Web Shell A/B source changed") from exc

    def _capture_cache(self) -> str:
        try:
            return capture_web_shell_input_tree(self.context.spec.npm_cache)
        except ReleaseValidationError as exc:
            raise WebShellAcceptanceError("Web Shell npm cache changed") from exc

    def _require_authorities_current(self, source_root: Path, cache_sha256: str) -> None:
        if self._require_source_current() != source_root or self._capture_cache() != cache_sha256:
            raise WebShellAcceptanceError("Web Shell A/B input authority changed")

    def _require_selected_coordinates(
        self,
        manifest: Mapping[str, object],
        receipt: Mapping[str, object],
    ) -> None:
        source = _mapping(manifest.get("source"), label="selected source")
        artifact = _mapping(manifest.get("artifact"), label="selected artifact")
        build = _mapping(manifest.get("build"), label="selected build")
        if (
            source.get("commit") != self.context.spec.runtime_pin
            or artifact.get("version") != _ARTIFACT_VERSION
            or tuple(build.get("command", ())) != tuple(receipt["commands"][-1]["argv"])
            or receipt["source"]["commit"] != self.context.spec.runtime_pin
        ):
            raise WebShellAcceptanceError("selected Web Shell build coordinates differ")
        toolchain = _mapping(receipt.get("toolchain"), label="selected toolchain")
        node = _mapping(toolchain.get("node"), label="selected Node")
        npm = _mapping(toolchain.get("npm"), label="selected npm")
        if (
            node.get("executable_sha256") != self.context.captures["node_executable"].sha256
            or npm.get("cli_sha256") != self.context.captures["npm_cli"].sha256
        ):
            raise WebShellAcceptanceError("selected Web Shell toolchain files differ")
        actual = _host_toolchain_coordinates(self.context, receipt, private_root=self.root)
        if actual != {"node": dict(node), "npm": dict(npm)}:
            raise WebShellAcceptanceError("selected Web Shell host toolchain differs")

    def _build_one(
        self,
        build_id: str,
        manifest: Mapping[str, object],
        receipt: Mapping[str, object],
        receipt_bytes: bytes,
    ) -> ArtifactBuildRecord:
        environment = _closed_environment(self.root)
        try:
            checkout = materialize_pinned_checkout(
                self._repository_root,
                expected_commit=self.context.spec.runtime_pin,
                role=f"web_shell_{build_id}",
                workspace=self.root,
                environment=environment,
            )
            web = checkout / "shell/web"
            home = self.root / f"npm-home-{build_id}"
            home.mkdir(mode=0o700)
            node_modules = install_locked_dependencies(
                node_executable=self.context.spec.node_executable,
                npm_cli=self.context.spec.npm_cli,
                npm_cache=self.context.spec.npm_cache,
                web_root=web,
                private_home=home,
            )
            _require_installed_tool_coordinates(web, node_modules, receipt)
            epoch = receipt.get("source_date_epoch")
            if type(epoch) is not int:
                raise WebShellAcceptanceError("Web Shell receipt lacks SOURCE_DATE_EPOCH")
            dist = run_locked_build(
                node_executable=self.context.spec.node_executable,
                web_root=web,
                private_home=home,
                source_date_epoch=epoch,
            )
            dist_capture = capture_dist(dist)
            retained_root = self.root / f"retained-{build_id}"
            retained_root.mkdir(mode=0o700)
            retained_node_modules = retained_root / "node_modules"
            retained_dist = retained_root / "dist"
            _move_private_tree(node_modules, retained_node_modules)
            _move_private_tree(dist, retained_dist)
            verify_exact_pinned_worktree(
                checkout,
                self.context.spec.runtime_pin,
                f"Web Shell build {build_id} source",
            )
            legal_root = self.root / f"legal-{build_id}"
            legal = build_legal_bundle(
                LegalBundleSpec(
                    output=legal_root,
                    source_root=checkout,
                    npm_cache=self.context.spec.npm_cache,
                    node_modules=retained_node_modules,
                    dist_root=retained_dist,
                    source_date_epoch=epoch,
                    document_namespace=(
                        f"https://branespace.ai/spdx/web-shell/{CORE_VERSION}/"
                        + self.context.spec.runtime_pin
                    ),
                ),
                _project_legal_policy=self._project_legal_policy,
            )
            receipt_path = self.root / f"qualified-build-receipt-{build_id}.json"
            _write_private_file(receipt_path, receipt_bytes)
            archive_path = self.root / f"web-shell-{build_id}.tar.gz"
            identity = build_artifact(
                ArtifactSpec(
                    output=archive_path,
                    dist_root=retained_dist,
                    dependency_sbom=None,
                    artifact_version=_ARTIFACT_VERSION,
                    build_command=tuple(receipt["commands"][-1]["argv"]),
                    node=dict(_mapping(manifest["build"], label="manifest build")["node"]),
                    npm=dict(_mapping(manifest["build"], label="manifest build")["npm"]),
                    server_runtime=dict(
                        _mapping(manifest["server"], label="manifest server")["runtime"]
                    ),
                    operating_systems=tuple(
                        dict(item)
                        for item in _mapping(manifest["support"], label="manifest support")[
                            "operating_systems"
                        ]
                    ),
                    browsers=tuple(
                        dict(item)
                        for item in _mapping(manifest["support"], label="manifest support")[
                            "browsers"
                        ]
                    ),
                    legal_files={
                        "license": None,
                        "copyright": None,
                        "licensing": None,
                        "notice": None,
                        "third_party_notices": None,
                    },
                    license_texts_root=None,
                    dependency_legal_bundle=legal_root,
                    dependency_node_modules=retained_node_modules,
                    qualified_build_receipt=receipt_path,
                    dependency_npm_cache=self.context.spec.npm_cache,
                    strict_public=True,
                ),
                _project_legal_policy=self._project_legal_policy,
                _source_repository_root=checkout,
            )
        except (
            LegalInputError,
            ReleaseValidationError,
            WebShellArtifactError,
            WebShellOfflineNpmError,
        ) as exc:
            raise WebShellAcceptanceError(
                f"Web Shell deterministic build {build_id} failed"
            ) from exc
        return ArtifactBuildRecord(
            package_json_sha256=receipt["source"]["package_json"]["sha256"],
            package_lock_sha256=receipt["source"]["package_lock"]["sha256"],
            authenticated_cache_inventory_sha256=receipt["offline_cache"]["inventory_sha256"],
            installed_lock_closure_tree_sha256=receipt["toolchain"][
                "installed_lock_closure_tree_sha256"
            ],
            dist_tree_sha256=dist_capture.tree_sha256,
            legal_bundle_manifest_sha256=legal.manifest_sha256,
            qualified_build_receipt_sha256=digest(receipt_bytes),
            archive_sha256=identity.artifact_sha256,
            manifest_sha256=identity.manifest_sha256,
            archive_path=archive_path,
            npm_cache=self.context.spec.npm_cache,
            node_modules=retained_node_modules,
            source_root=checkout,
        )

    def _require_equal_selected(
        self,
        first: ArtifactBuildRecord,
        second: ArtifactBuildRecord,
        selected_bytes: bytes,
        selected_identity: object,
    ) -> None:
        first_bytes = _capture(first.archive_path, label="Web Shell build A archive")
        second_bytes = _capture(second.archive_path, label="Web Shell build B archive")
        if first_bytes != second_bytes or first_bytes != selected_bytes:
            raise WebShellAcceptanceError("Web Shell A/B archives differ from selection")
        if first.evidence("x") != second.evidence("x"):
            raise WebShellAcceptanceError("Web Shell A/B build records differ")
        if first.archive_sha256 != getattr(selected_identity, "artifact_sha256", None):
            raise WebShellAcceptanceError("Web Shell selected archive identity differs")
        try:
            for build in (first, second):
                validate_artifact_bytes(
                    selected_bytes,
                    strict_public=True,
                    dependency_npm_cache=build.npm_cache,
                    dependency_node_modules=build.node_modules,
                    _project_legal_policy=self._project_legal_policy,
                )
                verify_exact_pinned_worktree(
                    build.source_root,
                    self.context.spec.runtime_pin,
                    "Web Shell materialized A/B source",
                )
        except (ReleaseValidationError, WebShellArtifactError) as exc:
            raise WebShellAcceptanceError(
                "selected Web Shell strict A/B validation failed"
            ) from exc


@contextmanager
def web_shell_artifact_workspace(
    context: AcceptanceContext,
    *,
    _project_legal_policy: _ProjectLegalPolicy | None = None,
    _repository_root: Path = _REPOSITORY_ROOT,
) -> Iterator[WebShellArtifactQualificationWorkspace]:
    """Create one private workspace retained through every fixed phase and result check."""

    with tempfile.TemporaryDirectory(prefix="branespace-web-shell-artifact-") as raw:
        root = Path(raw).resolve()
        os.chmod(root, 0o700)
        yield WebShellArtifactQualificationWorkspace(
            context=context,
            root=root,
            _project_legal_policy=_project_legal_policy,
            _repository_root=_repository_root,
        )


def _receipt_bytes(raw: bytes, manifest: Mapping[str, object]) -> bytes:
    build = _mapping(manifest.get("build"), label="selected build")
    record = _mapping(build.get("qualified_build_receipt"), label="selected receipt")
    if record.get("path") != "provenance/qualified-build-receipt.json":
        raise WebShellAcceptanceError("selected Web Shell receipt path differs")
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
            stream = archive.extractfile(_ARCHIVE_RECEIPT)
            if stream is None:
                raise WebShellAcceptanceError("selected Web Shell receipt is unavailable")
            contents = stream.read(16 * 1024 * 1024 + 1)
    except (OSError, tarfile.TarError) as exc:
        raise WebShellAcceptanceError("selected Web Shell receipt is unavailable") from exc
    if (
        len(contents) != record.get("size")
        or len(contents) > 16 * 1024 * 1024
        or digest(contents) != record.get("sha256")
    ):
        raise WebShellAcceptanceError("selected Web Shell receipt identity differs")
    return contents


def _host_toolchain_coordinates(
    context: AcceptanceContext,
    receipt: Mapping[str, object],
    *,
    private_root: Path,
) -> dict[str, object]:
    toolchain = _mapping(receipt.get("toolchain"), label="selected toolchain")
    _mapping(toolchain.get("node"), label="selected Node")
    _mapping(toolchain.get("npm"), label="selected npm")
    node = context.spec.node_executable
    npm = context.spec.npm_cli
    if node.parent.name != "bin" or npm.parent.name != "bin" or npm.name != "npm-cli.js":
        raise WebShellAcceptanceError("Web Shell toolchain layout is invalid")
    node_output = _version_output(
        (str(node), "--version"),
        cwd=_REPOSITORY_ROOT,
        private_root=private_root,
    )
    npm_output = _version_output(
        (str(node), str(npm), "--version"),
        cwd=_REPOSITORY_ROOT,
        private_root=private_root,
    )
    node_version = node_output.decode("utf-8").strip().removeprefix("v")
    npm_version = npm_output.decode("utf-8").strip()
    try:
        node_tree = capture_tree(
            node.parent.parent, role="Node distribution", maximum_file_bytes=512 * 1024 * 1024
        )
        npm_tree = capture_tree(npm.parent.parent, role="npm package tree")
    except LegalInputError as exc:
        raise WebShellAcceptanceError("Web Shell host toolchain tree is invalid") from exc
    return {
        "node": {
            "distribution_tree_sha256": node_tree.tree_sha256,
            "executable_sha256": context.captures["node_executable"].sha256,
            "implementation": "node",
            "version": node_version,
            "version_output_sha256": digest(node_output),
        },
        "npm": {
            "cli_path": "bin/npm-cli.js",
            "cli_sha256": context.captures["npm_cli"].sha256,
            "implementation": "npm",
            "package_tree_sha256": npm_tree.tree_sha256,
            "version": npm_version,
            "version_output_sha256": digest(npm_output),
        },
    }


def _require_installed_tool_coordinates(
    web_root: Path,
    node_modules: Path,
    receipt: Mapping[str, object],
) -> None:
    toolchain = _mapping(receipt.get("toolchain"), label="selected toolchain")
    package_lock = _capture(
        web_root / "package-lock.json",
        label="Web Shell package lock",
    )
    package_json = _capture(
        web_root / "package.json",
        label="Web Shell package.json",
    )
    try:
        lock = load_lock(package_lock, package_json)
        for key, package_name, entrypoint in (
            ("typescript", "typescript", "bin/tsc"),
            ("vite", "vite", "bin/vite.js"),
        ):
            expected = _mapping(toolchain.get(key), label=f"selected {key}")
            _require_package_tool(
                node_modules,
                lock=lock,
                package_name=package_name,
                entrypoint=entrypoint,
                expected=expected,
            )
        plugin = _mapping(toolchain.get("vite_plugin_solid"), label="selected Vite Solid")
        _require_package_tool(
            node_modules,
            lock=lock,
            package_name="vite-plugin-solid",
            entrypoint=None,
            expected=plugin,
        )
    except LegalInputError as exc:
        raise WebShellAcceptanceError("Web Shell installed toolchain differs") from exc


def _require_package_tool(
    node_modules: Path,
    *,
    lock: object,
    package_name: str,
    entrypoint: str | None,
    expected: Mapping[str, object],
) -> None:
    lock_path = f"node_modules/{package_name}"
    entry = lock.entries.get(lock_path)
    if type(entry) is not dict:
        raise WebShellAcceptanceError("Web Shell build tool lock entry is missing")
    root = node_modules / package_name
    try:
        tree = capture_tree(root, role=f"Web Shell {package_name} package")
        package = strict_json(
            capture_regular_file(
                root / "package.json",
                role=f"Web Shell {package_name} package.json",
                maximum=4 * 1024 * 1024,
            ),
            role=f"Web Shell {package_name} package.json",
        )
    except LegalInputError as exc:
        raise WebShellAcceptanceError("Web Shell installed build tool is invalid") from exc
    actual = {
        "lock_integrity": entry.get("integrity"),
        "package_tree_sha256": tree.tree_sha256,
        "version": package.get("version"),
    }
    if entrypoint is not None:
        actual.update(
            {
                "entrypoint_path": f"node_modules/{package_name}/{entrypoint}",
                "entrypoint_sha256": digest(
                    _capture(root / entrypoint, label=f"Web Shell {package_name} entrypoint")
                ),
            }
        )
    if dict(expected) != actual:
        raise WebShellAcceptanceError("Web Shell installed build tool differs")


def _version_output(
    arguments: tuple[str, ...],
    *,
    cwd: Path,
    private_root: Path,
) -> bytes:
    try:
        raw = run_captured_process_bytes(
            arguments,
            cwd=cwd,
            environment=_closed_environment(private_root),
            timeout_seconds=15,
            label="Web Shell toolchain version",
            maximum_bytes=4096,
            child_umask=0o077,
        )
        text = raw.decode("utf-8")
    except (ReleaseValidationError, UnicodeError) as exc:
        raise WebShellAcceptanceError("Web Shell toolchain version is invalid") from exc
    if not text.strip() or "\0" in text or "\r" in text:
        raise WebShellAcceptanceError("Web Shell toolchain version is invalid")
    return raw


def _closed_environment(root: Path) -> dict[str, str]:
    temporary = root / "tmp"
    temporary.mkdir(mode=0o700, exist_ok=True)
    return closed_npm_environment(home=root, temporary=temporary)


def _capture(path: Path, *, label: str) -> bytes:
    try:
        return capture_regular_file(path, role=label, maximum=512 * 1024 * 1024)
    except LegalInputError as exc:
        raise WebShellAcceptanceError(f"{label} is unavailable") from exc


def _write_private_file(path: Path, contents: bytes) -> None:
    descriptor = -1
    try:
        descriptor = os.open(
            path,
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        view = memoryview(contents)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise WebShellAcceptanceError("Web Shell receipt write made no progress")
            view = view[written:]
        os.fsync(descriptor)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell receipt could not be retained") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _move_private_tree(source: Path, target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise WebShellAcceptanceError("Web Shell build custody target was reused")
    try:
        os.rename(source, target)
    except OSError as exc:
        raise WebShellAcceptanceError("Web Shell build custody move failed") from exc
    if not target.is_dir() or target.is_symlink():
        raise WebShellAcceptanceError("Web Shell build custody tree is invalid")


def _mapping(value: object, *, label: str) -> dict[str, object]:
    if type(value) is not dict:
        raise WebShellAcceptanceError(f"Web Shell {label} is invalid")
    return value


__all__ = (
    "ArtifactBuildRecord",
    "WebShellArtifactQualificationWorkspace",
    "web_shell_artifact_workspace",
)
