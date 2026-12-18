"""Compatibility-lock coordinates for disposable four-role release tests."""

from __future__ import annotations

from tests.support.release import compatibility_lock_fixtures as fixtures
from tools.four_role_acceptance_support.base import OLLAMA_INFERENCE_PROVIDER_ID

digest = fixtures._digest
commit = fixtures._commit


def lock_fixture() -> dict[str, object]:
    coordinates = fixtures._lock_coordinates()
    for role, directory in {
        "ollama_provider": "ollama-provider",
        "openai_provider": "openai-provider",
        "public_text_link_filter": "public-text-link-filter",
        "agentic_engine": "agentic-engine",
        "macos_computer_resource": "macos-computer",
        "spatial_local_lexical": "spatial-local-lexical",
    }.items():
        coordinates["catalogs"][role]["bundle_path"] = f"catalogs/{directory}"
    coordinates["plugins"]["context_compaction"] = {
        "plugin_id": "ai.branespace.context.compaction",
        "plugin_version": "1.0.0",
        "source_manifest_sha256": digest(b"context_compaction-manifest"),
        "activated_manifest_digest": digest(b"context_compaction-activated"),
        "runtime_artifact_revision": digest(b"context_compaction-runtime"),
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
        **coordinates,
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
