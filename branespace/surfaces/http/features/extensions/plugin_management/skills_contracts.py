from collections.abc import Mapping
from typing import Any, Protocol


class SkillManagementRejected(ValueError):
    """A safe, user-actionable skill management error."""


class SkillManagementEndpoint(Protocol):
    def list_skills(self) -> Mapping[str, Any]: ...
    def read_package(self, skill_id: str) -> Mapping[str, Any]: ...
    def save_package(self, body: Mapping[str, Any]) -> Mapping[str, Any]: ...
