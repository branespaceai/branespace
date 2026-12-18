"""Closed source identities for standalone projects and the official plugin monorepo."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType

from tools.release_foundation.errors import ReleaseValidationError

MONOREPO_ID = "branespace_plugins"
COMPACTION_PLUGIN_ID = "ai.branespace.context.compaction"
COMPACTION_PROJECT = "context.compaction"


def compaction_source_subpath(agentic_subpath: str) -> str:
    """The stable Agentic catalog includes both declared projects from one immutable checkout."""
    if agentic_subpath != "agentic_engine":
        raise ReleaseValidationError(
            "the stable Agentic catalog requires the official plugin monorepo"
        )
    return COMPACTION_PROJECT


# These source-pinned contract stewards form the installed 0.1.0 Core catalog.
CORE_STEWARD_DIRECTORIES = (
    "core.agent_runtime",
    "core.artifacts",
    "core.computer_resources",
    "core.context_assembly",
    "core.conversations",
    "core.domain_records",
    "core.memory",
    "core.models",
    "core.relevance",
    "core.remote_tool_catalog_caller",
    "core.settings",
    "core.spatial_semantics",
    "core.tools",
)
CORE_STEWARD_LAYOUT = tuple((name, f"ai.branespace.{name}") for name in CORE_STEWARD_DIRECTORIES)
PROJECT_BY_ROLE = MappingProxyType(
    {
        "core": "branespace",
        "ollama_provider": "provider.ollama",
        "openai_provider": "provider.openai",
        "public_text_link_filter": "provider.public_text_link_filter",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer_resource": "agentic_computer_resource_local",
        "spatial_local_lexical": "spatial.local_lexical",
    }
)

# Catalog role -> (manifest directory within its project, plugin key in the lock).
EXTERNAL_CATALOG_LAYOUT = MappingProxyType(
    {
        "ollama_provider": (PurePosixPath("."), "ollama"),
        "openai_provider": (PurePosixPath("."), "openai"),
        "public_text_link_filter": (PurePosixPath("."), "public_text_link_filter"),
        "agentic_engine": (PurePosixPath("."), "agentic_engine"),
        "memory": (PurePosixPath("."), "memory"),
        "macos_computer_resource": (
            PurePosixPath("plugins/provider.computer.local_macos"),
            "macos_computer_resource",
        ),
        "spatial_local_lexical": (PurePosixPath("."), "spatial_local_lexical"),
    }
)


@dataclass(frozen=True, slots=True)
class SourcePin:
    """A repository commit and project subtree, independent of its local checkout path."""

    repository_id: str
    commit: str
    source_subpath: str = "."

    @classmethod
    def parse(cls, role: str, value: Mapping[str, object]) -> SourcePin:
        project = PROJECT_BY_ROLE.get(role)
        if project is None or not isinstance(value, Mapping):
            raise ReleaseValidationError("source role or coordinate is unsupported")
        commit = value.get("commit")
        if type(commit) is not str or re.fullmatch(r"[0-9a-f]{40}", commit) is None:
            raise ReleaseValidationError("source commit must be lowercase 40-hex")
        standalone = {"repository_id": project, "commit": commit}
        monorepo = {
            "repository_id": MONOREPO_ID,
            "commit": commit,
            "source_subpath": project,
        }
        if dict(value) == standalone:
            return cls(project, commit)
        if role != "core" and dict(value) == monorepo:
            return cls(MONOREPO_ID, commit, project)
        raise ReleaseValidationError("source repository and project do not match their role")

    def as_dict(self) -> dict[str, str]:
        value = {"repository_id": self.repository_id, "commit": self.commit}
        if self.source_subpath != ".":
            value["source_subpath"] = self.source_subpath
        return value

    def repository_root(self, project: Path) -> Path:
        """Resolve an explicitly supplied project path without searching its ancestors."""

        try:
            canonical = project.is_absolute() and project.resolve(strict=True) == project
            available = project.is_dir()
        except OSError as exc:
            raise ReleaseValidationError("source project is unavailable") from exc
        if not canonical or not available:
            raise ReleaseValidationError("source project must be an absolute canonical directory")
        if self.source_subpath == ".":
            return project
        if project.name != self.source_subpath:
            raise ReleaseValidationError("source project path differs from its locked subpath")
        return project.parent

    @property
    def tree_expression(self) -> str:
        return (
            f"{self.commit}^{{tree}}"
            if self.source_subpath == "."
            else f"{self.commit}:{self.source_subpath}"
        )


def locate_project_source(role: str, project: Path, commit: str) -> tuple[SourcePin, Path]:
    """Recognize only a standalone checkout or the role's direct monorepo child.

    The caller supplies the project directory. Full Git/index/worktree verification
    is still required on the returned repository root; this does not admit source.
    """

    expected = PROJECT_BY_ROLE.get(role)
    if expected is None:
        raise ReleaseValidationError("source project role is unsupported")
    try:
        (project / ".git").lstat()
    except FileNotFoundError:
        standalone = role == "core"
    else:
        standalone = True
    value = (
        {"repository_id": expected, "commit": commit}
        if standalone
        else {
            "repository_id": MONOREPO_ID,
            "commit": commit,
            "source_subpath": expected,
        }
    )
    pin = SourcePin.parse(role, value)
    return pin, pin.repository_root(project)
