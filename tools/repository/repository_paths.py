"""Stable repository paths for repository-owned tooling and tests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

_REPOSITORY_MARKERS: Final = (
    Path("pyproject.toml"),
    Path("docs/vision/VISION.md"),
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


@dataclass(frozen=True, slots=True)
class OwnedDirectory:
    """Immediate entries derived from the repository's declared owned paths."""

    path: str
    files: tuple[str, ...]
    directories: tuple[str, ...]

    @property
    def entry_count(self) -> int:
        return len(self.files) + len(self.directories)


def inspect_owned_directories(owned_paths: tuple[str, ...]) -> tuple[OwnedDirectory, ...]:
    """Count every owned file type and implicit ancestor, without following symlinks.

    Callers supply normalized repository-relative paths from their ownership
    inventory. This describes that inventory, not ignored or external trees.
    Convention files still count; any mixing treatment belongs to the policy.
    """
    entries: dict[str, tuple[set[str], set[str]]] = {".": (set(), set())}
    for raw_path in owned_paths:
        path = PurePosixPath(raw_path)
        entries.setdefault(path.parent.as_posix(), (set(), set()))[0].add(path.name)
        for parent in path.parents:
            if parent == PurePosixPath("."):
                break
            entries.setdefault(parent.parent.as_posix(), (set(), set()))[1].add(parent.name)
    return tuple(
        OwnedDirectory(path, tuple(sorted(files)), tuple(sorted(directories)))
        for path, (files, directories) in sorted(entries.items())
    )
