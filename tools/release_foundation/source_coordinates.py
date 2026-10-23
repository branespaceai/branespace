"""Closed source identities for standalone projects and the official plugin monorepo."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from tools.release_foundation.errors import ReleaseValidationError

MONOREPO_ID = "branespace_plugins"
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

        if not project.is_absolute() or project.resolve(strict=True) != project:
            raise ReleaseValidationError("source project path must be absolute and canonical")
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
