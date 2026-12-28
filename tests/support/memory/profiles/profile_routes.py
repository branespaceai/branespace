from __future__ import annotations

import json
import shutil
from pathlib import Path

import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as memory_operation_plans
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.capabilities.admission import activate_capability_fixtures
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_PROVIDER_PLUGIN_ID,
    _write_model_provider,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    CORE_MEMORY_MANIFEST,
    PROVIDER_ONE_PLUGIN_ID,
    PROVIDER_TWO_PLUGIN_ID,
    _Fixture,
    _write_provider,
)
from tests.support.plugins.lifecycle import runtime_manifest_data as _base_manifest
from tests.support.plugins.lifecycle import write_fixture_json as _write_json
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MODELS_MANIFEST = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"


def _profile_route_and_provider(
    fixture: _Fixture,
    *,
    capability_name: str,
    contract_identity: tuple[str, str, str],
    provider_id: str,
    retention_inference=None,
):
    source = memory_operation_plans._profile_memory_route_source_evidence(
        home=fixture.app_home,
        source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=provider_id,
        retention_inference=retention_inference,
    )
    evidence = memory_operation_plans._resolve_memory_provider_prebinding_runtime_evidence(
        runtime_snapshot=fixture.runtime,
        capability_name=capability_name,
        contract_identity=contract_identity,
        provider_id=provider_id,
        source=source,
    )
    return source, evidence


def _build_model_only_caller_fixture(
    root: Path,
    *,
    include_unrelated_contract_conflict: bool = False,
) -> _Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    for directory_name, source_manifest in (
        ("core.memory", CORE_MEMORY_MANIFEST),
        ("core.models", CORE_MODELS_MANIFEST),
    ):
        steward_dir = source_root / directory_name
        steward_dir.mkdir(parents=True)
        shutil.copy2(source_manifest, steward_dir / "plugin.json")
    call_logs = (
        _write_provider(source_root, provider_number=1),
        _write_provider(source_root, provider_number=2),
    )
    _write_model_provider(
        source_root,
        model_call_log=root / "model-only-caller-provider-calls.log",
    )
    if include_unrelated_contract_conflict:
        _add_unrelated_contract_conflict_to_first_provider(source_root)
    _write_model_only_caller(source_root)
    activate_capability_fixtures(
        app_home,
        source_root,
        (
            PROVIDER_ONE_PLUGIN_ID,
            PROVIDER_TWO_PLUGIN_ID,
            MODEL_PROVIDER_PLUGIN_ID,
            CALLER_PLUGIN_ID,
        ),
    )
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    return _Fixture(
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        call_logs=call_logs,
    )


def _write_model_only_caller(source_root: Path) -> None:
    plugin_dir = source_root / "memory_plan_caller"
    plugin_dir.mkdir(parents=True)
    _write_json(
        plugin_dir / "plugin.json",
        _base_manifest(
            plugin_id=CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": [MODEL_INFER_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_INFER_CAPABILITY_NAME,
                        "accepts": [
                            {
                                "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                                "contract_id": MODEL_INFER_CONTRACT_ID,
                                "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
                            }
                        ],
                    }
                ],
            },
        ),
    )


def _add_unrelated_contract_conflict_to_first_provider(source_root: Path) -> None:
    manifest_path = source_root / "memory_plan_provider_1" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["capabilities"]["contracts"] = [
        _unrelated_contract_package(contract_id="fixture.unrelated.memory.v1"),
        _unrelated_contract_package(
            contract_id="fixture.unrelated.memory.variant.v1",
            request_schema={
                "type": "object",
                "properties": {"changed": {"type": "boolean"}},
                "required": ["changed"],
                "additionalProperties": False,
            },
        ),
    ]
    _write_json(manifest_path, manifest)


def _unrelated_contract_package(
    *,
    contract_id: str,
    request_schema: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "contract_id": contract_id,
        "capability_name": "fixture.unrelated.memory",
        "semantic_profile": {
            "profile_id": "fixture.unrelated.memory.semantics.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "Perform one unrelated fixture operation.",
        },
        "request_schema": {
            "schema_id": "fixture.unrelated.memory.request.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": request_schema
            or {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
        "response_schema": {
            "schema_id": "fixture.unrelated.memory.response.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }


def _recall_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_RECALL_CONTRACT_ID,
        MEMORY_RECALL_CONTRACT_DIGEST,
    )
