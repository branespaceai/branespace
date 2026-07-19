from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import branespace.app.services.memory_operations.plans as memory_operation_plans
from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.memory_operations.plans import (
    MemoryOperationPlanError,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadState,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.capability_contracts import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_memory_operation_plan_dependencies import (
    MODEL_PROVIDER_PLUGIN_ID,
    _build_dependency_fixture,
    _dependent_selections,
    _model_call_count,
    _write_model_provider,
)
from tests.test_memory_operation_plans import (
    CALLER_PLUGIN_ID,
    CORE_MEMORY_MANIFEST,
    PROVIDER_ONE_PLUGIN_ID,
    PROVIDER_TWO_PLUGIN_ID,
    _activation,
    _assert_unavailable,
    _base_manifest,
    _Fixture,
    _provider_id,
    _recall_selection,
    _total_calls,
    _write_json,
    _write_provider,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MODELS_MANIFEST = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"


class MemoryProfilePlanHelperTests(unittest.TestCase):
    def test_model_only_agent_composes_through_private_route_while_generic_prepare_rejects(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            selection = _recall_selection(
                fixture,
                provider_number=1,
                ordinal=0,
            )
            caller_activation = _activation(fixture, CALLER_PLUGIN_ID)
            source, provider_evidence = _profile_route_and_provider(
                fixture,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=_recall_contract_identity(),
                provider_id=selection.provider_id,
            )

            self.assertEqual(
                fixture.runtime.active_capabilities.required_by_plugin(CALLER_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )
            self.assertNotIn(
                CALLER_PLUGIN_ID,
                tuple(record.manifest.id for record in source.records),
            )
            _assert_unavailable(
                self,
                lambda: memory_operation_plans.prepare_memory_recall_participant(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    selection=selection,
                ),
            )

            composed = memory_operation_plans._compose_memory_runtime_evidence(
                caller_activation=caller_activation,
                provider_evidence=provider_evidence,
            )
            participant = (
                memory_operation_plans._prepare_memory_recall_participant_from_exact_evidence(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    source=source,
                    caller_activation=caller_activation,
                    provider_evidence=provider_evidence,
                    selection=selection,
                )
            )

            self.assertIs(composed.caller_activation, caller_activation)
            self.assertIs(participant.caller_activation, caller_activation)
            self.assertEqual(participant.provider, provider_evidence.provider)
            equal_but_unsealed = replace(caller_activation)
            self.assertEqual(equal_but_unsealed, caller_activation)
            self.assertIsNot(equal_but_unsealed, caller_activation)
            _assert_unavailable(
                self,
                lambda: (
                    memory_operation_plans._prepare_memory_recall_participant_from_exact_evidence(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        runtime_snapshot=fixture.runtime,
                        source=source,
                        caller_activation=equal_but_unsealed,
                        provider_evidence=provider_evidence,
                        selection=selection,
                    )
                ),
            )
            self.assertEqual(_total_calls(fixture), 0)
            self.assertFalse((Path(tmpdir) / "model-only-caller-provider-calls.log").exists())

    def test_profile_route_ignores_unrelated_structural_conflict_in_selected_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(
                Path(tmpdir),
                include_unrelated_contract_conflict=True,
            )
            selection = _recall_selection(
                fixture,
                provider_number=1,
                ordinal=0,
            )
            discovery = discover_source_plugins((fixture.source_root,))
            full_catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
            source, provider_evidence = _profile_route_and_provider(
                fixture,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=_recall_contract_identity(),
                provider_id=selection.provider_id,
            )

            self.assertEqual(discovery.errors, ())
            self.assertEqual(discovery.conflicts, ())
            self.assertFalse(full_catalog.structurally_valid())
            self.assertFalse(source.catalog.structurally_valid())
            self.assertEqual(
                tuple(record.manifest.id for record in source.records),
                (
                    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
                    PROVIDER_ONE_PLUGIN_ID,
                ),
            )
            self.assertIs(
                next(
                    result.state
                    for result in fixture.runtime.plugin_results
                    if result.plugin_id == PROVIDER_ONE_PLUGIN_ID
                ),
                PluginRuntimeLoadState.LOADED,
            )
            with self.assertRaises(MemoryOperationPlanError):
                memory_operation_plans._source_evidence(
                    home=fixture.app_home,
                    source_roots=(fixture.source_root,),
                )

            participant = (
                memory_operation_plans._prepare_memory_recall_participant_from_exact_evidence(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    source=source,
                    caller_activation=_activation(fixture, CALLER_PLUGIN_ID),
                    provider_evidence=provider_evidence,
                    selection=selection,
                )
            )

            self.assertEqual(participant.provider.provider_id, selection.provider_id)
            self.assertEqual(_total_calls(fixture), 0)
            self.assertFalse((Path(tmpdir) / "model-only-caller-provider-calls.log").exists())

    def test_provider_only_revalidation_rejects_handler_artifact_sidecar_and_load_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_model_only_caller_fixture(Path(tmpdir))
            source, evidence = _profile_route_and_provider(
                fixture,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                contract_identity=_observe_contract_identity(),
                provider_id=_provider_id(1, "observe"),
            )

            async def replacement_handler(_request, _context):
                raise AssertionError("provider must not be called during revalidation")

            handler_drift = replace(
                fixture.runtime,
                provider_handlers=tuple(
                    ProviderHandlerReference(
                        provider_id=item.provider_id,
                        provider_plugin_id=item.provider_plugin_id,
                        capability_name=item.capability_name,
                        handler=replacement_handler,
                    )
                    if (
                        item.provider_id,
                        item.provider_plugin_id,
                        item.capability_name,
                    )
                    == (
                        evidence.handler.provider_id,
                        evidence.handler.provider_plugin_id,
                        evidence.handler.capability_name,
                    )
                    else item
                    for item in fixture.runtime.provider_handlers
                ),
            )
            artifact_drift = replace(
                fixture.runtime,
                activated_manifest_digests=tuple(
                    replace(item, runtime_artifact_revision="sha256:" + "a" * 64)
                    if item.plugin_id == evidence.provider_activation.plugin_id
                    else item
                    for item in fixture.runtime.activated_manifest_digests
                ),
            )
            sidecar_drift = replace(
                fixture.runtime,
                provider_contract_sidecars=tuple(
                    replace(item, contract_digest="sha256:" + "b" * 64)
                    if item == evidence.provider_contract
                    else item
                    for item in fixture.runtime.provider_contract_sidecars
                ),
            )
            load_drift = replace(
                fixture.runtime,
                plugin_results=tuple(
                    replace(
                        item,
                        provider_contract_sidecars=tuple(
                            sidecar
                            for sidecar in item.provider_contract_sidecars
                            if sidecar != evidence.provider_contract
                        ),
                    )
                    if item == evidence.provider_load_result
                    else item
                    for item in fixture.runtime.plugin_results
                ),
            )

            current = (
                memory_operation_plans._revalidate_memory_provider_prebinding_runtime_evidence(
                    runtime_snapshot=fixture.runtime,
                    source=source,
                    evidence=evidence,
                )
            )
            self.assertIs(current.handler.handler, evidence.handler.handler)
            for label, runtime in (
                ("handler", handler_drift),
                ("artifact", artifact_drift),
                ("sidecar", sidecar_drift),
                ("load result", load_drift),
            ):
                with self.subTest(drift=label):
                    _assert_unavailable(
                        self,
                        lambda runtime=runtime: (
                            memory_operation_plans._revalidate_memory_provider_prebinding_runtime_evidence(
                                runtime_snapshot=runtime,
                                source=source,
                                evidence=evidence,
                            )
                        ),
                    )
            self.assertEqual(_total_calls(fixture), 0)
            self.assertFalse((Path(tmpdir) / "model-only-caller-provider-calls.log").exists())

    def test_exact_evidence_observe_helper_revalidates_nested_retention_and_embedding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _build_dependency_fixture(Path(tmpdir))
            observe_selection, _recall_selection_value = _dependent_selections(fixture)
            retention = observe_selection.dependency.retention_inference
            source, provider_evidence = _profile_route_and_provider(
                fixture,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                contract_identity=_observe_contract_identity(),
                provider_id=observe_selection.provider_id,
                retention_inference=retention,
            )

            with (
                mock.patch.object(
                    memory_operation_plans,
                    "_revalidate_retention_inference",
                    wraps=memory_operation_plans._revalidate_retention_inference,
                ) as revalidate_retention,
                mock.patch.object(
                    memory_operation_plans,
                    "_revalidate_embedding",
                    wraps=memory_operation_plans._revalidate_embedding,
                ) as revalidate_embedding,
            ):
                participant = (
                    memory_operation_plans._prepare_memory_observe_participant_from_exact_evidence(
                        home=fixture.app_home,
                        plugin_source_roots=(fixture.source_root,),
                        runtime_snapshot=fixture.runtime,
                        source=source,
                        caller_activation=_activation(fixture, CALLER_PLUGIN_ID),
                        provider_evidence=provider_evidence,
                        selection=observe_selection,
                    )
                )

            self.assertEqual(participant.selection, observe_selection)
            revalidate_retention.assert_called_once()
            revalidate_embedding.assert_called_once()
            self.assertEqual(
                tuple(record.manifest.id for record in source.records),
                (
                    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
                    PROVIDER_ONE_PLUGIN_ID,
                    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                    "ai.branespace.fixture.memory_dependency_models",
                ),
            )
            self.assertNotIn(
                CALLER_PLUGIN_ID,
                tuple(record.manifest.id for record in source.records),
            )
            self.assertEqual(_model_call_count(model_call_log), 0)
            self.assertEqual(_total_calls(fixture), 0)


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
    for plugin_id in (
        PROVIDER_ONE_PLUGIN_ID,
        PROVIDER_TWO_PLUGIN_ID,
        MODEL_PROVIDER_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)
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


def _observe_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_ID,
        MEMORY_OBSERVE_CONTRACT_DIGEST,
    )


def _recall_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_RECALL_CONTRACT_ID,
        MEMORY_RECALL_CONTRACT_DIGEST,
    )


if __name__ == "__main__":
    unittest.main()
