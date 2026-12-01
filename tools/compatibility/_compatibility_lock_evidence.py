"""Private coordinate correlation for compatibility-lock acceptance evidence."""

from __future__ import annotations

from collections.abc import Mapping

from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    mapping,
    sha256_bytes,
)


def validate_evidence_details(
    evidence: Mapping[str, object],
    *,
    lock: Mapping[str, object],
    gate_id: str,
    procedure_id: str,
    details_kind: str,
    evidence_source: str,
    source_evidence_sha256: Mapping[str, object],
) -> None:
    """Correlate one schema-valid evidence payload with its procedure and lock."""

    generic = evidence.get("generic_details")
    four_role = evidence.get("four_role_details")
    web_shell = evidence.get("web_shell_details")
    if details_kind == "generic":
        details = mapping(generic, path="acceptance evidence generic_details")
        if (
            four_role is not None
            or web_shell is not None
            or details["procedure_id"] != procedure_id
            or details["derivation"] != evidence_source
        ):
            raise CompatibilityLockError("acceptance evidence details do not match the procedure")
        source_fields = {
            "cli": details.get("source_cli_evidence_sha256"),
            "http": details.get("source_http_evidence_sha256"),
        }
        if evidence_source == "direct" and any(
            value is not None for value in source_fields.values()
        ):
            raise CompatibilityLockError("direct acceptance evidence claims derived sources")
        if evidence_source == "four_role_derived" and source_fields != source_evidence_sha256:
            raise CompatibilityLockError("derived acceptance evidence has the wrong sources")
        return
    if details_kind == "web_shell":
        details = mapping(web_shell, path="acceptance evidence web_shell_details")
        if generic is not None or four_role is not None or evidence_source != "direct":
            raise CompatibilityLockError("acceptance evidence details do not match the procedure")
        if "independent_accessibility_review_scope_sha256" in details:
            from tools.web_shell.acceptance.web_shell_acceptance_contract import (
                chrome_matches_release,
            )
            from tools.web_shell.accessibility.first_stable_review import (
                SCOPE_DIGEST,
                matches_release_contract,
            )

            if details[
                "independent_accessibility_review_scope_sha256"
            ] != SCOPE_DIGEST or not matches_release_contract(
                lock, details["integration_contract_sha256"]
            ):
                raise CompatibilityLockError(
                    "independent accessibility deferral belongs only to first stable"
                )
            if not chrome_matches_release(details["host"]["chrome"], details, lock["source_pins"]):
                raise CompatibilityLockError(
                    "Google Chrome history differs from the frozen artifacts"
                )
        pins = mapping(lock["source_pins"], path="source_pins")
        host = mapping(lock["qualified_host"], path="qualified_host")
        details_host = mapping(details["host"], path="web_shell_details.host")
        expected_host = {
            name: host[name]
            for name in (
                "operating_system",
                "operating_system_version",
                "operating_system_build",
                "architecture",
            )
        }
        if (
            gate_id != "web_shell_presenter_contract"
            or details["core_compatibility_lock_sha256"]
            != f"sha256:{sha256_bytes(canonical_json_bytes(lock))}"
            or details["source_pins"] != pins
            or any(details_host.get(name) != value for name, value in expected_host.items())
        ):
            raise CompatibilityLockError("Web Shell evidence differs from release coordinates")
        return
    details = mapping(four_role, path="acceptance evidence four_role_details")
    if generic is not None or web_shell is not None or evidence_source != "direct":
        raise CompatibilityLockError("acceptance evidence details do not match the procedure")
    pins = mapping(lock["source_pins"], path="source_pins")
    host = mapping(lock["qualified_host"], path="qualified_host")
    ollama = mapping(lock["ollama"], path="ollama")
    models = mapping(lock["models"], path="models")
    inference = mapping(models["inference"], path="models.inference")
    source = mapping(models["embedding_source"], path="models.embedding_source")
    target = mapping(models["embedding_target"], path="models.embedding_target")
    catalogs = mapping(lock["catalogs"], path="catalogs")
    plugins = mapping(lock["plugins"], path="plugins")
    sidecars = mapping(lock["provider_sidecars"], path="provider_sidecars")
    memory = mapping(lock["memory_candidate_probe"], path="memory_candidate_probe")
    expected = {
        "surface": "cli" if gate_id == "four_role_cli_live" else "http",
        "compatibility_lock_sha256": f"sha256:{sha256_bytes(canonical_json_bytes(lock))}",
        "core_commit": mapping(pins["core"], path="source_pins.core")["commit"],
        "ollama_provider_commit": mapping(
            pins["ollama_provider"],
            path="source_pins.ollama_provider",
        )["commit"],
        "public_text_link_filter_commit": mapping(
            pins["public_text_link_filter"],
            path="source_pins.public_text_link_filter",
        )["commit"],
        "agentic_engine_commit": mapping(pins["agentic_engine"], path="source_pins.agentic_engine")[
            "commit"
        ],
        "memory_commit": mapping(pins["memory"], path="source_pins.memory")["commit"],
        "macos_computer_commit": mapping(
            pins["macos_computer_resource"], path="source_pins.macos_computer_resource"
        )["commit"],
        "operating_system": host["operating_system"],
        "operating_system_version": host["operating_system_version"],
        "operating_system_build": host["operating_system_build"],
        "architecture": host["architecture"],
        "python_implementation": host["python_implementation"],
        "python_version": host["python_version"],
        "pip_version": host["pip_version"],
        "ollama_base_url": ollama["base_url"],
        "ollama_client_executable_path": ollama["client_executable_path"],
        "ollama_client_executable_sha256": ollama["client_executable_sha256"],
        "ollama_client_version": ollama["client_version"],
        "ollama_server_version": ollama["server_version"],
        "inference_model_id": inference["model_id"],
        "inference_model_sha256": inference["manifest_sha256"],
        "source_embedding_model_id": source["model_id"],
        "source_embedding_model_sha256": source["manifest_sha256"],
        "source_embedding_dimensions": source["dimensions"],
        "target_embedding_model_id": target["model_id"],
        "target_embedding_model_sha256": target["manifest_sha256"],
        "target_embedding_dimensions": target["dimensions"],
        "core_catalog_sha256": mapping(catalogs["core"], path="catalogs.core")["tree_sha256"],
        "ollama_provider_catalog_sha256": mapping(
            catalogs["ollama_provider"],
            path="catalogs.ollama_provider",
        )["tree_sha256"],
        "public_text_link_filter_catalog_sha256": mapping(
            catalogs["public_text_link_filter"],
            path="catalogs.public_text_link_filter",
        )["tree_sha256"],
        "agentic_engine_catalog_sha256": mapping(
            catalogs["agentic_engine"], path="catalogs.agentic_engine"
        )["tree_sha256"],
        "memory_catalog_sha256": mapping(catalogs["memory"], path="catalogs.memory")["tree_sha256"],
        "macos_computer_catalog_sha256": mapping(
            catalogs["macos_computer_resource"], path="catalogs.macos_computer_resource"
        )["tree_sha256"],
        "plugins_sha256": f"sha256:{sha256_bytes(canonical_json_bytes(plugins))}",
        "provider_sidecars_sha256": (f"sha256:{sha256_bytes(canonical_json_bytes(sidecars))}"),
        "agent_provider_id": mapping(sidecars["agent_run"], path="sidecars.agent_run")[
            "provider_id"
        ],
        "model_infer_provider_id": mapping(
            sidecars["leaf_model_infer"], path="sidecars.leaf_model_infer"
        )["provider_id"],
        "model_embed_provider_id": mapping(sidecars["model_embed"], path="sidecars.model_embed")[
            "provider_id"
        ],
        "memory_plugin_id": memory["memory_plugin_id"],
        "memory_recall_provider_id": memory["memory_recall_provider_id"],
        "memory_observe_provider_id": memory["memory_observe_provider_id"],
        "memory_scope_id": memory["memory_scope_id"],
        "computer_provider_id": mapping(
            sidecars["computer_execute"], path="sidecars.computer_execute"
        )["provider_id"],
    }
    if any(details.get(name) != value for name, value in expected.items()):
        raise CompatibilityLockError("four-role evidence details differ from the release lock")
