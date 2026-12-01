"""Validate the locked source inputs used by Web Shell review and acceptance."""

from collections.abc import Mapping
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.source_coordinates import SourcePin
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError


def canonical_directory(path: Path, *, label: str) -> Path:
    if not isinstance(path, Path) or not path.is_absolute():
        raise WebShellAcceptanceError(f"{label} path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise WebShellAcceptanceError(f"{label} is unavailable") from exc
    if resolved != path or path.is_symlink() or not path.is_dir():
        raise WebShellAcceptanceError(f"{label} must be a canonical directory")
    return resolved


def require_locked_repositories(
    repositories: Mapping[str, Path],
    source_pins: Mapping[str, object],
) -> None:
    role_to_pin = {
        "ollama_provider": "ollama_provider",
        "openai_provider": "openai_provider",
        "public_text_link_filter": "public_text_link_filter",
        "spatial_local_lexical": "spatial_local_lexical",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer": "macos_computer_resource",
    }
    if set(repositories) != set(role_to_pin):
        raise WebShellAcceptanceError("Web Shell repository-role inventory is invalid")
    verified = set()
    for role, pin_id in role_to_pin.items():
        coordinate = source_pins.get(pin_id)
        try:
            pin = SourcePin.parse(pin_id, coordinate)
            root = pin.repository_root(canonical_directory(repositories[role], label=role))
            if (root, pin.commit) not in verified:
                verify_exact_pinned_worktree(root, pin.commit, f"Web Shell {role}")
                verified.add((root, pin.commit))
        except ReleaseValidationError as exc:
            raise WebShellAcceptanceError("Web Shell source repository differs") from exc
