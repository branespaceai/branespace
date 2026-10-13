from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from branespace.app.services.extensions.management.skills.catalog import (
    installed_skills,
    skill_snapshot,
)
from branespace.app.services.extensions.management.skills.invocation import resolve_explicit_skills
from branespace.kernel.domain.agents.skills.skill_resources import (
    validate_skill_request,
    validate_skill_result,
)


class RunSkillResources:
    """One admitted catalog, immutable staged resources, and content-free read receipts."""

    def __init__(self, *, home: Path, roots, goal, record, storage_provider, workspace=None):
        self._home = home
        self._skills = {
            skill.id: skill
            for skill in installed_skills(home, roots, storage_provider=storage_provider)
        }
        self._explicit = resolve_explicit_skills("\n".join(goal), tuple(self._skills.values()))
        self._record = record
        self._workspace = workspace
        self._materialized: dict[str, str] = {}
        self._reads = 0
        self._bytes = 0
        self._catalog_recorded = False

    def catalog(self, payload):
        validate_skill_request("skill_catalog", payload)
        result = {
            "schema_version": 1,
            "skills": [skill.descriptor() for skill in self._skills.values()],
            "explicit": list(self._explicit),
        }
        validate_skill_result("skill_catalog", result)
        if not self._catalog_recorded:
            # Descriptions are context, not durable provenance.
            self._record(
                "catalog",
                {
                    "skills": [
                        {"skill_id": skill.id, "revision": skill.runtime_artifact_revision}
                        for skill in self._skills.values()
                    ],
                    "explicit": list(self._explicit),
                },
            )
            self._catalog_recorded = True
        return result

    def read(self, payload):
        validate_skill_request("skill_read", payload)
        if not self._catalog_recorded or self._reads >= 32:
            raise ValueError(
                "Read the catalog first; at most 32 skill reads are available per Run."
            )
        skill = self._skills.get(payload["skill_id"])
        if skill is None:
            raise ValueError("Skill is not in this Run's catalog.")
        root = PurePosixPath(skill.declaration.path).parent
        contents = {
            str(PurePosixPath(path).relative_to(root)): content
            for path, content in skill_snapshot(self._home, skill).contents
            if PurePosixPath(path).is_relative_to(root)
        }
        content = contents.get(payload["path"])
        if content is None:
            raise ValueError("Resource is not declared in this skill revision.")
        try:
            text = content.decode("utf-8")
        except UnicodeError:
            text = "Binary resource; use the materialized file with an authorized computer tool."
        if len(text.encode("utf-8")) > 65536:
            raise ValueError("Skill text exceeds 64 KiB; split it into supporting resources.")
        if self._bytes + len(text.encode("utf-8")) > 262144:
            raise ValueError("Skill text reads exceed the 256 KiB Run budget.")
        if self._workspace is not None and skill.id not in self._materialized:
            from .workspace import materialize_skill

            self._materialized[skill.id] = materialize_skill(self._workspace.inputs, contents)
        result = {
            "schema_version": 1,
            "skill_id": skill.id,
            "path": payload["path"],
            "revision": skill.runtime_artifact_revision,
            "text": text,
            "resource_paths": sorted(contents),
            "workspace_path": self._materialized.get(skill.id, ""),
        }
        validate_skill_result("skill_read", result)
        self._record(
            "read",
            {
                "skill_id": skill.id,
                "revision": skill.runtime_artifact_revision,
                "path": payload["path"],
                "resource_digest": "sha256:" + hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content),
                "selection": "explicit" if skill.id in self._explicit else "agent",
            },
        )
        self._reads += 1
        self._bytes += len(text.encode("utf-8"))
        return result
