"""Closed optional instruction-resource messages for current conversation workers."""

from __future__ import annotations

import re
from collections.abc import Mapping

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_path

SKILL_EXECUTION_PROFILES = frozenset(
    (
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        FUNCTION_TOOLS_PROFILE,
    )
)
_IDENTITY = re.compile(r"[a-z][a-z0-9_.]*:[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def validate_skill_request(operation: str, payload: Mapping) -> None:
    if operation not in ("skill_catalog", "skill_read"):
        raise ValueError("Unknown skill operation.")
    if operation == "skill_catalog":
        if payload:
            raise ValueError("Skill catalog request must be empty.")
    elif (
        set(payload) != {"skill_id", "path"}
        or not isinstance(payload["skill_id"], str)
        or len(payload["skill_id"]) > 256
        or not _IDENTITY.fullmatch(payload["skill_id"])
    ):
        raise ValueError("Skill read requires one exact skill identity and relative resource path.")
    else:
        validate_runtime_artifact_path(payload["path"])


def validate_skill_result(operation: str, value: Mapping) -> None:
    if (
        operation not in ("skill_catalog", "skill_read")
        or type(value.get("schema_version")) is not int
    ):
        raise ValueError("Invalid skill response version or operation.")
    if operation == "skill_catalog":
        if set(value) != {"schema_version", "skills", "explicit"} or value["schema_version"] != 1:
            raise ValueError("Invalid skill catalog response.")
        skills, explicit = value["skills"], value["explicit"]
        if not isinstance(skills, list | tuple) or len(skills) > 128:
            raise ValueError("Invalid skill catalog size.")
        identities = set()
        fields = {
            "id",
            "plugin_id",
            "plugin_version",
            "name",
            "description",
            "manifest_digest",
            "runtime_artifact_revision",
        }
        for item in skills:
            if not isinstance(item, Mapping) or set(item) != fields:
                raise ValueError("Invalid skill descriptor.")
            if any(not isinstance(v, str) or not v or len(v) > 1024 for v in item.values()):
                raise ValueError("Invalid skill descriptor value.")
            if item["id"] in identities or item["id"] != f"{item['plugin_id']}:{item['name']}":
                raise ValueError("Duplicate or inconsistent skill identity.")
            validate_skill_request("skill_read", {"skill_id": item["id"], "path": "SKILL.md"})
            if any(
                not re.fullmatch(r"sha256:[0-9a-f]{64}", item[key])
                for key in (
                    "manifest_digest",
                    "runtime_artifact_revision",
                )
            ):
                raise ValueError("Invalid skill descriptor revision.")
            identities.add(item["id"])
        if (
            not isinstance(explicit, list | tuple)
            or len(explicit) > 16
            or any(not isinstance(item, str) or item not in identities for item in explicit)
            or len(set(explicit)) != len(explicit)
        ):
            raise ValueError("Invalid explicit skill selection.")
    else:
        if (
            set(value)
            != {
                "schema_version",
                "skill_id",
                "path",
                "revision",
                "text",
                "resource_paths",
                "workspace_path",
            }
            or value["schema_version"] != 1
        ):
            raise ValueError("Invalid skill read response.")
        validate_skill_request(operation, {"skill_id": value["skill_id"], "path": value["path"]})
        if not isinstance(value["text"], str) or len(value["text"].encode("utf-8")) > 65536:
            raise ValueError("Skill text read exceeds 64 KiB.")
        if not isinstance(value["revision"], str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", value["revision"]
        ):
            raise ValueError("Invalid skill revision.")
        if not isinstance(value["workspace_path"], str) or len(value["workspace_path"]) > 4096:
            raise ValueError("Invalid skill workspace path.")
        paths = value["resource_paths"]
        if not isinstance(paths, list | tuple) or len(paths) > 256:
            raise ValueError("Invalid skill resource list.")
        for path in paths:
            validate_runtime_artifact_path(path)
