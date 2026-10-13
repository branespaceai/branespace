from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path, PurePosixPath

from branespace.app.services.extensions.management.skills.catalog import (
    installed_skills,
    skill_snapshot,
)
from branespace.app.services.extensions.management.skills.commands import install_skill_package
from branespace.kernel.domain.extensions._plugin_manifest_shape import is_skill_only_manifest
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.extensions.plugin_management.skills_contracts import (
    SkillManagementRejected,
)


class AppSkillManagementEndpoint:
    def __init__(self, *, home: Path, roots, storage_provider):
        if storage_provider is None:
            raise TypeError("Skill management requires selected storage.")
        self.home, self.roots = home, tuple(Path(root) for root in roots)
        self._provider = storage_provider

    def requires_runtime_reconciliation(self, plugin_id):
        if not plugin_id.startswith("local.skills.") or "/" in plugin_id or "\\" in plugin_id:
            return True
        try:
            value = json.loads((self.home / "plugins" / plugin_id / "plugin.json").read_text())
            manifest = PluginManifest.from_mapping(value)
            return manifest.id != plugin_id or not is_skill_only_manifest(value)
        except OSError, ValueError:
            return True

    def list_skills(self):
        try:
            return {
                "skills": [
                    skill.descriptor()
                    for skill in installed_skills(
                        self.home, self.roots, storage_provider=self._provider
                    )
                ]
            }
        except ValueError:
            raise SkillManagementRejected("The skills catalog is unavailable.") from None

    def read_package(self, skill_id):
        try:
            skills = installed_skills(self.home, self.roots, storage_provider=self._provider)
        except ValueError:
            raise SkillManagementRejected("The skills catalog is unavailable.") from None
        skill = next((skill for skill in skills if skill.id == skill_id), None)
        if skill is None:
            raise SkillManagementRejected("The skill is unavailable; enable its plugin first.")
        snapshot = skill_snapshot(self.home, skill)
        files = {}
        for selected in skills:
            if selected.plugin_id != skill.plugin_id:
                continue
            root = PurePosixPath(selected.declaration.path).parent
            for path, content in snapshot.contents:
                if PurePosixPath(path).is_relative_to(root):
                    relative = PurePosixPath(selected.declaration.name) / PurePosixPath(
                        path
                    ).relative_to(root)
                    files[str(relative)] = base64.b64encode(content).decode("ascii")
        return {
            "skill": skill.descriptor(),
            "files": files,
            "editable": skill.plugin_id.startswith("local.skills."),
        }

    def save_package(self, body):
        try:
            files = {
                path: base64.b64decode(value, validate=True)
                for path, value in body["files"].items()
            }
        except ValueError, binascii.Error:
            raise SkillManagementRejected("Skill files must use valid base64 encoding.") from None
        try:
            return install_skill_package(
                storage_provider=self._provider,
                home=self.home,
                roots=self.roots,
                files=files,
                plugin_id=body.get("plugin_id"),
                expected_manifest_digest=body.get("expected_manifest_digest"),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id="local.node.operator",
            )
        except ValueError as exc:
            raise SkillManagementRejected(str(exc)) from None
        except RuntimeError:
            raise SkillManagementRejected(
                "The skill plugin could not be activated; inspect Plugins."
            ) from None
