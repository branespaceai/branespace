"""Inert compatibility-lock fixtures for disposable offline snapshot tests."""

from __future__ import annotations

import hashlib
import json

from branespace import __version__


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def minimal_compatibility_lock_bytes() -> bytes:
    repositories = {
        "agentic_engine": "agentic_engine",
        "core": "branespace",
        "macos_computer_resource": "agentic_computer_resource_local",
        "memory": "memory",
        "ollama_provider": "provider.ollama",
        "openai_provider": "provider.openai",
        "public_text_link_filter": "provider.public_text_link_filter",
        "spatial_local_lexical": "spatial.local_lexical",
    }
    value = {
        "artifacts": {},
        "catalogs": {},
        "dependency_locks": {},
        "memory_candidate_probe": {},
        "models": {},
        "ollama": {},
        "operator_documents": {},
        "plugins": {},
        "provider_sidecars": {},
        "qualified_host": {},
        "release": {
            "channel": "internal_private_engineering_rc",
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "product": "branespace",
            "support_envelope": "macos_arm64_single_node_loopback.v1",
            "version": __version__,
        },
        "schema_id": "branespace.release_compatibility_lock.v1",
        "schema_version": 1,
        "source_pins": {
            role: {
                "commit": hashlib.sha1(role.encode(), usedforsecurity=False).hexdigest(),
                "repository_id": repository_id,
            }
            for role, repository_id in repositories.items()
        },
    }
    return canonical_json_bytes(value)
