from __future__ import annotations

import json
from collections.abc import Callable
from collections.abc import Mapping as MappingABC
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    MODEL_CONTRACT_ID,
    MODEL_CONTRACT_STEWARD_PLUGIN_ID,
    TEST_DYNAMIC_AGENT_CALLER_PLUGIN_ID,
    TEST_DYNAMIC_AGENT_PLUGIN_ID,
    TEST_MODEL_ID,
    TEST_MODEL_PROVIDER_ID,
    TEST_MODEL_PROVIDER_PLUGIN_ID,
    TEST_MODEL_RUNTIME_REVISION,
    TEST_SECOND_MODEL_PROVIDER_ID,
    TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
    TEST_SECOND_MODEL_RUNTIME_REVISION,
    DynamicAgentPreparationFixture,
    _exact_one,
    grant_dynamic_agent_operation_authorities,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


def build_dynamic_agent_preparation_fixture(
    root: Path,
    *,
    model_handler: Callable[[Any], Any] | None = None,
) -> DynamicAgentPreparationFixture:
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    source_root = root / "plugins"
    source_root.mkdir(parents=True)
    steward_payload = json.loads(
        (REPOSITORY_ROOT / "plugins/core.models/plugin.json").read_text(encoding="utf-8")
    )
    _write_manifest(source_root / "steward", steward_payload)
    steward_discovery = discover_source_plugins((source_root,))
    steward_catalog = DeclaredCapabilityContractCatalog.from_source_records(
        steward_discovery.records
    )
    contract_package = _exact_one(
        package
        for package in steward_catalog.packages()
        if package.contract_id == MODEL_CONTRACT_ID
    )
    contract_reference = {
        "steward_plugin_id": MODEL_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_CONTRACT_ID,
        "contract_digest": contract_package.contract_digest,
    }
    agent_payload = _base_manifest(
        plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
        plugin_type="feature",
        capabilities={
            "provides": [],
            "requires": [MODEL_INFER_CAPABILITY_NAME],
            "contract_requirements": [
                {"name": MODEL_INFER_CAPABILITY_NAME, "accepts": [contract_reference]}
            ],
        },
    )
    _write_manifest(source_root / "agent", agent_payload)
    selected_provider_path = _write_manifest(
        source_root / "provider_a",
        _provider_manifest(TEST_MODEL_PROVIDER_PLUGIN_ID, contract_reference),
    )
    _write_manifest(
        source_root / "provider_b",
        _provider_manifest(TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID, contract_reference),
    )
    _write_manifest(
        source_root / "unrelated_stale",
        _provider_manifest(
            "tests.dynamic_agent_callback.unrelated_stale",
            contract_reference | {"contract_digest": "sha256:" + ("f" * 64)},
        ),
    )
    malformed = source_root / "unrelated_malformed"
    malformed.mkdir()
    (malformed / "plugin.json").write_text("{", encoding="utf-8")
    discovery = discover_source_plugins((source_root,))
    record_by_id = {record.manifest.id: record for record in discovery.records}
    agent_manifest_digest = manifest_contract_digest(
        record_by_id[TEST_DYNAMIC_AGENT_PLUGIN_ID].manifest
    )
    selected_manifest_digest = manifest_contract_digest(
        record_by_id[TEST_MODEL_PROVIDER_PLUGIN_ID].manifest
    )
    second_manifest_digest = manifest_contract_digest(
        record_by_id[TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID].manifest
    )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(
                plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
                required_capabilities=(MODEL_INFER_CAPABILITY_NAME,),
            ),
            ActivePluginDescriptor(plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID),
            ActivePluginDescriptor(plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID),
        ),
        providers=(
            ActiveCapabilityProviderDescriptor(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            ),
            ActiveCapabilityProviderDescriptor(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            ),
        ),
    )
    registry.seal()
    selected_handler = model_handler or _default_model_handler
    runtime = PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        activated_manifest_digests=(
            ActivatedPluginManifestDigest(
                plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
                manifest_digest=agent_manifest_digest,
            ),
            ActivatedPluginManifestDigest(
                plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                manifest_digest=selected_manifest_digest,
                runtime_artifact_revision=TEST_MODEL_RUNTIME_REVISION,
            ),
            ActivatedPluginManifestDigest(
                plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                manifest_digest=second_manifest_digest,
                runtime_artifact_revision=TEST_SECOND_MODEL_RUNTIME_REVISION,
            ),
        ),
        provider_handlers=(
            ProviderHandlerReference(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                handler=selected_handler,
            ),
            ProviderHandlerReference(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                handler=_default_model_handler,
            ),
        ),
        provider_contract_sidecars=(
            ProviderContractSidecarResult(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                activated_manifest_digest=selected_manifest_digest,
                runtime_artifact_revision=TEST_MODEL_RUNTIME_REVISION,
                steward_plugin_id=MODEL_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MODEL_CONTRACT_ID,
                contract_digest=contract_package.contract_digest,
            ),
            ProviderContractSidecarResult(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                activated_manifest_digest=second_manifest_digest,
                runtime_artifact_revision=TEST_SECOND_MODEL_RUNTIME_REVISION,
                steward_plugin_id=MODEL_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MODEL_CONTRACT_ID,
                contract_digest=contract_package.contract_digest,
            ),
        ),
        model_inference_authorities=(
            ModelInferenceProviderAuthorityDescriptor(
                provider_id=TEST_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
                provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
                data_egress_class=DATA_EGRESS_CLASS_NONE,
            ),
            ModelInferenceProviderAuthorityDescriptor(
                provider_id=TEST_SECOND_MODEL_PROVIDER_ID,
                provider_plugin_id=TEST_SECOND_MODEL_PROVIDER_PLUGIN_ID,
                provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
                data_egress_class=DATA_EGRESS_CLASS_NONE,
            ),
        ),
        source_error_count=len(discovery.errors),
    )
    return DynamicAgentPreparationFixture(
        app_home=app_home,
        source_root=source_root,
        runtime_snapshot=runtime,
        caller_plugin_id=TEST_DYNAMIC_AGENT_CALLER_PLUGIN_ID,
        agent_plugin_id=TEST_DYNAMIC_AGENT_PLUGIN_ID,
        model_provider_id=TEST_MODEL_PROVIDER_ID,
        model_provider_plugin_id=TEST_MODEL_PROVIDER_PLUGIN_ID,
        model_id=TEST_MODEL_ID,
        model_provider_manifest_path=selected_provider_path,
    )


def build_granted_dynamic_agent_fixture(
    root: Path,
    *,
    model_handler: Callable[[Any], Any] | None = None,
) -> DynamicAgentPreparationFixture:
    fixture = build_dynamic_agent_preparation_fixture(root, model_handler=model_handler)
    grant_dynamic_agent_operation_authorities(fixture)
    return fixture


class CountingModelHandler:
    def __init__(self) -> None:
        self.call_count = 0

    def __call__(self, _payload: object) -> object:
        self.call_count += 1
        return {
            "schema_version": 1,
            "output": [{"type": "text", "text": "transient"}],
            "stop_reason": "complete",
            "usage": {},
        }


def _base_manifest(
    *,
    plugin_id: str,
    plugin_type: str,
    capabilities: MappingABC[str, Any],
) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": {},
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


def _provider_manifest(
    plugin_id: str,
    contract_reference: MappingABC[str, Any],
) -> dict[str, Any]:
    payload = _base_manifest(
        plugin_id=plugin_id,
        plugin_type="provider",
        capabilities={
            "provides": [
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [dict(contract_reference)],
                }
            ],
            "requires": [],
        },
    )
    payload["entrypoints"] = {"python": "runtime:register"}
    payload["runtime_artifacts"] = ["runtime.py"]
    return payload


def _write_manifest(directory: Path, payload: MappingABC[str, Any]) -> Path:
    directory.mkdir(parents=True)
    path = directory / "plugin.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _default_model_handler(payload: Any) -> Any:
    del payload
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": ""}],
        "stop_reason": "complete",
        "usage": {},
    }
