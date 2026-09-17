"""Inert, bounded plugin skill declarations (ADR-165)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from branespace.kernel.domain.extensions._plugin_manifest_shape import (
    PluginManifestValidationError,
)

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
MAX_PLUGIN_SKILLS = 64


@dataclass(frozen=True)
class PluginSkillDeclaration:
    name: str
    description: str
    path: str

    def as_mapping(self) -> dict[str, str]:
        return {"name": self.name, "description": self.description, "path": self.path}


def parse_skill_declarations(
    value: Any, *, runtime_artifacts: tuple[str, ...]
) -> tuple[PluginSkillDeclaration, ...]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, str | bytes)
        or len(value) > MAX_PLUGIN_SKILLS
    ):
        raise PluginManifestValidationError("skills must be a bounded array.")
    result = []
    names: set[str] = set()
    roots: list[PurePosixPath] = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != {"name", "description", "path"}:
            raise PluginManifestValidationError("skills require name, description, and path.")
        name, description, path = item["name"], item["description"], item["path"]
        if not isinstance(name, str) or len(name) > 64 or not _NAME.fullmatch(name):
            raise PluginManifestValidationError("skill name must use lowercase words and hyphens.")
        if name in names:
            raise PluginManifestValidationError("skill names must be unique within a plugin.")
        if (
            not isinstance(description, str)
            or not description.strip()
            or len(description) > 1024
            or "\x00" in description
        ):
            raise PluginManifestValidationError("skill description must contain 1–1024 characters.")
        if (
            not isinstance(path, str)
            or path not in runtime_artifacts
            or PurePosixPath(path).name != "SKILL.md"
            or PurePosixPath(path).parent.name != name
        ):
            raise PluginManifestValidationError(
                "skill path must declare an artifact at <skill-name>/SKILL.md."
            )
        names.add(name)
        root = PurePosixPath(path).parent
        if any(root.is_relative_to(other) or other.is_relative_to(root) for other in roots):
            raise PluginManifestValidationError("Skill resource roots must not overlap.")
        roots.append(root)
        result.append(PluginSkillDeclaration(name, description, path))
    return tuple(result)
