"""Copy the desktop source set from pinned Git catalogs or explicit plugin.json paths.

No download, dependency installation, plugin import or lifecycle mutation occurs.
The audit inventory describes these R&D bundle inputs; it is not a release receipt.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from branespace.app.runtime.computer.platforms import LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS
from branespace.app.runtime.desktop.catalog import CATALOG_DIRECTORY, starter_plugin_ids
from branespace.app.runtime.plugins.manifest_io import parse_plugin_manifest
from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
from tools.release_foundation.bundle_io import safe_relative
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import (
    MAX_PINNED_FILE_BYTES,
    GitFiles,
    verify_and_capture_worktree,
)

_MAX_CATALOG_BYTES = 64 * 1024 * 1024
_LEGAL_NAMES = frozenset({"LICENSE", "LICENCE", "COPYING", "NOTICE", "THIRD_PARTY_NOTICES"})


@dataclass(frozen=True)
class PluginSource:
    root: Path
    commit: str
    catalog: str
    role: str = "starter plugin source"


def _inventory(project: list[PluginSource]) -> GitFiles:
    first = project[0]
    catalogs = [PurePosixPath(s.catalog) for s in project]
    roots = tuple(c.parent if c.name == "plugin.json" else c for c in catalogs)

    def selected(name: str) -> bool:
        path = PurePosixPath(safe_relative(name))
        return (
            path.name in {"plugin.json", "pyproject.toml"}
            or path.stem.upper() in _LEGAL_NAMES
            or any(path.is_relative_to(root) for root in roots)
        )

    _, files = verify_and_capture_worktree(first.root, first.commit, first.role, include=selected)
    return files


def _blob(files: GitFiles, path: PurePosixPath) -> bytes:
    if path not in files:
        raise ReleaseValidationError("starter source is absent from its exact pin")
    data, _ = files[path]
    if len(data) > MAX_PINNED_FILE_BYTES:
        raise ReleaseValidationError("starter source exceeds the release size limit")
    return data


def _manifests(source: PluginSource, files: GitFiles) -> list[PurePosixPath]:
    catalog = PurePosixPath("." if source.catalog == "." else safe_relative(source.catalog))
    if catalog.name == "plugin.json":
        if catalog not in files:
            raise ReleaseValidationError(
                "explicit starter manifest is absent from the pinned source"
            )
        if any(parent / "plugin.json" in files for parent in catalog.parent.parents):
            raise ReleaseValidationError(
                "explicit starter manifest is nested inside another plugin"
            )
        return [catalog]
    result = []
    for path in sorted(files):
        if path.name != "plugin.json" or not path.is_relative_to(catalog):
            continue
        relative = path.relative_to(catalog)
        # Match the existing discovery boundary: direct plugins or one group.
        if len(relative.parts) == 2 or (
            len(relative.parts) == 3 and path.parent.parent / "plugin.json" not in files
        ):
            result.append(path)
    return result


def _legal_files(manifest: PurePosixPath, files: GitFiles) -> list[PurePosixPath]:
    ancestors = set(manifest.parents)
    legal = sorted(
        path for path in files if path.parent in ancestors and path.stem.upper() in _LEGAL_NAMES
    )
    if not any(path.stem.upper() in {"LICENSE", "LICENCE", "COPYING"} for path in legal):
        raise ReleaseValidationError("starter plugin has no pinned license text")
    return legal


def _python_project(manifest: PurePosixPath, files: GitFiles) -> dict[str, object] | None:
    """Read static runtime requirements without importing a build backend."""
    for parent in manifest.parents:
        path = parent / "pyproject.toml"
        if path not in files:
            continue
        contents = _blob(files, path)
        try:
            project = tomllib.loads(contents.decode("utf-8")).get("project", {})
            dependencies = project.get("dependencies", [])
            dynamic = project.get("dynamic", [])
            if (
                type(dynamic) is not list
                or "dependencies" in dynamic
                or type(dependencies) is not list
                or len(dependencies) > 128
                or any(
                    type(item) is not str
                    or not item
                    or len(item) > 1024
                    or any(ord(char) < 32 for char in item)
                    for item in dependencies
                )
            ):
                raise ValueError("runtime requirements must be static and bounded")
        except (AttributeError, UnicodeError, ValueError) as error:
            raise ReleaseValidationError("starter Python requirements are invalid") from error
        return {
            "path": path.as_posix(),
            "sha256": "sha256:" + hashlib.sha256(contents).hexdigest(),
            "requirements": dependencies,
        }
    return None


def capture_starter_plugins(
    sources: tuple[PluginSource, ...], resources: Path, *, computer_plugin_id: str | None = None
) -> None:
    """Populate a new private build workspace, or fail without publishing an app."""
    required = starter_plugin_ids()
    if computer_plugin_id is not None:
        if computer_plugin_id not in LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS:
            raise ReleaseValidationError("starter target computer provider is unsupported")
        required = (required - LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS) | {computer_plugin_id}
    if not sources or len(sources) > 32:
        raise ReleaseValidationError("starter plugin sources are required and bounded")
    projects: dict[Path, list[PluginSource]] = {}
    for source in sources:
        project = projects.setdefault(source.root, [])
        if project and project[0].commit != source.commit:
            raise ReleaseValidationError("a starter repository has conflicting pins")
        project.append(source)

    root = resources / CATALOG_DIRECTORY
    records: dict[str, dict[str, object]] = {}
    pending: dict[Path, tuple[bytes, bool]] = {}
    total = 0

    def select(files: GitFiles, relative: PurePosixPath, destination: Path) -> None:
        nonlocal total
        if destination not in pending:
            total += len(_blob(files, relative))
            if total > _MAX_CATALOG_BYTES:
                raise ReleaseValidationError("starter catalog exceeds its size bound")
            pending[destination] = files[relative]

    for source_index, project in enumerate(projects.values()):
        # Hold one bounded Git inventory even when several catalogs share a checkout.
        files = _inventory(project)
        for source in project:
            for manifest_path in _manifests(source, files):
                manifest = parse_plugin_manifest(
                    _blob(files, manifest_path), phase=ManifestValidationPhase.SOURCE
                )
                if manifest.id not in required:
                    if PurePosixPath(source.catalog).name == "plugin.json":
                        raise ReleaseValidationError(
                            "explicit starter manifest is outside the selected set"
                        )
                    continue
                if manifest.id in records:
                    raise ReleaseValidationError("starter plugin identity has multiple sources")
                group = "runtimes" if manifest.runtime_artifacts else "stewards"
                destination = root / group / safe_relative(manifest.id)
                # A migration may also be a declared runtime artifact.
                declared = {"plugin.json", *manifest.runtime_artifacts, *manifest.migrations}
                for relative in sorted(declared):
                    relative = safe_relative(relative)
                    select(files, manifest_path.parent / relative, destination / relative)
                licenses = []
                for legal in _legal_files(manifest_path, files):
                    target = resources / "plugin-licenses" / str(source_index) / legal
                    select(files, legal, target)
                    licenses.append(target.relative_to(resources).as_posix())
                records[manifest.id] = {
                    "version": manifest.version,
                    "source": source_index,
                    "commit": source.commit,
                    "manifest": manifest_path.as_posix(),
                    "catalog_path": destination.relative_to(root).as_posix(),
                    "licenses": licenses,
                    "python_project": _python_project(manifest_path, files),
                }
        del files
    if set(records) != required:
        raise ReleaseValidationError("starter plugin sources do not cover the desktop catalog")
    # No output until all repositories, pins and declarations have passed.
    root.mkdir(mode=0o700)
    for group in ("stewards", "runtimes"):
        (root / group).mkdir(mode=0o700)
    captured = {}
    for destination, (contents, executable) in pending.items():
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with destination.open("xb") as stream:
            stream.write(contents)
        destination.chmod(0o700 if executable else 0o600)
        captured[destination.relative_to(resources).as_posix()] = {
            "sha256": "sha256:" + hashlib.sha256(contents).hexdigest(),
            "size": len(contents),
            "executable": executable,
        }
    audit = {
        "schema": "branespace.desktop_starter_inventory.v1",
        "release_qualified": False,
        "plugins": dict(sorted(records.items())),
        "files": dict(sorted(captured.items())),
    }
    path = resources / "starter-plugins.json"
    path.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)
