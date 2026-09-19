from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactSnapshot,
    snapshot_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.kernel.domain.extensions.skills import PluginSkillDeclaration
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)


def skill_source_roots(home: Path, roots: Iterable[str | Path]) -> tuple[Path, ...]:
    """The node's explicitly owned plugin installation directory, plus configured roots."""
    return tuple(dict.fromkeys([*(Path(root) for root in roots), home / "plugins"]))


@dataclass(frozen=True)
class InstalledSkill:
    plugin_id: str
    plugin_version: str
    manifest_digest: str
    runtime_artifact_revision: str
    declaration: PluginSkillDeclaration

    @property
    def id(self) -> str:
        return f"{self.plugin_id}:{self.declaration.name}"

    def descriptor(self) -> dict[str, str]:
        return {
            "id": self.id,
            "plugin_id": self.plugin_id,
            "plugin_version": self.plugin_version,
            "name": self.declaration.name,
            "description": self.declaration.description,
            "manifest_digest": self.manifest_digest,
            "runtime_artifact_revision": self.runtime_artifact_revision,
        }


def installed_skills(home: Path, roots: Iterable[str | Path]) -> tuple[InstalledSkill, ...]:
    lifecycle, lifecycle_error = lifecycle_records_for_home(home)
    statuses, activation_error = activation_statuses_for_home(home)
    if lifecycle_error or activation_error:
        raise ValueError("The plugin lifecycle is unavailable.")
    discovery = discover_source_plugins(skill_source_roots(home, roots))
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle,
        activation_candidates=discover_activation_manifest_candidates(discovery),
        activation_statuses=statuses,
    )
    result = tuple(
        InstalledSkill(
            record.plugin_id,
            record.version,
            record.manifest_digest,
            record.runtime_artifact_revision,
            skill,
        )
        for record in activated
        if record.runtime_artifact_revision
        for skill in record.manifest.skills
    )
    if len(result) > 128:
        raise ValueError("At most 128 active skills can be available to one Run.")
    return result


def skill_snapshot(home: Path, skill: InstalledSkill) -> PluginRuntimeArtifactSnapshot:
    return snapshot_plugin_runtime_artifact_stage(
        app_home=home,
        plugin_id=skill.plugin_id,
        runtime_artifact_revision=skill.runtime_artifact_revision,
    )
