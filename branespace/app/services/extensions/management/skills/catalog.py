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
    configuration_facts_for_home,
    configuration_facts_for_session,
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


def installed_skills(
    home: Path, roots: Iterable[str | Path], *, storage_provider
) -> tuple[InstalledSkill, ...]:
    if storage_provider is None:
        raise TypeError("Skill inspection requires selected storage.")
    (lifecycle, lifecycle_error), (statuses, activation_error) = configuration_facts_for_home(
        home, storage_provider=storage_provider
    )
    if lifecycle_error or activation_error:
        raise ValueError("The plugin lifecycle is unavailable.")
    return _installed_skills(home, roots, lifecycle, statuses)


def installed_skills_in_session(home, roots, *, storage):
    """Reuse turn acceptance's existing coherent reader and writer custody."""
    storage.require_coherent_read()
    lifecycle, statuses = configuration_facts_for_session(storage)
    return _installed_skills(home, roots, lifecycle, statuses)


def _installed_skills(home, roots, lifecycle, statuses):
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
