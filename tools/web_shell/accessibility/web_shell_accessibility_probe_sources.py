"""Digest the closed source bundle for the fixed accessibility probe."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from tools.compatibility.compatibility_primitives import CompatibilityLockError, read_regular_file

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_SOURCE_BUNDLE_DOMAIN = b"branespace.web-shell-accessibility-probe-source-bundle.v1\0"
ACCESSIBILITY_PROBE_SOURCE_PATHS = (
    "tools/web_shell_acceptance_phases/spatial_semantics_inventory.py",
    "tools/web_shell_acceptance_phases/spatial_semantics_observer.py",
    "tools/web_shell/accessibility/web_shell_accessibility_probe.py",
    "tools/web_shell/accessibility/web_shell_accessibility_probe_cli.py",
    "tools/web_shell/accessibility/web_shell_accessibility_probe_sources.py",
)


def accessibility_probe_source_sha256(
    repository_root: Path = _REPOSITORY_ROOT,
) -> str:
    """Hash every exact probe-owned executable source without path discovery."""

    try:
        resolved_root = repository_root.resolve(strict=True)
    except OSError as exc:
        raise CompatibilityLockError(
            "Web Shell accessibility probe source root is unavailable"
        ) from exc
    if repository_root != resolved_root or not resolved_root.is_dir():
        raise CompatibilityLockError("Web Shell accessibility probe source root is not canonical")
    sources = tuple(
        (
            relative_path,
            read_regular_file(
                resolved_root.joinpath(*relative_path.split("/")),
                label=f"Web Shell accessibility probe source {relative_path}",
            ),
        )
        for relative_path in ACCESSIBILITY_PROBE_SOURCE_PATHS
    )
    return _source_bundle_sha256(sources)


def _source_bundle_sha256(sources: Sequence[tuple[str, bytes]]) -> str:
    if len(sources) != len(ACCESSIBILITY_PROBE_SOURCE_PATHS) or {
        path for path, _contents in sources
    } != set(ACCESSIBILITY_PROBE_SOURCE_PATHS):
        raise CompatibilityLockError("Web Shell accessibility probe source membership is invalid")
    digest = hashlib.sha256()
    digest.update(_SOURCE_BUNDLE_DOMAIN)
    for relative_path, contents in sorted(sources, key=lambda item: item[0]):
        if type(relative_path) is not str or type(contents) is not bytes:
            raise CompatibilityLockError("Web Shell accessibility probe source entry is invalid")
        try:
            encoded_path = relative_path.encode("ascii")
        except UnicodeEncodeError as exc:
            raise CompatibilityLockError(
                "Web Shell accessibility probe source path is invalid"
            ) from exc
        digest.update(len(encoded_path).to_bytes(4, "big"))
        digest.update(encoded_path)
        digest.update(len(contents).to_bytes(8, "big"))
        digest.update(contents)
    return f"sha256:{digest.hexdigest()}"


__all__ = (
    "ACCESSIBILITY_PROBE_SOURCE_PATHS",
    "accessibility_probe_source_sha256",
)
