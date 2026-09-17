"""Optional ADR-165 context extension; available only to current conversation Runs."""

from collections.abc import Mapping
from typing import Any, Protocol

__all__ = ("AgentSkillsContextV1",)


class AgentSkillsContextV1(Protocol):
    def skill_catalog(self) -> Mapping[str, Any]:
        """Read this Run's bounded descriptors and exact explicit selections."""
        ...

    def read_skill_resource(self, *, skill_id: str, path: str = "SKILL.md") -> Mapping[str, Any]:
        """Read an admitted resource from the same revision, without effect authority."""
        ...
