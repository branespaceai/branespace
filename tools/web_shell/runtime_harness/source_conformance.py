"""Closed frozen-source conformance probes for non-inducible browser branches."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_process_no_output
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.legal.web_shell_legal_support import (
    LegalInputError,
    canonical_existing_path,
    capture_regular_file,
)

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_WEB_SOURCE = Path("shell/web")
_CONFORMANCE_TEST = Path("src/bootstrap/trustedShellWebCryptoUnavailable.test.ts")
_CONFORMANCE_FILES = (
    _WEB_SOURCE / "package.json",
    _WEB_SOURCE / "package-lock.json",
    _WEB_SOURCE / "tsconfig.json",
    _WEB_SOURCE / "vite.config.ts",
    _WEB_SOURCE / "serving/devShellProxy.ts",
    _WEB_SOURCE / "serving/preparationHeader.mjs",
    _WEB_SOURCE / "public/plugin-view-host.html",
    _WEB_SOURCE / "public/plugin-app-bootstrap.js",
    _WEB_SOURCE / "public/plugin-app-host.html",
    _WEB_SOURCE / "public/plugin-worker-app-host.html",
    Path("branespace/release_identity/__init__.py"),
)
_BOUND_SOURCE_FILES = (
    *_CONFORMANCE_FILES,
    _WEB_SOURCE / "src/bootstrap/trustedShellBootstrap.ts",
    _WEB_SOURCE / "src/bootstrap/trustedShellReattachment.ts",
    _WEB_SOURCE / _CONFORMANCE_TEST,
)
_GENERATION_SOURCE_FILES = (
    Path("branespace/app/services/governance/local_access/shell_session_reattachment/registry.py"),
    Path("branespace/app/services/governance/local_access/shell_session_reattachment/dtos.py"),
    Path("tests/integration/governance/authority/test_shell_session_reattachment_registry.py"),
)
_GENERATION_TEST = (
    "tests.integration.governance.authority.test_shell_session_reattachment_registry."
    "ShellSessionReattachmentRegistryTests."
    "test_generation_close_invalidates_recovery_without_disclosing_material"
)
_MAX_FILES = 8_192
_MAX_TOTAL_BYTES = 256 * 1024 * 1024
_TEST_TIMEOUT_SECONDS = 90.0


def require_webcrypto_unavailable_conformance(context: AcceptanceContext) -> str:
    """Run one exact unit branch that stable Safari cannot honestly induce."""

    _require_source_current(context)
    with tempfile.TemporaryDirectory(prefix="branespace-webcrypto-conformance-") as name:
        root = Path(name).resolve()
        web = _copy_web_conformance_source(_REPOSITORY_ROOT, root)
        temporary = root / "tmp"
        temporary.mkdir(mode=0o700)
        environment = _closed_environment(root, temporary)
        with _qualified_node_modules(context, web) as node_modules:
            _run(
                (
                    str(context.spec.node_executable),
                    str(node_modules / "vitest/vitest.mjs"),
                    "run",
                    "--no-cache",
                    "--configLoader",
                    "runner",
                    "--environment",
                    "jsdom",
                    _CONFORMANCE_TEST.as_posix(),
                ),
                cwd=web,
                environment=environment,
                timeout_seconds=_TEST_TIMEOUT_SECONDS,
                label="WebCrypto unavailable conformance test",
            )
    _require_source_current(context)
    return _conformance_digest(context)


def require_same_origin_generation_conformance(context: AcceptanceContext) -> str:
    """Run the exact generation-close branch hidden by relaunch port rotation."""

    _require_source_current(context)
    if context.installed_python is None:
        raise WebShellAcceptanceError("generation-close installed Python is unavailable")
    with tempfile.TemporaryDirectory(prefix="branespace-generation-conformance-") as name:
        root = Path(name).resolve()
        temporary = root / "tmp"
        temporary.mkdir(mode=0o700)
        _run(
            (
                str(context.installed_python),
                "-m",
                "unittest",
                _GENERATION_TEST,
            ),
            cwd=_REPOSITORY_ROOT,
            environment=_closed_environment(root, temporary),
            timeout_seconds=_TEST_TIMEOUT_SECONDS,
            label="generation-close source-unit conformance",
        )
    _require_source_current(context)
    files = {
        path.as_posix(): _digest(_capture_regular(_REPOSITORY_ROOT / path))
        for path in _GENERATION_SOURCE_FILES
    }
    return _digest(
        canonical_json_bytes(
            {
                "profile_id": "branespace.same_origin_generation_source_unit.v1",
                "runtime_pin": context.spec.runtime_pin,
                "source_files": files,
                "core_wheel_sha256": context.captures["core_wheel"].sha256,
            }
        )
    )


def _require_source_current(context: AcceptanceContext) -> None:
    try:
        verified = verify_exact_pinned_worktree(
            _REPOSITORY_ROOT,
            context.spec.runtime_pin,
            "WebCrypto conformance source",
        )
    except ReleaseValidationError as exc:
        raise WebShellAcceptanceError("WebCrypto conformance source changed") from exc
    if verified != _REPOSITORY_ROOT:
        raise WebShellAcceptanceError("WebCrypto conformance source root was invalid")


def _conformance_digest(context: AcceptanceContext) -> str:
    files = {
        path.as_posix(): _digest(_capture_regular(_REPOSITORY_ROOT / path))
        for path in _BOUND_SOURCE_FILES
    }
    payload = canonical_json_bytes(
        {
            "profile_id": "branespace.webcrypto_unavailable_source_unit.v1",
            "runtime_pin": context.spec.runtime_pin,
            "source_files": files,
            "node_executable_sha256": context.captures["node_executable"].sha256,
            "npm_cli_sha256": context.captures["npm_cli"].sha256,
            "shell_archive_sha256": context.captures["shell_archive"].sha256,
        }
    )
    return _digest(payload)


def _copy_regular_tree(source: Path, destination: Path) -> None:
    destination.mkdir(mode=0o700)
    count = 0
    total = 0
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        target = destination / relative
        try:
            status = path.lstat()
        except OSError as exc:
            raise WebShellAcceptanceError("WebCrypto conformance source was unreadable") from exc
        if stat.S_ISDIR(status.st_mode):
            target.mkdir(mode=0o700)
            continue
        if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
            raise WebShellAcceptanceError("WebCrypto conformance source tree was unsafe")
        contents = _capture_regular(path)
        count += 1
        total += len(contents)
        if count > _MAX_FILES or total > _MAX_TOTAL_BYTES:
            raise WebShellAcceptanceError("WebCrypto conformance source tree was oversized")
        target.write_bytes(contents)
        target.chmod(0o700 if status.st_mode & stat.S_IXUSR else 0o600)


def _copy_web_conformance_source(source: Path, destination: Path) -> Path:
    """Keep the pinned Vite inputs at their repository-relative paths."""
    for relative in _CONFORMANCE_FILES:
        contents = _capture_regular(source / relative)
        target = destination / relative
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(contents)
        target.chmod(0o600)
    web = destination / _WEB_SOURCE
    _copy_regular_tree(source / _WEB_SOURCE / "src", web / "src")
    return web


def _capture_regular(path: Path) -> bytes:
    try:
        return capture_regular_file(
            path, role="WebCrypto conformance source", maximum=_MAX_TOTAL_BYTES
        )
    except LegalInputError as exc:
        raise WebShellAcceptanceError(
            "WebCrypto conformance source file was unsafe or unreadable"
        ) from exc


def _closed_environment(root: Path, temporary: Path) -> dict[str, str]:
    environment = {
        "HOME": str(root),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(temporary),
        "NO_COLOR": "1",
        "NPM_CONFIG_AUDIT": "false",
        "NPM_CONFIG_FUND": "false",
        "NPM_CONFIG_LOGS_DIR": str(root / "npm-logs"),
        "NPM_CONFIG_OFFLINE": "true",
        "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
    }
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


@contextmanager
def _qualified_node_modules(
    context: AcceptanceContext,
    web: Path,
) -> Iterator[Path]:
    """Bind one disposable source tree to the exact retained A/B closure."""

    workspace = context.artifact_workspace
    if workspace is None:
        raise WebShellAcceptanceError("WebCrypto conformance artifact custody is unavailable")
    archive = context.captures["shell_archive"].contents
    try:
        before = workspace.validate_selected_artifact(archive)
        selected = canonical_existing_path(
            workspace.selected_node_modules,
            role="WebCrypto conformance qualified node_modules",
        )
    except (LegalInputError, WebShellAcceptanceError) as exc:
        raise WebShellAcceptanceError(
            "WebCrypto conformance dependency closure is unqualified"
        ) from exc
    if selected.name != "node_modules":
        raise WebShellAcceptanceError("WebCrypto conformance dependency closure is invalid")

    link = web / "node_modules"
    if os.path.lexists(link):
        raise WebShellAcceptanceError("WebCrypto conformance dependency binding was reused")
    binding_changed = False
    try:
        try:
            link.symlink_to(selected, target_is_directory=True)
        except OSError as exc:
            raise WebShellAcceptanceError(
                "WebCrypto conformance dependency binding failed"
            ) from exc
        binding_changed = _resolved_link(link) != selected
        if binding_changed:
            raise WebShellAcceptanceError("WebCrypto conformance dependency binding changed")
        yield selected
    finally:
        try:
            if not link.is_symlink() or _resolved_link(link) != selected:
                binding_changed = True
            if link.is_symlink():
                link.unlink()
        except OSError, WebShellAcceptanceError:
            binding_changed = True
        if os.path.lexists(link):
            binding_changed = True

        closure_changed = False
        try:
            after = workspace.validate_selected_artifact(archive)
            after_selected = canonical_existing_path(
                workspace.selected_node_modules,
                role="WebCrypto conformance qualified node_modules",
            )
            closure_changed = (
                after_selected != selected
                or after.artifact_sha256 != before.artifact_sha256
                or after.manifest_sha256 != before.manifest_sha256
            )
        except LegalInputError, WebShellAcceptanceError:
            closure_changed = True
        if binding_changed or closure_changed:
            raise WebShellAcceptanceError("WebCrypto conformance dependency closure changed")


def _resolved_link(link: Path) -> Path:
    try:
        if not link.is_symlink():
            raise WebShellAcceptanceError("WebCrypto conformance dependency binding changed")
        return link.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError("WebCrypto conformance dependency binding changed") from exc


def _run(
    command: tuple[str, ...],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout_seconds: float,
    label: str,
) -> None:
    try:
        run_process_no_output(
            command,
            cwd=cwd,
            environment=environment,
            timeout_seconds=timeout_seconds,
            label=label,
        )
    except ReleaseValidationError as exc:
        raise WebShellAcceptanceError(f"{label} failed") from exc


def _digest(contents: bytes) -> str:
    return f"sha256:{hashlib.sha256(contents).hexdigest()}"


__all__ = (
    "require_same_origin_generation_conformance",
    "require_webcrypto_unavailable_conformance",
)
