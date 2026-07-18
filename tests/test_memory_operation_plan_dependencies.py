from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.services.memory_operations.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
    MemoryQueryEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory_operations.plans import (
    MemoryObserveParticipantSelection,
    MemoryRecallParticipantSelection,
)
from branespace.app.services.model_embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.model_inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.plugin_runtime import (
    ModelProviderOptionsResolverReference,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
    ModelInferenceAuthorityScope,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_MODEL_ID as MODEL_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_ID as MODEL_EMBED_PROVIDER_ID,
)
from tests.model_embedding_provider_fixture import (
    FIXTURE_PROVIDER_PLUGIN_ID as MODEL_EMBED_PROVIDER_PLUGIN_ID,
)
from tests.model_embedding_provider_fixture import (
    _copy_contract_steward,
    _write_provider_plugin,
)
from tests.test_capability_admission_inspection import install_enable_activate_plugin
from tests.test_memory_operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    _activation,
    _assert_unavailable,
    _build_fixture,
    _Fixture,
    _prepare_observe_participant,
    _prepare_recall_participant,
    _profiles,
    _provider_id,
    _revalidate_observe,
    _revalidate_recall,
    _total_calls,
)

MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.memory_dependency_models"
MODEL_INFER_PROVIDER_ID = f"{MODEL_PROVIDER_PLUGIN_ID}.infer"
RETENTION_MODEL_ID = "fixture.memory.retention.v1"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)


class MemoryOperationPlanDependencyTests(unittest.TestCase):
    def test_current_embedding_and_retention_children_prepare_and_revalidate_without_handlers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _build_dependency_fixture(Path(tmpdir))
            observe_selection, recall_selection = _dependent_selections(fixture)

            observe = _prepare_observe_participant(fixture, observe_selection)
            recall = _prepare_recall_participant(fixture, recall_selection)

            self.assertEqual(_revalidate_observe(fixture, observe), observe)
            self.assertEqual(_revalidate_recall(fixture, recall), recall)
            self.assertIsNotNone(observe.selection.dependency.retention_inference)
            self.assertIsNotNone(observe.selection.dependency.document_embedding)
            self.assertIsNotNone(recall.selection.dependency.query_embedding)
            self.assertEqual(_model_call_count(model_call_log), 0)
            self.assertEqual(_total_calls(fixture), 0)

    def test_child_runtime_authority_options_and_contract_drift_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _build_dependency_fixture(Path(tmpdir))
            observe_selection, recall_selection = _dependent_selections(fixture)
            observe = _prepare_observe_participant(fixture, observe_selection)
            recall = _prepare_recall_participant(fixture, recall_selection)
            model_activation = _activation(fixture, MODEL_PROVIDER_PLUGIN_ID)
            infer_authority = next(
                item
                for item in fixture.runtime.model_inference_authorities
                if item.provider_id == MODEL_INFER_PROVIDER_ID
            )
            infer_sidecar = next(
                item
                for item in fixture.runtime.provider_contract_sidecars
                if item.provider_id == MODEL_INFER_PROVIDER_ID
            )
            embed_resolver = next(
                item
                for item in fixture.runtime.model_provider_option_resolvers
                if item.provider_id == MODEL_EMBED_PROVIDER_ID
            )

            runtime_activation_drift = replace(
                fixture.runtime,
                activated_manifest_digests=tuple(
                    replace(item, manifest_digest="sha256:" + "1" * 64)
                    if item == model_activation
                    else item
                    for item in fixture.runtime.activated_manifest_digests
                ),
            )
            authority_drift = replace(
                fixture.runtime,
                model_inference_authorities=tuple(
                    replace(
                        item,
                        provider_class=PROVIDER_CLASS_LOCAL_RUNTIME,
                        data_egress_class=DATA_EGRESS_CLASS_LOCAL_PROCESS,
                    )
                    if item == infer_authority
                    else item
                    for item in fixture.runtime.model_inference_authorities
                ),
            )
            options_drift = replace(
                fixture.runtime,
                model_provider_option_resolvers=tuple(
                    ModelProviderOptionsResolverReference(
                        provider_id=item.provider_id,
                        provider_plugin_id=item.provider_plugin_id,
                        capability_name=item.capability_name,
                        resolver=_drifted_embedding_options,
                    )
                    if item == embed_resolver
                    else item
                    for item in fixture.runtime.model_provider_option_resolvers
                ),
            )
            contract_drift = replace(
                fixture.runtime,
                provider_contract_sidecars=tuple(
                    replace(item, contract_digest="sha256:" + "2" * 64)
                    if item == infer_sidecar
                    else item
                    for item in fixture.runtime.provider_contract_sidecars
                ),
            )

            for label, runtime, prepared, revalidate in (
                (
                    "model runtime activation",
                    runtime_activation_drift,
                    observe,
                    _revalidate_observe,
                ),
                ("model inference authority", authority_drift, observe, _revalidate_observe),
                ("embedding options", options_drift, recall, _revalidate_recall),
                ("model contract", contract_drift, observe, _revalidate_observe),
            ):
                with self.subTest(drift=label):
                    drifted_fixture = replace(fixture, runtime=runtime)
                    _assert_unavailable(
                        self,
                        lambda drifted_fixture=drifted_fixture, prepared=prepared, revalidate=revalidate: (
                            revalidate(drifted_fixture, prepared)
                        ),
                    )

            self.assertEqual(_model_call_count(model_call_log), 0)
            self.assertEqual(_total_calls(fixture), 0)


def _build_dependency_fixture(root: Path) -> tuple[_Fixture, Path]:
    fixture = _build_fixture(root)
    _copy_contract_steward(fixture.source_root)
    _add_model_requirements_to_memory_provider(fixture.source_root)
    model_call_log = root / "memory-dependency-model-calls.log"
    _write_provider_plugin(
        fixture.source_root,
        provider_call_log_path=model_call_log,
        behavior="valid",
    )
    _write_model_provider(fixture.source_root, model_call_log=model_call_log)

    install_enable_activate_plugin(
        fixture.app_home,
        MODEL_EMBED_PROVIDER_PLUGIN_ID,
        fixture.source_root,
    )
    install_enable_activate_plugin(
        fixture.app_home,
        MODEL_PROVIDER_PLUGIN_ID,
        fixture.source_root,
    )
    install_enable_activate_plugin(
        fixture.app_home,
        PROVIDER_ONE_PLUGIN_ID,
        fixture.source_root,
    )
    runtime = load_plugin_runtime_providers(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
    )
    return replace(fixture, runtime=runtime), model_call_log


def _dependent_selections(
    fixture: _Fixture,
) -> tuple[MemoryObserveParticipantSelection, MemoryRecallParticipantSelection]:
    owner = _activation(fixture, PROVIDER_ONE_PLUGIN_ID)
    embedding_binding = resolve_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=owner.plugin_id,
        provider_id=MODEL_EMBED_PROVIDER_ID,
        model_id=MODEL_ID,
    )
    retention = _retention_dependency(fixture)
    observe_dependency = MemoryDependencyProfile.for_observe(
        "fixture.memory.dependencies.current_observe_children.v1",
        owner,
        retention_inference=retention,
        document_embedding=MemoryDocumentEmbeddingDependency(embedding_binding),
    )
    recall_dependency = MemoryDependencyProfile.for_recall(
        "fixture.memory.dependencies.current_recall_child.v1",
        owner,
        query_embedding=MemoryQueryEmbeddingDependency(embedding_binding),
    )
    return (
        MemoryObserveParticipantSelection(
            provider_id=_provider_id(1, "observe"),
            participant_ordinal=0,
            participant_required=True,
            **_profiles(observe_dependency),
        ),
        MemoryRecallParticipantSelection(
            provider_id=_provider_id(1, "recall"),
            participant_ordinal=0,
            participant_required=True,
            **_profiles(recall_dependency),
        ),
    )


def _retention_dependency(fixture: _Fixture) -> MemoryRetentionInferenceDependency:
    owner = _activation(fixture, PROVIDER_ONE_PLUGIN_ID)
    provider = next(
        item
        for item in fixture.runtime.active_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    provider_activation = _activation(fixture, MODEL_PROVIDER_PLUGIN_ID)
    provider_contract = next(
        item
        for item in fixture.runtime.provider_contract_sidecars
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    authority = next(
        item
        for item in fixture.runtime.model_inference_authorities
        if item.provider_id == MODEL_INFER_PROVIDER_ID
    )
    plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            fixture.runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=MODEL_INFER_PROVIDER_ID,
        downstream_provider_id=None,
        downstream_requirements=fixture.runtime.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(plan)
    if binding_context is None:
        raise AssertionError("retention-inference child binding did not resolve")
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=RETENTION_MODEL_ID,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return MemoryRetentionInferenceDependency(
        caller_activation=owner,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
    )


def _add_model_requirements_to_memory_provider(source_root: Path) -> None:
    manifest_path = source_root / "memory_plan_provider_1" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    capabilities = manifest["capabilities"]
    capabilities["requires"] = [MODEL_INFER_CAPABILITY_NAME, MODEL_EMBED_CAPABILITY_NAME]
    capabilities["contract_requirements"] = [
        {
            "name": MODEL_INFER_CAPABILITY_NAME,
            "accepts": [_model_infer_contract_reference()],
        },
        {
            "name": MODEL_EMBED_CAPABILITY_NAME,
            "accepts": [_model_embed_contract_reference()],
        },
    ]
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_model_provider(source_root: Path, *, model_call_log: Path) -> None:
    plugin_dir = source_root / "memory_dependency_models"
    plugin_dir.mkdir(parents=True)
    manifest = {
        "id": MODEL_PROVIDER_PLUGIN_ID,
        "name": MODEL_PROVIDER_PLUGIN_ID,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [_model_infer_contract_reference()],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "runtime_artifacts": ["runtime.py"],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / "runtime.py").write_text(
        _model_runtime_source(model_call_log),
        encoding="utf-8",
    )


def _model_runtime_source(model_call_log: Path) -> str:
    return f"""from __future__ import annotations

CALL_LOG = {str(model_call_log)!r}


def handle_model_infer(request):
    with open(CALL_LOG, "a", encoding="utf-8") as stream:
        stream.write("model.infer called\\n")
    return {{"schema_version": 1, "output": [{{"type": "text", "text": "retain"}}]}}


def register(context):
    context.provide_capability(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        capability_name="model.infer",
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_provider_contract(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},
    )
    context.declare_model_inference_authority(
        provider_id={MODEL_INFER_PROVIDER_ID!r},
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
"""


def _drifted_embedding_options(query, context):
    return {
        "schema_id": "model.provider_options.v1",
        "provider_id": MODEL_EMBED_PROVIDER_ID,
        "capability_name": MODEL_EMBED_CAPABILITY_NAME,
        "options": [
            {
                "model_id": MODEL_ID,
                "availability": "available",
                "resolved_target": {
                    "revision_kind": "immutable",
                    "revision_id": "fixture.embedding.weights.v2",
                    "dimensions": 4,
                    "query_preprocessing_id": "fixture.embedding.query.identity.v1",
                    "document_preprocessing_id": "fixture.embedding.document.identity.v1",
                    "normalization": "none",
                },
            }
        ],
    }


def _model_infer_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }


def _model_embed_contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
    }


def _model_call_count(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


if __name__ == "__main__":
    unittest.main()
