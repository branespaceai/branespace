from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ModelProviderOptionsResolverReference,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    _build_dependency_fixture,
    _dependent_selections,
    _model_call_count,
)
from tests.support.memory.operations.operation_plans import (
    _activation,
    _assert_unavailable,
    _prepare_observe_participant,
    _prepare_recall_participant,
    _revalidate_observe,
    _revalidate_recall,
    _total_calls,
)
from tests.support.models.embedding_provider import (
    FIXTURE_MODEL_ID as MODEL_ID,
)
from tests.support.models.embedding_provider import (
    FIXTURE_PROVIDER_ID as MODEL_EMBED_PROVIDER_ID,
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


if __name__ == "__main__":
    unittest.main()
