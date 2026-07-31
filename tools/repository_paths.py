"""Stable repository paths for repository-owned tooling and tests."""

from __future__ import annotations

from pathlib import Path
from typing import Final

_REPOSITORY_MARKERS: Final = (
    Path("pyproject.toml"),
    Path("BRANESPACE_PROJECT_BLUEPRINT.md"),
    Path("branespace/__init__.py"),
)


def find_repository_root(module_file: str | Path) -> Path:
    """Find the branespace repository containing a module path."""
    resolved = Path(module_file).resolve()
    for candidate in resolved.parents:
        if all((candidate / marker).is_file() for marker in _REPOSITORY_MARKERS):
            return candidate
    raise RuntimeError(f"branespace repository root not found from {resolved}")


REPOSITORY_ROOT: Final = find_repository_root(__file__)
