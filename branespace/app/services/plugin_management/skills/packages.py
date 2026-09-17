from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import PurePosixPath

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_path

MAX_SKILL_FILE_BYTES = 1024 * 1024
MAX_SKILL_PACKAGE_BYTES = 8 * 1024 * 1024
MAX_SKILL_FILES = 256


def skill_metadata(content: bytes) -> tuple[str, str]:
    """Parse portable frontmatter as inert YAML, never Python objects or instructions."""
    import yaml

    if len(content) > MAX_SKILL_FILE_BYTES:
        raise ValueError("SKILL.md exceeds the 1 MiB limit.")
    try:
        text = content.decode("utf-8-sig")
        lines = text.splitlines()
        if not lines or lines[0] != "---":
            raise ValueError("SKILL.md needs YAML frontmatter with name and description.")
        end = lines.index("---", 1)
        # Parse only the small metadata header; aliases have no use in portable skills.
        header = "\n".join(lines[1:end])
        if len(header.encode("utf-8")) > 16384:
            raise ValueError("Skill frontmatter exceeds 16 KiB.")
        if any(
            isinstance(token, (yaml.AliasToken, yaml.AnchorToken)) for token in yaml.scan(header)
        ):
            raise ValueError("Skill frontmatter must not contain YAML aliases or anchors.")
        node = yaml.compose(header, Loader=yaml.SafeLoader)
        if not isinstance(node, yaml.MappingNode):
            raise ValueError("Skill frontmatter must be an object.")
        keys = []
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.value in keys:
                raise ValueError("Skill frontmatter keys must be unique scalar names.")
            keys.append(key.value)
        metadata = yaml.safe_load(header)
        if not isinstance(metadata, dict):
            raise ValueError("Skill frontmatter must be an object.")
        return metadata["name"], metadata["description"]
    except (UnicodeError, KeyError, RecursionError, yaml.YAMLError) as exc:
        raise ValueError("SKILL.md has invalid UTF-8 or YAML frontmatter.") from exc


def wrap_skill_files(
    files: Mapping[str, bytes], *, plugin_id: str, version: str = "0.1.0"
) -> tuple[dict, dict[str, bytes]]:
    """Wrap one skill folder or a collection of folders; retain every portable byte."""
    if not files or len(files) > MAX_SKILL_FILES:
        raise ValueError("Import requires 1–256 files.")
    if sum(len(content) for content in files.values()) > MAX_SKILL_PACKAGE_BYTES:
        raise ValueError("Skill package exceeds 8 MiB.")
    for path, content in files.items():
        validate_runtime_artifact_path(path)
        if not isinstance(content, bytes) or len(content) > MAX_SKILL_FILE_BYTES:
            raise ValueError("Skill files must contain at most 1 MiB each.")
    roots: list[tuple[PurePosixPath, str, str]] = []
    for path, content in sorted(files.items()):
        if PurePosixPath(path).name == "SKILL.md":
            name, description = skill_metadata(content)
            roots.append((PurePosixPath(path).parent, name, description))
    if not roots:
        raise ValueError("No SKILL.md found in the imported files.")
    wrapped: dict[str, bytes] = {}
    for path, content in files.items():
        owners = [
            (root, name) for root, name, _ in roots if PurePosixPath(path).is_relative_to(root)
        ]
        if len(owners) != 1:
            raise ValueError("Every imported file must belong to exactly one skill folder.")
        root, name = owners[0]
        target = str(PurePosixPath("skills", str(name), PurePosixPath(path).relative_to(root)))
        if target in wrapped:
            raise ValueError("Imported skill names must be unique.")
        wrapped[target] = content
    manifest = {
        "id": plugin_id,
        "name": " / ".join(str(name) for _, name, _ in roots),
        "version": version,
        "type": "skill",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "skills": [
            {"name": name, "description": description, "path": f"skills/{name}/SKILL.md"}
            for _, name, description in roots
        ],
        "runtime_artifacts": sorted(wrapped),
    }
    validate_skill_artifacts(PluginManifest.from_mapping(manifest), wrapped)
    return manifest, wrapped


def new_skill_document(*, name: str, description: str, instructions: str) -> bytes:
    if not instructions.strip():
        raise ValueError("Skill instructions must not be empty.")
    # JSON strings are YAML scalars; this safely quotes all punctuation and newlines.
    return (
        f"---\nname: {json.dumps(name)}\ndescription: {json.dumps(description)}\n---\n\n"
        f"{instructions.rstrip()}\n"
    ).encode()


def validate_skill_artifacts(manifest, contents: Mapping[str, bytes]) -> None:
    total = 0
    file_count = 0
    for skill in manifest.skills:
        content = contents[skill.path]
        if skill_metadata(content) != (skill.name, skill.description):
            raise ValueError("SKILL.md frontmatter differs from the plugin skill declaration.")
        if len(content) > 65536:
            raise ValueError("SKILL.md exceeds 64 KiB; move detail into supporting resources.")
        root = PurePosixPath(skill.path).parent
        resources = [
            data for path, data in contents.items() if PurePosixPath(path).is_relative_to(root)
        ]
        total += sum(map(len, resources))
        file_count += len(resources)
        if len(resources) > MAX_SKILL_FILES or any(
            len(data) > MAX_SKILL_FILE_BYTES for data in resources
        ):
            raise ValueError("Skill resource count or file size exceeds the supported limits.")
    if total > MAX_SKILL_PACKAGE_BYTES:
        raise ValueError("Skill package exceeds 8 MiB.")
    if file_count > MAX_SKILL_FILES:
        raise ValueError("Skill package exceeds 256 files.")
