"""Compatibility-lock coordinates for disposable four-role release tests."""

from __future__ import annotations

import hashlib

from tools.compatibility import compatibility_lock
from tools.four_role_acceptance_support.base import (
    COMPUTER_PROVIDER_ID,
    MEMORY_OBSERVE_PROVIDER_ID,
    MEMORY_RECALL_PROVIDER_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
    PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
)


def lock_fixture() -> dict[str, object]:
    plugin_ids = {
        "ollama": "ai.branespace.provider.ollama",
        "openai": "ai.branespace.provider.openai",
        "public_text_link_filter": PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
        "agentic_engine": "ai.branespace.core.agentic_engine",
        "context_compaction": "ai.branespace.context.compaction",
        "memory": "ai.branespace.memory.local_vector",
        "macos_computer_resource": "ai.branespace.provider.computer.local_macos",
        "spatial_local_lexical": "ai.branespace.spatial.local_lexical",
    }
    plugins = {
        role: {
            "plugin_id": plugin_id,
            "plugin_version": "1.0.0",
            "source_manifest_sha256": digest(f"{role}-manifest".encode()),
            "activated_manifest_digest": digest(f"{role}-activated".encode()),
            "runtime_artifact_revision": digest(f"{role}-runtime".encode()),
        }
        for role, plugin_id in plugin_ids.items()
    }
    sidecar_specs = {
        "agent_run": (
            "agentic_engine",
            "agent.run",
            "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
        ),
        "leaf_model_infer": ("ollama", "model.infer", OLLAMA_INFERENCE_PROVIDER_ID),
        "model_embed": (
            "ollama",
            "model.embed",
            "ai.branespace.provider.ollama.embedding",
        ),
        "sequential_response_transform": (
            "public_text_link_filter",
            "agent.run.sequential.response.transform",
            PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
        ),
        "memory_recall": ("memory", "memory.recall", MEMORY_RECALL_PROVIDER_ID),
        "memory_observe": ("memory", "memory.observe", MEMORY_OBSERVE_PROVIDER_ID),
        "memory_revectorize": (
            "memory",
            "memory.revectorize",
            "ai.branespace.memory.local_vector.revectorize",
        ),
        "computer_execute": (
            "macos_computer_resource",
            "computer.execute",
            COMPUTER_PROVIDER_ID,
        ),
        "spatial_semantic_neighborhood_rank": (
            "spatial_local_lexical",
            "spatial.semantic_neighborhood.rank",
            "ai.branespace.spatial.local_lexical.default",
        ),
    }
    sidecars: dict[str, object] = {}
    for role, (plugin_role, capability, provider_id) in sidecar_specs.items():
        plugin = plugins[plugin_role]
        contract_digest = digest(f"{capability}-contract".encode())
        fallback = f"steward.{capability}", f"{capability}.v1", contract_digest
        contract = compatibility_lock.EXPECTED_FIXED_SIDECAR_CONTRACTS.get(role, fallback)
        sidecars[role] = {
            "provider_id": provider_id,
            "provider_plugin_id": plugin["plugin_id"],
            "capability_name": capability,
            "activated_manifest_digest": plugin["activated_manifest_digest"],
            "runtime_artifact_revision": plugin["runtime_artifact_revision"],
            "steward_plugin_id": contract[0],
            "contract_id": contract[1],
            "contract_digest": contract[2],
        }
    return {
        "schema_id": "branespace.release_compatibility_lock.v1",
        "schema_version": 1,
        "release": {
            "product": "branespace",
            "version": "0.1.0",
            "channel": "stable",
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "support_envelope": "macos_arm64_single_node_loopback.v1",
        },
        "source_pins": {
            "core": {"repository_id": "branespace", "commit": commit("core")},
            "ollama_provider": {
                "repository_id": "provider.ollama",
                "commit": commit("ollama-provider"),
            },
            "openai_provider": {
                "repository_id": "provider.openai",
                "commit": commit("openai-provider"),
            },
            "public_text_link_filter": {
                "repository_id": "provider.public_text_link_filter",
                "commit": commit("public-text-link-filter"),
            },
            "agentic_engine": {
                "repository_id": "agentic_engine",
                "commit": commit("agentic-engine"),
            },
            "memory": {"repository_id": "memory", "commit": commit("memory")},
            "macos_computer_resource": {
                "repository_id": "agentic_computer_resource_local",
                "commit": commit("computer"),
            },
            "spatial_local_lexical": {
                "repository_id": "spatial.local_lexical",
                "commit": commit("spatial-local-lexical"),
            },
        },
        "catalogs": {
            "digest_protocol": "branespace.release_catalog_tree.v1",
            "core": {"bundle_path": "catalogs/core", "tree_sha256": digest(b"core")},
            "ollama_provider": {
                "bundle_path": "catalogs/ollama-provider",
                "tree_sha256": digest(b"ollama-provider"),
            },
            "openai_provider": {
                "bundle_path": "catalogs/openai-provider",
                "tree_sha256": digest(b"openai-provider"),
            },
            "public_text_link_filter": {
                "bundle_path": "catalogs/public-text-link-filter",
                "tree_sha256": digest(b"public-text-link-filter"),
            },
            "agentic_engine": {
                "bundle_path": "catalogs/agentic-engine",
                "tree_sha256": digest(b"agentic-engine"),
            },
            "memory": {"bundle_path": "catalogs/memory", "tree_sha256": digest(b"memory")},
            "macos_computer_resource": {
                "bundle_path": "catalogs/macos-computer",
                "tree_sha256": digest(b"computer"),
            },
            "spatial_local_lexical": {
                "bundle_path": "catalogs/spatial-local-lexical",
                "tree_sha256": digest(b"spatial-local-lexical"),
            },
        },
        "plugins": plugins,
        "provider_sidecars": sidecars,
        "memory_candidate_probe": {
            "memory_plugin_id": plugin_ids["memory"],
            "memory_recall_provider_id": MEMORY_RECALL_PROVIDER_ID,
            "memory_observe_provider_id": MEMORY_OBSERVE_PROVIDER_ID,
            "memory_scope_id": "memory.scope.default",
        },
        "dependency_locks": {
            "server_macos_arm64_py314": {
                "bundle_path": "locks/pylock.server-macos-arm64-py314.toml",
                "sha256": digest(b"server"),
            },
            "dev_macos_arm64_py314": {
                "bundle_path": "locks/pylock.dev-macos-arm64-py314.toml",
                "sha256": digest(b"dev"),
            },
        },
        "operator_documents": {
            name: {
                "bundle_path": f"docs/{name}.md",
                "sha256": digest(name.encode()),
            }
            for name in (
                "changelog",
                "security_policy",
                "support_policy",
                "release_readme",
                "backup_restore_rollback",
                "compatibility_lock_and_bundle",
                "installation_and_verification",
                "operator_recovery",
                "web_shell_integration",
                "compatibility_lock_schema",
                "source_pins_schema",
                "four_role_evidence_schema",
                "official_plugin_inventory",
                "official_registry_root",
                "subgoal4_release_plan",
                "web_shell_presenter_proof_vector",
                "acceptance_audit_schema",
                "release_tag_receipt_schema",
                "acceptance_procedure_registry",
            )
        },
        "qualified_host": {
            "operating_system": "macos",
            "operating_system_version": "27.0.1",
            "operating_system_build": "26A434",
            "architecture": "arm64",
            "python_implementation": "CPython",
            "python_version": "3.14.5",
            "pip_version": "26.1.1",
        },
        "ollama": {
            "base_url": "http://127.0.0.1:11434",
            "client_executable_path": "/Applications/Ollama.app/Contents/Resources/ollama",
            "client_executable_sha256": digest(b"ollama-client"),
            "client_version": "0.40.16",
            "server_version": "0.40.16",
        },
        "models": {
            "inference": {
                "provider_id": OLLAMA_INFERENCE_PROVIDER_ID,
                "capability_name": "model.infer",
                "model_id": "qwen3.8:27b-mlx",
                "manifest_sha256": (
                    "sha256:5642e97495e1a088883805981563dcdc4a040c2f53388b7a41d1f24d3622cf7e"
                ),
            },
            "embedding_source": {
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "capability_name": "model.embed",
                "model_id": "qwen3-embedding:4b",
                "manifest_sha256": (
                    "sha256:df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907"
                ),
                "dimensions": 2560,
            },
            "embedding_target": {
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "capability_name": "model.embed",
                "model_id": "qwen3-embedding:0.6b",
                "manifest_sha256": (
                    "sha256:ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d"
                ),
                "dimensions": 1024,
            },
        },
        "artifacts": {
            "core_wheel": {
                "bundle_path": "artifacts/branespace-0.1.0-py3-none-any.whl",
                "sha256": digest(b"wheel"),
            },
            "core_sdist": {
                "bundle_path": "artifacts/branespace-0.1.0.tar.gz",
                "sha256": digest(b"sdist"),
            },
        },
    }


def digest(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def commit(label: str) -> str:
    return hashlib.sha1(label.encode(), usedforsecurity=False).hexdigest()
