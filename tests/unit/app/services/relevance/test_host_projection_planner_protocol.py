from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from typing import Any

from branespace.app.services.relevance.maintenance.planner_protocol import (
    MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS,
    RelevanceHostProjectionEmbeddingTarget,
    RelevanceHostProjectionPlannerPhase,
    RelevanceHostProjectionPlannerRequest,
    RelevanceHostProjectionPlannerResponse,
    RelevanceHostProjectionPlannerValidationError,
    RelevanceHostProjectionRankingIncompatible,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    MAX_RELEVANCE_HOST_PROJECTION_REVISION,
    RelevanceHostProjectionRankingDescriptor,
)


def _digest(character: str) -> str:
    return "sha256:" + (character * 64)


def _canonical_digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _target(
    *,
    manifest_digest: str = _digest("1"),
    runtime_revision: str = _digest("2"),
    artifact_digest: str = _digest("3"),
    model_id: str = "embed-v1",
) -> RelevanceHostProjectionEmbeddingTarget:
    return RelevanceHostProjectionEmbeddingTarget(
        provider_id="model.embedding",
        provider_plugin_id="model.provider",
        provider_plugin_version="1.0.0",
        provider_manifest_digest=manifest_digest,
        provider_runtime_artifact_revision=runtime_revision,
        provider_artifact_digest=artifact_digest,
        model_id=model_id,
    )


def _vector_space(
    target: RelevanceHostProjectionEmbeddingTarget,
    *,
    dimensions: int = 384,
) -> ModelEmbeddingVectorSpace:
    return ModelEmbeddingVectorSpace.from_parts(
        provider_id=target.provider_id,
        provider_plugin_id=target.provider_plugin_id,
        provider_artifact_digest=target.provider_artifact_digest,
        model_id=target.model_id,
        revision_kind="immutable",
        revision_id="embedding-revision-v1",
        dimensions=dimensions,
        query_preprocessing_id="query-v1",
        document_preprocessing_id="document-v1",
        normalization="unit_l2",
    )


def _descriptor(
    vector_space: ModelEmbeddingVectorSpace,
    *,
    generation: int = 7,
    algorithm_digest: str = _digest("a"),
) -> RelevanceHostProjectionRankingDescriptor:
    return RelevanceHostProjectionRankingDescriptor(
        algorithm_id="relevance.local.exact_f32",
        algorithm_digest=algorithm_digest,
        index_kind_id="relevance.index.exact_f32",
        index_kind_digest=_digest("b"),
        index_generation=generation,
        ranking_space_id="relevance.space.crm",
        ranking_space_digest=_digest("c"),
        projection_space_kind="vector",
        vector_space_digest=vector_space.digest,
        metric=vector_space.payload["distance_metric"],
        normalization=vector_space.payload["normalization"],
        dimensions=vector_space.dimensions,
        exact_rerank_id="relevance.rerank.cosine_f32",
        exact_rerank_version=1,
        rerank_rule_digest=_digest("d"),
    )


def _common_request_fields(
    *,
    generation: int = 7,
) -> dict[str, Any]:
    settings = {
        "embedding_target": {
            "provider_id": "model.embedding",
            "model_id": "embed-v1",
        }
    }
    return {
        "operation_route_digest": _digest("4"),
        "maintenance_route_digest": _digest("5"),
        "generation": generation,
        "source_plugin_id": "crm.records",
        "source_authority_id": "kernel.domain_records/core_local",
        "source_corpus_id": "kernel.domain_records",
        "semantic_facet_set_digest": _digest("6"),
        "provider_id": "relevance.local_vector",
        "provider_plugin_id": "relevance.provider",
        "provider_plugin_version": "1.0.0",
        "activated_manifest_digest": _digest("7"),
        "runtime_artifact_revision": _digest("8"),
        "provider_artifact_digest": _digest("9"),
        "route_support_digest": _digest("0"),
        "settings_revision": "settings-v1",
        "settings_digest": _canonical_digest(settings),
        "validated_settings": settings,
    }


def _select_request(
    *targets: RelevanceHostProjectionEmbeddingTarget,
    generation: int = 7,
) -> RelevanceHostProjectionPlannerRequest:
    eligible = tuple(sorted(targets or (_target(),), key=lambda item: item.digest))
    return RelevanceHostProjectionPlannerRequest(
        phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
        eligible_embedding_targets=eligible,
        **_common_request_fields(generation=generation),
    )


def _ranking_request(
    *,
    phase: RelevanceHostProjectionPlannerPhase,
    target: RelevanceHostProjectionEmbeddingTarget | None = None,
    vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace | None = None,
    generation: int = 7,
    source_item_upper_bound: int | None = None,
    expected_descriptor: RelevanceHostProjectionRankingDescriptor | None = None,
    retained_vector_space_digest: str | None = None,
) -> RelevanceHostProjectionPlannerRequest:
    target = target or _target()
    vector_space = vector_space or _vector_space(target)
    return RelevanceHostProjectionPlannerRequest(
        phase=phase,
        selection_digest=_digest("1"),
        selected_embedding_target=target,
        embedding_binding_digest=_digest("2"),
        vector_space=vector_space,
        source_item_upper_bound=source_item_upper_bound,
        expected_ranking_descriptor=expected_descriptor,
        retained_vector_space_digest=retained_vector_space_digest,
        **_common_request_fields(generation=generation),
    )


def _response(
    request: RelevanceHostProjectionPlannerRequest,
    *,
    target: RelevanceHostProjectionEmbeddingTarget | None = None,
    descriptor: RelevanceHostProjectionRankingDescriptor | None = None,
) -> RelevanceHostProjectionPlannerResponse:
    return RelevanceHostProjectionPlannerResponse(
        phase=request.phase,
        request_digest=request.digest,
        planning_key_digest=request.planning_key_digest,
        selected_embedding_target=target or request.selected_embedding_target,
        ranking_descriptor=descriptor,
    )


class RelevanceHostProjectionPlannerProtocolTests(unittest.TestCase):
    def capability(self):
        from branespace.kernel.ports.relevance.native_vector_layouts import (
            NativeVectorIndexCapability,
        )

        return NativeVectorIndexCapability(
            "synthetic.ivf.v1", _digest("a"), "ivf", "float32", "cosine", "unit_l2", 1, 8192
        )

    def test_index_facts_are_bound_to_request_digest_but_not_model_selection_identity(self):
        request = _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
            source_item_upper_bound=1,
        )
        capability = self.capability()
        described = replace(request, storage_index_capabilities=(capability,))
        self.assertNotEqual(request.digest, described.digest)
        self.assertEqual(request.planning_key_digest, described.planning_key_digest)
        self.assertEqual(
            dict(described.payload["storage_index_capabilities"][0]), capability.payload
        )
        self.assertEqual(type(capability).from_payload(capability.payload), capability)
        reply = _response(described, descriptor=_descriptor(described.vector_space))
        with self.assertRaises(RelevanceHostProjectionPlannerValidationError):
            reply.validate_for(request)

    def test_index_facts_reject_bad_types_duplicates_excess_and_wrong_space(self):
        request = _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
            source_item_upper_bound=1,
        )
        cap = self.capability()
        for invalid in (
            [cap],
            (object(),),
            (cap, cap),
            tuple(replace(cap, index_kind_id=f"synthetic.ivf.v{i}") for i in range(9)),
            (replace(cap, minimum_dimensions=4096),),
            (replace(cap, index_kind_id="z.ivf"), cap),
        ):
            with (
                self.subTest(value=type(invalid).__name__),
                self.assertRaises(RelevanceHostProjectionPlannerValidationError),
            ):
                replace(request, storage_index_capabilities=invalid)
        with self.assertRaises(RelevanceHostProjectionPlannerValidationError):
            replace(_select_request(), storage_index_capabilities=(cap,))

    def test_native_text_layout_keeps_source_and_facet_boundaries(self):
        from branespace.kernel.domain.relevance.host_projection_jobs import (
            RelevanceHostProjectionFacetDeclaration,
            RelevanceHostProjectionFacetSet,
        )
        from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
        from branespace.kernel.ports.relevance.native_vector_layouts import (
            supports_message_text_layout,
        )

        def facets(*names, plugin=MESSAGE_SOURCE_PLUGIN_ID):
            return RelevanceHostProjectionFacetSet.from_declarations(
                source_plugin_id=plugin,
                declarations=tuple(
                    RelevanceHostProjectionFacetDeclaration(name, _digest("a")) for name in names
                ),
            )

        self.assertTrue(supports_message_text_layout(facets("message.text")))
        self.assertTrue(
            supports_message_text_layout(
                facets(
                    "message.text", *(f"message.generated_image_{index}" for index in range(1, 5))
                )
            )
        )
        for value in (
            facets("message.generated_image_1"),
            facets("message.text", "message.generated_image_5"),
            facets("message.text", "message.unknown"),
            facets("message.text", plugin="another.source"),
            {"declarations": ["message.text"]},
        ):
            with self.subTest(value=value):
                self.assertFalse(supports_message_text_layout(value))

    def test_message_index_facts_are_not_offered_to_another_source_or_facet(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.app.services.relevance.runtime.production import (
            _ProductionRelevanceResolver,
        )
        from branespace.kernel.domain.relevance.message_source import (
            MESSAGE_SOURCE_AUTHORITY_ID,
            MESSAGE_SOURCE_CORPUS_ID,
            MESSAGE_SOURCE_PLUGIN_ID,
        )

        storage = Mock()
        storage.open.side_effect = AssertionError("wrong source accessed message storage")
        resolver = SimpleNamespace(
            _storage=storage, _native_vector_layouts=object(), _base_request=lambda **values: values
        )
        selected = SimpleNamespace(
            facts=None,
            selection_digest=_digest("1"),
            target=_target(),
            binding=SimpleNamespace(digest=_digest("2"), vector_space=_vector_space(_target())),
            compatible_promoted_generation=None,
        )
        for authority, corpus, plugin, facets in (
            (
                "records/local",
                MESSAGE_SOURCE_CORPUS_ID,
                MESSAGE_SOURCE_PLUGIN_ID,
                ("message.text",),
            ),
            (MESSAGE_SOURCE_AUTHORITY_ID, "records", MESSAGE_SOURCE_PLUGIN_ID, ("message.text",)),
            (
                MESSAGE_SOURCE_AUTHORITY_ID,
                MESSAGE_SOURCE_CORPUS_ID,
                "other.plugin",
                ("message.text",),
            ),
            (
                MESSAGE_SOURCE_AUTHORITY_ID,
                MESSAGE_SOURCE_CORPUS_ID,
                MESSAGE_SOURCE_PLUGIN_ID,
                ("message.text", "message.image"),
            ),
        ):
            coordinate = SimpleNamespace(
                source_authority_id=authority,
                source_corpus_id=corpus,
                facet_set=SimpleNamespace(
                    source_plugin_id=plugin,
                    declarations=tuple(SimpleNamespace(facet_id=facet) for facet in facets),
                ),
            )
            value = _ProductionRelevanceResolver._ranking_request(
                resolver,
                phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                sealed_route=None,
                source_coordinate=coordinate,
                generation=7,
                selected=selected,
                source_item_upper_bound=1,
            )
            self.assertEqual(value["storage_index_capabilities"], ())
        storage.open.assert_not_called()

    def test_index_capability_payload_has_no_extensible_authority_or_connection_fields(self):
        from branespace.kernel.ports.relevance.native_vector_layouts import (
            NativeVectorLayoutUnavailable,
        )

        cap = self.capability()
        for delta in (
            {"connection": object()},
            {"ddl": "CREATE TABLE"},
            {"minimum_dimensions": True},
            {"maximum_dimensions": 8193},
            {"metric": "euclidean"},
            {"representation": "float16"},
            {"index_kind_digest": "invalid"},
            {"algorithm": lambda: None},
        ):
            with (
                self.subTest(fields=tuple(delta)),
                self.assertRaises(NativeVectorLayoutUnavailable),
            ):
                type(cap).from_payload({**cap.payload, **delta})

    def test_ordinary_requests_omit_retained_evidence_and_keep_existing_digest(self) -> None:
        requests = (
            _select_request(_target()),
            _ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                source_item_upper_bound=0,
            ),
        )
        for request in requests:
            with self.subTest(phase=request.phase):
                explicit_none = replace(request, retained_vector_space_digest=None)
                self.assertNotIn("retained_vector_space_digest", request.payload)
                self.assertEqual(explicit_none.payload, request.payload)
                self.assertEqual(explicit_none.digest, request.digest)

    def test_exact_retained_space_allows_only_embedding_artifact_drift_in_ranking(self) -> None:
        previous = _target()
        current = replace(
            previous,
            provider_plugin_version="1.1.0",
            provider_manifest_digest=_digest("a"),
            provider_runtime_artifact_revision=_digest("b"),
            provider_artifact_digest=_digest("c"),
        )
        multimodal = ModelMultimodalEmbeddingVectorSpace.from_resolved_target(
            provider_id=previous.provider_id,
            provider_plugin_id=previous.provider_plugin_id,
            provider_artifact_digest=previous.provider_artifact_digest,
            model_id=previous.model_id,
            resolved_target={
                "revision_kind": "immutable",
                "revision_id": "embedding-revision-v1",
                "dimensions": 384,
                "aligned_modalities": ["text", "raster_image"],
                "retrieval_pairings": [
                    "text:text",
                    "text:raster_image",
                    "raster_image:text",
                    "raster_image:raster_image",
                ],
                "text_query_preprocessing_id": "query-v1",
                "text_document_preprocessing_id": "document-v1",
                "raster_query_preprocessing_id": "image-query-v1",
                "raster_document_preprocessing_id": "image-document-v1",
                "normalization": "unit_l2",
            },
        )
        for vector in (_vector_space(previous), multimodal):
            descriptor = _descriptor(vector)
            for phase in (
                RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
            ):
                with self.subTest(vector=type(vector).__name__, phase=phase):
                    fields = (
                        {"source_item_upper_bound": 3}
                        if phase.value == "describe_ranking"
                        else {"expected_descriptor": descriptor}
                    )
                    request = _ranking_request(
                        phase=phase,
                        target=current,
                        vector_space=vector,
                        retained_vector_space_digest=vector.digest,
                        **fields,
                    )
                    self.assertEqual(request.payload["retained_vector_space_digest"], vector.digest)
                    self.assertEqual(request.payload["selected_embedding_target"], current.payload)
                    self.assertIs(
                        _response(request, descriptor=descriptor)
                        .validate_for(request)
                        .ranking_descriptor,
                        descriptor,
                    )
                    with self.assertRaisesRegex(
                        RelevanceHostProjectionPlannerValidationError,
                        "changed the selected embedding target",
                    ):
                        _response(request, target=previous, descriptor=descriptor).validate_for(
                            request
                        )
                    for changes in (
                        {"provider_id": "other.embedding"},
                        {"provider_plugin_id": "other.provider"},
                        {"model_id": "other-model"},
                    ):
                        with (
                            self.subTest(changes=changes),
                            self.assertRaisesRegex(
                                RelevanceHostProjectionPlannerValidationError,
                                "does not match the selected embedding target",
                            ),
                        ):
                            replace(request, selected_embedding_target=replace(current, **changes))

    def test_retained_evidence_is_exact_phase_bound_and_part_of_request_digest(self) -> None:
        for invalid in (True, 1, "not-a-digest", _digest("f")):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(RelevanceHostProjectionPlannerValidationError),
            ):
                _ranking_request(
                    phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                    source_item_upper_bound=1,
                    retained_vector_space_digest=invalid,
                )
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError, "invalid phase fields"
        ):
            replace(
                _select_request(_target()),
                retained_vector_space_digest=_vector_space(_target()).digest,
            )
        original = _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING, source_item_upper_bound=1
        )
        retained = replace(original, retained_vector_space_digest=original.vector_space.digest)
        self.assertNotEqual(original.digest, retained.digest)
        self.assertEqual(original.planning_key_digest, retained.planning_key_digest)
        with self.assertRaisesRegex(RelevanceHostProjectionPlannerValidationError, "exact request"):
            _response(original, descriptor=_descriptor(original.vector_space)).validate_for(
                retained
            )

    def test_selection_admits_exact_eligible_target_and_round_trips(self) -> None:
        first = _target(model_id="embed-v1")
        second = _target(
            manifest_digest=_digest("e"),
            runtime_revision=_digest("f"),
            artifact_digest=_digest("0"),
            model_id="embed-v2",
        )
        request = _select_request(first, second)
        response = _response(request, target=second)

        self.assertIs(response.validate_for(request), response)
        self.assertEqual(
            RelevanceHostProjectionPlannerResponse.from_payload(response.payload),
            response,
        )
        self.assertEqual(
            RelevanceHostProjectionEmbeddingTarget.from_payload(second.payload),
            second,
        )

    def test_selection_refuses_an_injected_or_ambiguously_ordered_target(self) -> None:
        admitted = _target()
        injected = _target(
            manifest_digest=_digest("e"),
            runtime_revision=_digest("f"),
            artifact_digest=_digest("0"),
            model_id="embed-injected",
        )
        request = _select_request(admitted)

        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError,
            "ineligible embedding target",
        ):
            _response(request, target=injected).validate_for(request)
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError,
            "uniquely sorted",
        ):
            RelevanceHostProjectionPlannerRequest(
                phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
                eligible_embedding_targets=tuple(
                    reversed(tuple(sorted((admitted, injected), key=lambda x: x.digest)))
                ),
                **_common_request_fields(),
            )

    def test_describe_ranking_binds_generation_and_resolved_vector_space(self) -> None:
        target = _target()
        vector_space = _vector_space(target)
        request = _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
            target=target,
            vector_space=vector_space,
            source_item_upper_bound=4_096,
        )
        descriptor = _descriptor(vector_space)

        response = _response(request, descriptor=descriptor)
        self.assertIs(response.validate_for(request), response)

        for drifted in (
            replace(descriptor, index_generation=8),
            replace(descriptor, vector_space_digest=_digest("e")),
            replace(descriptor, dimensions=768),
        ):
            with (
                self.subTest(drifted=drifted.payload),
                self.assertRaisesRegex(
                    RelevanceHostProjectionPlannerValidationError,
                    "does not match the resolved vector space",
                ),
            ):
                _response(request, descriptor=drifted).validate_for(request)

    def test_ranking_request_refuses_vector_space_for_another_exact_target(self) -> None:
        selected = _target()
        other = _target(artifact_digest=_digest("e"))

        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError,
            "does not match the selected embedding target",
        ):
            _ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                target=selected,
                vector_space=_vector_space(other),
                source_item_upper_bound=1,
            )

    def test_revalidation_requires_exact_descriptor_and_exact_target(self) -> None:
        target = _target()
        vector_space = _vector_space(target)
        descriptor = _descriptor(vector_space)
        request = _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
            target=target,
            vector_space=vector_space,
            expected_descriptor=descriptor,
        )
        response = _response(request, descriptor=descriptor)

        self.assertIs(response.validate_for(request), response)

        same_space_substitution = _target(
            manifest_digest=_digest("e"),
            runtime_revision=_digest("f"),
        )
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError,
            "changed the selected embedding target",
        ):
            _response(
                request,
                target=same_space_substitution,
                descriptor=descriptor,
            ).validate_for(request)

        drifted_descriptor = replace(descriptor, algorithm_digest=_digest("e"))
        with self.assertRaisesRegex(
            RelevanceHostProjectionRankingIncompatible,
            "no longer admits the promoted ranking descriptor",
        ):
            _response(request, descriptor=drifted_descriptor).validate_for(request)

        # Invalid vector/generation evidence cannot establish a changed recipe.
        for invalid in (
            replace(drifted_descriptor, vector_space_digest=_digest("f")),
            replace(drifted_descriptor, index_generation=8),
            replace(drifted_descriptor, dimensions=768),
        ):
            with self.subTest(invalid=invalid.digest):
                with self.assertRaises(RelevanceHostProjectionPlannerValidationError) as raised:
                    _response(request, descriptor=invalid).validate_for(request)
                self.assertNotIsInstance(
                    raised.exception, RelevanceHostProjectionRankingIncompatible
                )

    def test_revalidation_request_refuses_stale_generation_or_vector_descriptor(self) -> None:
        target = _target()
        vector_space = _vector_space(target)
        descriptor = _descriptor(vector_space)

        for kwargs in (
            {"generation": 8, "expected_descriptor": descriptor},
            {
                "vector_space": _vector_space(target, dimensions=768),
                "expected_descriptor": descriptor,
            },
        ):
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaisesRegex(
                    RelevanceHostProjectionPlannerValidationError,
                    "does not match the resolved vector space",
                ),
            ):
                _ranking_request(
                    phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
                    target=target,
                    **kwargs,
                )

        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError,
            "ranking-revalidation planner request",
        ):
            _ranking_request(
                phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
                target=target,
                source_item_upper_bound=4_096,
                expected_descriptor=descriptor,
            )

    def test_numeric_bounds_reject_booleans_and_out_of_range_values(self) -> None:
        target = _target()
        vector_space = _vector_space(target)

        _select_request(target, generation=MAX_RELEVANCE_HOST_PROJECTION_REVISION)
        _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
            target=target,
            vector_space=vector_space,
            source_item_upper_bound=MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS,
        )
        _ranking_request(
            phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
            target=target,
            vector_space=vector_space,
            source_item_upper_bound=1_000_001,
        )
        for generation in (True, 0, MAX_RELEVANCE_HOST_PROJECTION_REVISION + 1):
            with (
                self.subTest(generation=generation),
                self.assertRaisesRegex(
                    RelevanceHostProjectionPlannerValidationError,
                    "generation is invalid",
                ),
            ):
                _select_request(target, generation=generation)
        for upper_bound in (True, -1, MAX_RELEVANCE_HOST_PROJECTION_SOURCE_ITEMS + 1):
            with (
                self.subTest(source_item_upper_bound=upper_bound),
                self.assertRaisesRegex(
                    RelevanceHostProjectionPlannerValidationError,
                    "ranking-description planner request",
                ),
            ):
                _ranking_request(
                    phase=RelevanceHostProjectionPlannerPhase.DESCRIBE_RANKING,
                    target=target,
                    vector_space=vector_space,
                    source_item_upper_bound=upper_bound,
                )

    def test_payload_schema_version_refuses_boolean(self) -> None:
        payload = dict(_target().payload)
        payload["schema_version"] = True

        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerValidationError,
            "schema is invalid",
        ):
            RelevanceHostProjectionEmbeddingTarget.from_payload(payload)


if __name__ == "__main__":
    unittest.main()
