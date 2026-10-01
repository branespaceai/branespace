from __future__ import annotations

import gc
import hashlib
import unittest
import warnings
from collections.abc import Mapping
from dataclasses import replace

from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_planner_facets import (
    RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID,
    RelevanceHostProjectionPlannerFacetValidationError,
    RelevanceHostProjectionPlannerInvocationError,
    materialize_relevance_host_projection_planner_runtime_facets,
    relevance_host_projection_planner_runtime_facet_validation_failures_for,
    typed_relevance_host_projection_planner_declarations_from_context,
)
from branespace.app.services.extensions.runtime.facets.relevance_projection_worker_facets import (
    typed_relevance_projection_worker_declarations_from_context,
)
from branespace.app.services.extensions.runtime.loading.contribution_materialization import (
    materialize_runtime_contribution,
)
from branespace.app.services.extensions.runtime.loading.contribution_publication import (
    RuntimeContribution,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.relevance.maintenance.planner_protocol import (
    RelevanceHostProjectionEmbeddingTarget,
    RelevanceHostProjectionPlannerPhase,
    RelevanceHostProjectionPlannerRequest,
    RelevanceHostProjectionPlannerResponse,
    RelevanceHostProjectionRankingIncompatible,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionRankingDescriptor,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord
from tests.unit.app.services.plugin_runtime.test_relevance_projection_worker_facets import (
    core_relevance_source_record,
)
from tests.unit.app.services.plugin_runtime.test_relevance_provider_facets import (
    OTHER_VECTOR_SPACE_DIGEST,
    PLUGIN_ID,
    PROVIDER_ID,
    activated_fixture,
    contract_sidecar,
    declare_host_local_support,
    materialize_relevance_provider_runtime_facets,
    relevance_handler,
    runtime_context,
)

_CAPTURED_CONTEXTS: list[object] = []


def selecting_planner(request: object, context: object) -> object:
    assert isinstance(request, Mapping)
    assert "retained_vector_space_digest" not in request
    assert context.retained_vector_space_digest is None
    _CAPTURED_CONTEXTS.append(context)
    target = RelevanceHostProjectionEmbeddingTarget.from_payload(
        request["eligible_embedding_targets"][0]
    )
    return RelevanceHostProjectionPlannerResponse(
        phase=request["phase"],
        request_digest=context.request_digest,
        planning_key_digest=context.planning_key_digest,
        selected_embedding_target=target,
    ).payload


def revalidating_planner(request: object, context: object) -> object:
    assert isinstance(request, Mapping)
    assert context.retained_vector_space_digest == request["retained_vector_space_digest"]
    _CAPTURED_CONTEXTS.append(context)
    return RelevanceHostProjectionPlannerResponse(
        phase=request["phase"],
        request_digest=context.request_digest,
        planning_key_digest=context.planning_key_digest,
        selected_embedding_target=RelevanceHostProjectionEmbeddingTarget.from_payload(
            request["selected_embedding_target"]
        ),
        ranking_descriptor=RelevanceHostProjectionRankingDescriptor.from_payload(
            request["expected_ranking_descriptor"]
        ),
    ).payload


async def async_planner(request: object, context: object) -> object:
    return request, context


def changed_ranking_planner(request: object, context: object) -> object:
    response = dict(revalidating_planner(request, context))
    response["ranking_descriptor"] = dict(response["ranking_descriptor"])
    response["ranking_descriptor"]["algorithm_digest"] = digest("e")
    return response


def spoofed_incompatibility_planner(request: object, context: object) -> object:
    raise RelevanceHostProjectionRankingIncompatible("untrusted provider exception")


async def _deferred_planner_response() -> None:
    return None


def coroutine_returning_planner(request: object, context: object) -> object:
    del request, context
    return _deferred_planner_response()


def host_projection_worker(request: object, context: object) -> tuple[object, object]:
    return request, context


def shared_planner_and_worker(request: object, context: object) -> tuple[object, object]:
    return request, context


class RelevanceHostProjectionPlannerRegistrationTests(unittest.TestCase):
    def test_narrow_registration_does_not_enter_generic_provider_handlers(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)

        context.declare_relevance_host_projection_planner(
            provider_id=PROVIDER_ID,
            handler=selecting_planner,
        )

        self.assertEqual(len(context.provider_handlers), 1)
        self.assertIs(context.provider_handlers[0].handler, relevance_handler)
        declarations = context.relevance_host_projection_planner_declarations
        self.assertEqual(len(declarations), 1)
        self.assertIs(declarations[0].handler, selecting_planner)
        self.assertFalse(
            any(reference.handler is selecting_planner for reference in context.provider_handlers)
        )

    def test_registration_requires_host_route_sync_signature_and_non_query_handler(self) -> None:
        no_route = runtime_context()
        with self.assertRaisesRegex(CapabilityRegistrationError, "host-local"):
            no_route.declare_relevance_host_projection_planner(
                provider_id=PROVIDER_ID,
                handler=selecting_planner,
            )

        context = runtime_context()
        declare_host_local_support(context)
        with self.assertRaisesRegex(CapabilityRegistrationError, "dedicated non-query"):
            context.declare_relevance_host_projection_planner(
                provider_id=PROVIDER_ID,
                handler=relevance_handler,
            )
        with self.assertRaisesRegex(CapabilityRegistrationError, "synchronously"):
            context.declare_relevance_host_projection_planner(
                provider_id=PROVIDER_ID,
                handler=async_planner,
            )

    def test_typed_extraction_requires_exact_host_local_provider_coverage(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)

        declarations, error = typed_relevance_host_projection_planner_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
            worker_declarations=(),
        )

        self.assertEqual(declarations, ())
        self.assertEqual(
            error,
            "relevance host-projection planners must exactly cover host-local providers",
        )

        context.declare_relevance_host_projection_planner(
            provider_id=PROVIDER_ID,
            handler=selecting_planner,
        )
        declarations, error = typed_relevance_host_projection_planner_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
            worker_declarations=(),
        )

        self.assertIsNone(error)
        self.assertEqual(len(declarations), 1)

    def test_planner_handler_must_be_distinct_from_projection_worker(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=shared_planner_and_worker,
        )
        context.declare_relevance_host_projection_planner(
            provider_id=PROVIDER_ID,
            handler=shared_planner_and_worker,
        )
        worker_declarations, worker_error = (
            typed_relevance_projection_worker_declarations_from_context(
                context,
                relevance_declarations=context.relevance_provider_runtime_declarations,
            )
        )
        self.assertIsNone(worker_error)

        declarations, error = typed_relevance_host_projection_planner_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
            worker_declarations=worker_declarations,
        )

        self.assertEqual(declarations, ())
        self.assertEqual(
            error,
            "relevance host-projection planner has no dedicated exact provider",
        )


class RelevanceHostProjectionPlannerMaterializationTests(unittest.TestCase):
    def setUp(self) -> None:
        _CAPTURED_CONTEXTS.clear()

    def test_one_declaration_expands_to_each_exact_host_local_route_support(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="plugin_local_provider",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="host_vector",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
            host_vector_space_digests=(OTHER_VECTOR_SPACE_DIGEST,),
        )
        context.declare_relevance_host_projection_planner(
            provider_id=PROVIDER_ID,
            handler=selecting_planner,
        )
        activated, snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "planner.py"),
            provider_paths=("runtime.py", "planner.py"),
        )
        provenance = planner_provenance()
        provider_facets = provider_runtime_facets(
            context,
            activated=activated,
            snapshot=snapshot,
            provenance=provenance,
        )

        facets = materialize_relevance_host_projection_planner_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_host_projection_planner_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )

        self.assertEqual(len(facets), 2)
        self.assertTrue(
            all(facet.facet_id == RELEVANCE_HOST_PROJECTION_PLANNER_FACET_ID for facet in facets)
        )
        self.assertTrue(all(facet.provider_runtime_facet is provider_facets[0] for facet in facets))
        self.assertEqual(
            {facet.route_support.authority_kind for facet in facets},
            {"core_local", "plugin_local_provider"},
        )
        for facet in facets:
            self.assertTrue(
                any(facet.route_support is support for support in provider_facets[0].route_supports)
            )

    def test_materialization_requires_planner_origin_in_provider_artifact_subset(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        context.declare_relevance_host_projection_planner(
            provider_id=PROVIDER_ID,
            handler=selecting_planner,
        )
        activated, snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "planner.py"),
            provider_paths=("runtime.py",),
        )
        provenance = planner_provenance()
        provider_facets = provider_runtime_facets(
            context,
            activated=activated,
            snapshot=snapshot,
            provenance=provenance,
        )

        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerFacetValidationError,
            "provider artifact subset",
        ):
            materialize_relevance_host_projection_planner_runtime_facets(
                activated,
                provider_facets=provider_facets,
                declarations=context.relevance_host_projection_planner_declarations,
                runtime_artifact_snapshot=snapshot,
                runtime_import_provenance=provenance,
                entrypoint_module_name="runtime",
                runtime_manifest_path="/fixture/runtime/plugin.json",
            )

    def test_invoke_uses_exact_coordinates_rematerializes_and_revokes_context(self) -> None:
        _context, _activated, _snapshot, _provider_facets, facets = planner_fixture()
        facet = facets[0]
        request = selection_request(facet)

        response = facet.invoke(request)

        self.assertIs(type(response), RelevanceHostProjectionPlannerResponse)
        self.assertEqual(response.request_digest, request.digest)
        self.assertEqual(response.planning_key_digest, request.planning_key_digest)
        self.assertEqual(response.selected_embedding_target, request.eligible_embedding_targets[0])
        captured = _CAPTURED_CONTEXTS[-1]
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerInvocationError,
            "no longer active",
        ):
            _ = captured.request_digest
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerInvocationError, "no longer active"
        ):
            _ = captured.retained_vector_space_digest

        escaped = replace(request, route_support_digest=digest("f"))
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerFacetValidationError,
            "exact provider-route custody",
        ):
            facet.invoke(escaped)

    def test_retained_vector_evidence_matches_payload_and_is_revoked_after_ranking(self) -> None:
        _context, _activated, _snapshot, _provider_facets, facets = planner_fixture(
            handler=revalidating_planner
        )
        facet = facets[0]
        selection = selection_request(facet)
        target = selection.eligible_embedding_targets[0]
        vector = ModelEmbeddingVectorSpace.from_parts(
            provider_id=target.provider_id,
            provider_plugin_id=target.provider_plugin_id,
            provider_artifact_digest=digest("a"),
            model_id=target.model_id,
            revision_kind="immutable",
            revision_id="embedding-v1",
            dimensions=384,
            query_preprocessing_id="query-v1",
            document_preprocessing_id="document-v1",
            normalization="unit_l2",
        )
        descriptor = RelevanceHostProjectionRankingDescriptor(
            algorithm_id="relevance.local.exact_f32",
            algorithm_digest=digest("a"),
            index_kind_id="relevance.index.exact_f32",
            index_kind_digest=digest("b"),
            index_generation=selection.generation,
            ranking_space_id="relevance.space.fixture",
            ranking_space_digest=digest("c"),
            projection_space_kind="vector",
            vector_space_digest=vector.digest,
            metric=vector.payload["distance_metric"],
            normalization=vector.payload["normalization"],
            dimensions=vector.dimensions,
            exact_rerank_id="relevance.rerank.cosine_f32",
            exact_rerank_version=1,
            rerank_rule_digest=digest("d"),
        )
        request = replace(
            selection,
            phase=RelevanceHostProjectionPlannerPhase.REVALIDATE_RANKING,
            eligible_embedding_targets=(),
            selection_digest=digest("e"),
            selected_embedding_target=target,
            embedding_binding_digest=digest("f"),
            vector_space=vector,
            expected_ranking_descriptor=descriptor,
            retained_vector_space_digest=vector.digest,
        )
        response = facet.invoke(request)
        self.assertEqual(response.ranking_descriptor, descriptor)
        self.assertEqual(response.selected_embedding_target, target)
        with self.assertRaisesRegex(
            RelevanceHostProjectionPlannerInvocationError, "no longer active"
        ):
            _ = _CAPTURED_CONTEXTS[-1].retained_vector_space_digest

        changed = planner_fixture(handler=changed_ranking_planner)[-1][0]
        with self.assertRaises(RelevanceHostProjectionRankingIncompatible):
            changed.invoke(request)
        spoofed = planner_fixture(handler=spoofed_incompatibility_planner)[-1][0]
        with self.assertRaises(RelevanceHostProjectionPlannerInvocationError):
            spoofed.invoke(request)

        class UnreadableMapping(Mapping):
            def __init__(self, error):
                self.error = error

            def __getitem__(self, key):
                raise self.error

            def __iter__(self):
                raise self.error

            def __len__(self):
                return 1

        for error_type in (RelevanceHostProjectionRankingIncompatible, RuntimeError):
            for field in (None, "selected_embedding_target", "ranking_descriptor"):
                with self.subTest(callback_error=error_type.__name__, field=field):

                    def unreadable_planner(request, context, *, error_type=error_type, field=field):
                        unreadable = UnreadableMapping(error_type("untrusted response callback"))
                        if field is None:
                            return unreadable
                        response = dict(revalidating_planner(request, context))
                        response[field] = unreadable
                        return response

                    unreadable = planner_fixture(handler=unreadable_planner)[-1][0]
                    with self.assertRaises(RelevanceHostProjectionPlannerFacetValidationError):
                        unreadable.invoke(request)

    def test_sync_handler_returning_coroutine_is_closed_and_rejected_without_warning(self) -> None:
        _context, _activated, _snapshot, _provider_facets, facets = planner_fixture(
            handler=coroutine_returning_planner
        )
        request = selection_request(facets[0])

        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            with self.assertRaisesRegex(
                RelevanceHostProjectionPlannerFacetValidationError,
                "complete synchronously",
            ):
                facets[0].invoke(request)
            gc.collect()

        self.assertFalse(
            any(issubclass(item.category, RuntimeWarning) for item in captured),
            captured,
        )

    def test_full_contribution_materialization_keeps_planner_private(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        context.declare_relevance_host_projection_planner(
            provider_id=PROVIDER_ID,
            handler=selecting_planner,
        )
        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=host_projection_worker,
        )
        context.declare_provider_contract(
            provider_id=PROVIDER_ID,
            steward_plugin_id=RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=RELEVANCE_QUERY_CONTRACT_ID,
            contract_digest=RELEVANCE_QUERY_CONTRACT_DIGEST,
        )
        activated, snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "planner.py", "worker.py"),
            provider_paths=("runtime.py", "planner.py", "worker.py"),
        )
        provenance = planner_provenance(include_worker=True)

        loaded = materialize_runtime_contribution(
            activated,
            context=context,
            entrypoint="runtime:register",
            runtime_manifest_path="/fixture/runtime/plugin.json",
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            source_records=(
                SourcePluginRecord(
                    source_root="/fixture",
                    manifest_path=activated.manifest_path,
                    manifest=activated.manifest,
                ),
                core_relevance_source_record(),
            ),
        )

        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(len(loaded[0].relevance_host_projection_planner_runtime_facets), 1)
        self.assertNotIn(
            selecting_planner,
            tuple(reference.handler for reference in loaded[3]),
        )


class RelevanceHostProjectionPlannerPublicationTests(unittest.TestCase):
    def test_publication_rejects_same_length_duplicate_substitution(self) -> None:
        context, _activated, _snapshot, provider_facets, planner_facets = planner_fixture(
            two_routes=True
        )
        self.assertEqual(len(planner_facets), 2)
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_host_projection_planner_runtime_facets=planner_facets,
        )
        substituted = (planner_facets[0], planner_facets[0])
        contribution = runtime_contribution(
            context,
            result=result,
            provider_facets=provider_facets,
            planner_facets=substituted,
        )

        failures = relevance_host_projection_planner_runtime_facet_validation_failures_for(
            (contribution,)
        )

        self.assertIn("load-result custody", failures[PLUGIN_ID])

        duplicated_result = replace(
            result,
            _relevance_host_projection_planner_runtime_facets=substituted,
        )
        duplicated = runtime_contribution(
            context,
            result=duplicated_result,
            provider_facets=provider_facets,
            planner_facets=substituted,
        )
        failures = relevance_host_projection_planner_runtime_facet_validation_failures_for(
            (duplicated,)
        )
        self.assertIn("exactly cover", failures[PLUGIN_ID])

    def test_publication_detects_load_identity_and_route_coverage_tampering(self) -> None:
        context, _activated, _snapshot, provider_facets, planner_facets = planner_fixture()
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_host_projection_planner_runtime_facets=planner_facets,
        )
        contribution = runtime_contribution(
            context,
            result=result,
            provider_facets=provider_facets,
            planner_facets=planner_facets,
        )

        self.assertEqual(
            relevance_host_projection_planner_runtime_facet_validation_failures_for(
                (contribution,)
            ),
            {},
        )

        escaped_load = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
        )
        escaped = runtime_contribution(
            context,
            result=escaped_load,
            provider_facets=provider_facets,
            planner_facets=planner_facets,
        )
        failures = relevance_host_projection_planner_runtime_facet_validation_failures_for(
            (escaped,)
        )
        self.assertIn("load-result custody", failures[PLUGIN_ID])

        duplicated_facets = (planner_facets[0], planner_facets[0])
        duplicated_result = replace(
            result,
            _relevance_host_projection_planner_runtime_facets=duplicated_facets,
        )
        duplicated = runtime_contribution(
            context,
            result=duplicated_result,
            provider_facets=provider_facets,
            planner_facets=duplicated_facets,
        )
        failures = relevance_host_projection_planner_runtime_facet_validation_failures_for(
            (duplicated,)
        )
        self.assertIn("exactly cover", failures[PLUGIN_ID])

    def test_runtime_loading_result_preserves_exact_private_facet_identity(self) -> None:
        context, _activated, _snapshot, provider_facets, planner_facets = planner_fixture()
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_host_projection_planner_runtime_facets=planner_facets,
        )
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(PLUGIN_ID),),
            providers=context.provider_descriptors,
        )
        registry.seal()

        loading = PluginRuntimeLoadingResult(
            plugin_results=(result,),
            active_capabilities=registry,
            provider_handlers=context.provider_handlers,
            relevance_provider_runtime_facets=provider_facets,
            relevance_host_projection_planner_runtime_facets=planner_facets,
        )

        self.assertIs(
            loading.relevance_host_projection_planner_runtime_facets[0],
            result.relevance_host_projection_planner_runtime_facets[0],
        )


def planner_fixture(*, handler=selecting_planner, two_routes: bool = False):
    context = runtime_context()
    declare_host_local_support(context)
    if two_routes:
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="plugin_local_provider",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="host_vector",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
            host_vector_space_digests=(OTHER_VECTOR_SPACE_DIGEST,),
        )
    context.declare_relevance_host_projection_planner(
        provider_id=PROVIDER_ID,
        handler=handler,
    )
    activated, snapshot, _artifact = activated_fixture(
        runtime_paths=("runtime.py", "planner.py"),
        provider_paths=("runtime.py", "planner.py"),
    )
    provenance = planner_provenance(handler=handler)
    provider_facets = provider_runtime_facets(
        context,
        activated=activated,
        snapshot=snapshot,
        provenance=provenance,
    )
    planner_facets = materialize_relevance_host_projection_planner_runtime_facets(
        activated,
        provider_facets=provider_facets,
        declarations=context.relevance_host_projection_planner_declarations,
        runtime_artifact_snapshot=snapshot,
        runtime_import_provenance=provenance,
        entrypoint_module_name="runtime",
        runtime_manifest_path="/fixture/runtime/plugin.json",
    )
    return context, activated, snapshot, provider_facets, planner_facets


def provider_runtime_facets(context, *, activated, snapshot, provenance):
    return materialize_relevance_provider_runtime_facets(
        activated,
        providers=context.provider_descriptors,
        handlers=context.provider_handlers,
        sidecars=(contract_sidecar(),),
        declarations=context.relevance_provider_runtime_declarations,
        runtime_artifact_snapshot=snapshot,
        runtime_import_provenance=provenance,
    )


def planner_provenance(*, handler=selecting_planner, include_worker: bool = False):
    code_objects = [relevance_handler.__code__, handler.__code__]
    code_artifact_paths = [
        (relevance_handler.__code__, "runtime.py"),
        (handler.__code__, "planner.py"),
    ]
    if include_worker:
        code_objects.append(host_projection_worker.__code__)
        code_artifact_paths.append((host_projection_worker.__code__, "worker.py"))
    return RuntimeArtifactImportProvenance(
        code_objects=tuple(code_objects),
        code_artifact_paths=tuple(code_artifact_paths),
    )


def selection_request(facet) -> RelevanceHostProjectionPlannerRequest:
    target = RelevanceHostProjectionEmbeddingTarget(
        provider_id="ai.branespace.fixture.embedding.provider",
        provider_plugin_id="ai.branespace.fixture.embedding",
        provider_plugin_version="0.1.0",
        provider_manifest_digest=digest("1"),
        provider_runtime_artifact_revision=digest("2"),
        provider_artifact_digest=digest("3"),
        model_id="fixture-embedding",
    )
    settings = {
        "embedding_target": {
            "provider_id": target.provider_id,
            "model_id": target.model_id,
        }
    }
    return RelevanceHostProjectionPlannerRequest(
        phase=RelevanceHostProjectionPlannerPhase.SELECT_EMBEDDING_TARGET,
        operation_route_digest=digest("4"),
        maintenance_route_digest=digest("5"),
        generation=1,
        source_plugin_id="ai.branespace.fixture.source",
        source_authority_id="kernel.domain_records/core_local",
        source_corpus_id="fixture.records",
        semantic_facet_set_digest=digest("6"),
        provider_id=facet.provider_id,
        provider_plugin_id=facet.provider_plugin_id,
        provider_plugin_version=facet.provider_plugin_version,
        activated_manifest_digest=facet.activated_manifest_digest,
        runtime_artifact_revision=facet.runtime_artifact_revision,
        provider_artifact_digest=facet.provider_artifact_digest,
        route_support_digest=facet.route_support_digest,
        settings_revision="fixture-settings-v1",
        settings_digest="sha256:" + hashlib.sha256(canonical_json_bytes(settings)).hexdigest(),
        validated_settings=settings,
        eligible_embedding_targets=(target,),
    )


def runtime_contribution(
    context,
    *,
    result,
    provider_facets,
    planner_facets,
) -> RuntimeContribution:
    return RuntimeContribution(
        plugin_result=result,
        active_plugin=ActivePluginDescriptor(PLUGIN_ID),
        provider_descriptors=context.provider_descriptors,
        provider_handlers=context.provider_handlers,
        model_inference_authorities=(),
        model_inference_downstream_requirements=(),
        app_lifecycle_hook_descriptors=(),
        app_lifecycle_hook_handlers=(),
        provider_contract_sidecars=(contract_sidecar(),),
        relevance_provider_runtime_facets=provider_facets,
        relevance_host_projection_planner_runtime_facets=planner_facets,
    )


def digest(character: str) -> str:
    return "sha256:" + character * 64


if __name__ == "__main__":
    unittest.main()
