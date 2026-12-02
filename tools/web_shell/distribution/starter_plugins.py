"""Copy the onboarding source set from pinned Git catalogs or explicit plugin.json paths.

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
from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
from tools.release_foundation.bundle_io import git_bytes, read_pinned_file, safe_relative
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree

_MAX_CATALOG_BYTES = 64 * 1024 * 1024
_LEGAL_NAMES = frozenset({"LICENSE", "LICENCE", "COPYING", "NOTICE", "THIRD_PARTY_NOTICES"})


@dataclass(frozen=True)
class PluginSource:
    root: Path
    commit: str
    catalog: str
    role: str = "starter plugin source"


def _inventory(source: PluginSource) -> dict[PurePosixPath, bool]:
    result = {}
    for record in git_bytes(source.root, "ls-tree", "-r", "-z", source.commit).split(b"\0"):
        if not record:
            continue
        metadata, name = record.split(b"\t", 1)
        mode, kind, _object_id = metadata.split(b" ")
        if mode not in {b"100644", b"100755"} or kind != b"blob":
            raise ReleaseValidationError("starter source contains an unsupported Git entry")
        result[PurePosixPath(safe_relative(name.decode("utf-8")))] = mode == b"100755"
    return result


def _manifests(source: PluginSource, files: set[PurePosixPath]) -> list[PurePosixPath]:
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


def _legal_files(manifest: PurePosixPath, files: set[PurePosixPath]) -> list[PurePosixPath]:
    ancestors = set(manifest.parents)
    legal = sorted(
        path for path in files if path.parent in ancestors and path.stem.upper() in _LEGAL_NAMES
    )
    if not any(path.stem.upper() in {"LICENSE", "LICENCE", "COPYING"} for path in legal):
        raise ReleaseValidationError("starter plugin has no pinned license text")
    return legal


def _python_project(
    source: PluginSource, manifest: PurePosixPath, files: set[PurePosixPath]
) -> dict[str, object] | None:
    """Read static runtime requirements without importing a build backend."""
    for parent in manifest.parents:
        path = parent / "pyproject.toml"
        if path not in files:
            continue
        contents = read_pinned_file(source, path)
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
    pins: dict[Path, str] = {}
    inventories: dict[Path, dict[PurePosixPath, bool]] = {}
    for source in sources:
        if source.root in pins and pins[source.root] != source.commit:
            raise ReleaseValidationError("a starter repository has conflicting pins")
        if source.root not in pins:
            verify_exact_pinned_worktree(source.root, source.commit, source.role)
            pins[source.root] = source.commit
            inventories[source.root] = _inventory(source)

    root = resources / CATALOG_DIRECTORY
    root.mkdir(mode=0o700)
    for group in ("stewards", "runtimes"):
        (root / group).mkdir(mode=0o700)
    records: dict[str, dict[str, object]] = {}
    captured: dict[str, dict[str, object]] = {}
    total = 0

    def copy(source: PluginSource, relative: PurePosixPath, destination: Path) -> bytes:
        nonlocal total
        contents = read_pinned_file(source, relative)
        key = destination.relative_to(resources).as_posix()
        if key in captured:
            return contents
        total += len(contents)
        if total > _MAX_CATALOG_BYTES:
            raise ReleaseValidationError("starter catalog exceeds its size bound")
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Both bytes and executable mode come from the immutable Git tree.
        mode = 0o700 if inventories[source.root][relative] else 0o600
        with destination.open("xb") as stream:
            stream.write(contents)
        destination.chmod(mode)
        captured[key] = {
            "sha256": "sha256:" + hashlib.sha256(contents).hexdigest(),
            "size": len(contents),
            "executable": bool(mode & 0o111),
        }
        return contents

    # Parse the captured manifest through the same bounded inert reader as Core.
    # This scratch file is never inside a discoverable catalog.
    probe = resources / ".starter-manifest.json"
    try:
        for source in sources:
            files = set(inventories[source.root])
            source_index = list(pins).index(source.root)
            for manifest_path in _manifests(source, files):
                contents = read_pinned_file(source, manifest_path)
                probe.write_bytes(contents)
                probe.chmod(0o600)
                manifest = load_plugin_manifest(probe, phase=ManifestValidationPhase.SOURCE)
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
                    copy(source, manifest_path.parent / relative, destination / relative)
                licenses = []
                for legal in _legal_files(manifest_path, files):
                    target = resources / "plugin-licenses" / str(source_index) / legal
                    copy(source, legal, target)
                    licenses.append(target.relative_to(resources).as_posix())
                records[manifest.id] = {
                    "version": manifest.version,
                    "source": source_index,
                    "commit": source.commit,
                    "manifest": manifest_path.as_posix(),
                    "catalog_path": destination.relative_to(root).as_posix(),
                    "licenses": licenses,
                    "python_project": _python_project(source, manifest_path, files),
                }
    finally:
        probe.unlink(missing_ok=True)
    if set(records) != required:
        raise ReleaseValidationError("starter plugin sources do not cover onboarding")
    audit = {
        "schema": "branespace.desktop_starter_inventory.v1",
        "release_qualified": False,
        "plugins": dict(sorted(records.items())),
        "files": dict(sorted(captured.items())),
    }
    path = resources / "starter-plugins.json"
    path.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)
