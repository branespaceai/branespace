from __future__ import annotations

import copy
import pickle
import unittest

from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime.facets.relevance_projection_worker_facets import (
    RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
    RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID,
    RelevanceProjectionWorkerFacetValidationError,
    materialize_relevance_projection_worker_runtime_facets,
    relevance_projection_worker_runtime_facet_validation_failures_for,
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
from tests.unit.app.services.plugin_runtime.test_relevance_provider_facets import (
    PLUGIN_ID,
    PROVIDER_ID,
    activated_fixture,
    contract_sidecar,
    declare_host_local_support,
    materialize_relevance_provider_runtime_facets,
    relevance_handler,
    runtime_context,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


def host_projection_worker(request: object, context: object) -> tuple[object, object]:
    return request, context


async def plugin_local_projection_worker(
    request: object,
    context: object,
) -> tuple[object, object]:
    return request, context


def authority_local_readiness(request: object, context: object) -> tuple[object, object]:
    return request, context


def host_projection_planner(request: object, context: object) -> tuple[object, object]:
    return request, context


def request_only_projection_worker(request: object) -> object:
    return request


class RelevanceProjectionWorkerRegistrationTests(unittest.TestCase):
    def test_two_narrow_methods_stage_dedicated_non_capability_handlers(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        declare_plugin_local_support(context)

        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=host_projection_worker,
        )
        context.declare_relevance_plugin_local_projection_worker(
            provider_id=PROVIDER_ID,
            handler=plugin_local_projection_worker,
        )

        self.assertEqual(len(context.provider_handlers), 1)
        self.assertIs(context.provider_handlers[0].handler, relevance_handler)
        declarations = context.relevance_projection_worker_declarations
        self.assertEqual(
            tuple(item.worker_facet_id for item in declarations),
            (
                RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
                RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID,
            ),
        )
        self.assertIs(declarations[0].handler, host_projection_worker)
        self.assertIs(declarations[1].handler, plugin_local_projection_worker)

    def test_registration_requires_route_context_signature_and_dedicated_handler(self) -> None:
        no_route = runtime_context()
        with self.assertRaisesRegex(CapabilityRegistrationError, "supported route"):
            no_route.declare_relevance_host_projection_worker(
                provider_id=PROVIDER_ID,
                handler=host_projection_worker,
            )

        context = runtime_context()
        declare_host_local_support(context)
        for handler, detail in (
            (request_only_projection_worker, "request and context"),
            (relevance_handler, "dedicated non-query"),
        ):
            with (
                self.subTest(handler=handler.__name__),
                self.assertRaisesRegex(
                    CapabilityRegistrationError,
                    detail,
                ),
            ):
                context.declare_relevance_host_projection_worker(
                    provider_id=PROVIDER_ID,
                    handler=handler,
                )

        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=host_projection_worker,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "already declared"):
            context.declare_relevance_host_projection_worker(
                provider_id=PROVIDER_ID,
                handler=host_projection_worker,
            )

    def test_typed_extraction_requires_exact_worker_coverage(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)

        declarations, error = typed_relevance_projection_worker_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
        )
        self.assertEqual(declarations, ())
        self.assertEqual(error, "relevance projection workers must exactly cover maintained routes")

        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=host_projection_worker,
        )
        declarations, error = typed_relevance_projection_worker_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
        )
        self.assertIsNone(error)
        self.assertEqual(len(declarations), 1)

    def test_external_authority_local_route_does_not_gain_a_host_worker(self) -> None:
        context = runtime_context()
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="external_provider",
            provider_class="cloud_api",
            route_kind="authority_local_provider",
            query_mode="authority_query",
            connection_type_id="fixture.relevance",
            destination_id=PROVIDER_ID,
            data_egress_class="external_provider",
        )

        declarations, error = typed_relevance_projection_worker_declarations_from_context(
            context,
            relevance_declarations=context.relevance_provider_runtime_declarations,
        )

        self.assertIsNone(error)
        self.assertEqual(declarations, ())
        for method_name in (
            "declare_relevance_host_projection_worker",
            "declare_relevance_plugin_local_projection_worker",
        ):
            with (
                self.subTest(method_name=method_name),
                self.assertRaisesRegex(
                    CapabilityRegistrationError,
                    "supported route",
                ),
            ):
                getattr(context, method_name)(
                    provider_id=PROVIDER_ID,
                    handler=host_projection_worker,
                )


class RelevanceProjectionWorkerMaterializationTests(unittest.TestCase):
    def test_materializer_expands_handlers_to_exact_route_bound_facets(self) -> None:
        context, activated, snapshot, provider_facets, provenance = worker_fixture()

        facets = materialize_relevance_projection_worker_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_projection_worker_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )

        self.assertEqual(len(facets), 2)
        self.assertEqual(
            frozenset(facet.worker_facet_id for facet in facets),
            {
                RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID,
                RELEVANCE_PLUGIN_LOCAL_PROJECTION_WORKER_FACET_ID,
            },
        )
        for facet in facets:
            self.assertIs(facet.provider_runtime_facet, provider_facets[0])
            self.assertTrue(
                any(facet.route_support is support for support in provider_facets[0].route_supports)
            )
            self.assertEqual(facet.provider_plugin_version, "0.1.0")
            self.assertEqual(facet.runtime_artifact_revision, activated.runtime_artifact_revision)
            self.assertFalse(hasattr(facet, "handler"))
            with self.assertRaises(TypeError):
                pickle.dumps(facet)
            with self.assertRaises(TypeError):
                copy.copy(facet)
            with self.assertRaises(TypeError):
                copy.deepcopy(facet)

        host_facet = next(
            facet
            for facet in facets
            if facet.worker_facet_id == RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
        )
        request = object()
        operation_context = object()
        self.assertEqual(
            host_facet.invoke(request, operation_context),
            (request, operation_context),
        )

    def test_one_host_handler_materializes_for_each_exact_host_route(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="plugin_local_provider",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="authority_query",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
        )
        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=host_projection_worker,
        )
        activated, snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "worker.py"),
            provider_paths=("runtime.py", "worker.py"),
        )
        provenance = worker_provenance()
        provider_facets = provider_runtime_facets(
            context,
            activated=activated,
            snapshot=snapshot,
            provenance=provenance,
        )

        facets = materialize_relevance_projection_worker_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_projection_worker_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )

        self.assertEqual(len(facets), 2)
        self.assertTrue(
            all(
                facet.worker_facet_id == RELEVANCE_HOST_PROJECTION_WORKER_FACET_ID
                for facet in facets
            )
        )

    def test_materializer_rejects_missing_or_out_of_subset_worker(self) -> None:
        context, activated, snapshot, provider_facets, provenance = worker_fixture()
        with self.assertRaisesRegex(
            RelevanceProjectionWorkerFacetValidationError,
            "exactly cover",
        ):
            materialize_relevance_projection_worker_runtime_facets(
                activated,
                provider_facets=provider_facets,
                declarations=context.relevance_projection_worker_declarations[:1],
                runtime_artifact_snapshot=snapshot,
                runtime_import_provenance=provenance,
                entrypoint_module_name="runtime",
                runtime_manifest_path="/fixture/runtime/plugin.json",
            )

        restricted_activated, restricted_snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "worker.py"),
            provider_paths=("runtime.py",),
        )
        restricted_provider_facets = provider_runtime_facets(
            context,
            activated=restricted_activated,
            snapshot=restricted_snapshot,
            provenance=provenance,
        )
        with self.assertRaisesRegex(
            RelevanceProjectionWorkerFacetValidationError,
            "provider artifact subset",
        ):
            materialize_relevance_projection_worker_runtime_facets(
                restricted_activated,
                provider_facets=restricted_provider_facets,
                declarations=context.relevance_projection_worker_declarations,
                runtime_artifact_snapshot=restricted_snapshot,
                runtime_import_provenance=provenance,
                entrypoint_module_name="runtime",
                runtime_manifest_path="/fixture/runtime/plugin.json",
            )

    def test_contribution_materializer_keeps_workers_private_without_tuple_growth(self) -> None:
        context, activated, snapshot, _provider_facets, provenance = worker_fixture()
        context.declare_provider_contract(
            provider_id=PROVIDER_ID,
            steward_plugin_id=RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=RELEVANCE_QUERY_CONTRACT_ID,
            contract_digest=RELEVANCE_QUERY_CONTRACT_DIGEST,
        )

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

        self.assertEqual(len(loaded), 16)
        self.assertIs(loaded[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(len(loaded[0].relevance_projection_worker_runtime_facets), 2)
        self.assertEqual(len(loaded[3]), 1)
        self.assertIsNot(
            loaded[0].relevance_projection_worker_runtime_facets[0].invoke,
            loaded[3][0].handler,
        )


class RelevanceProjectionWorkerPublicationTests(unittest.TestCase):
    def test_publication_requires_load_and_provider_facet_object_custody(self) -> None:
        context, activated, snapshot, provider_facets, provenance = worker_fixture()
        worker_facets = materialize_relevance_projection_worker_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_projection_worker_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_projection_worker_runtime_facets=worker_facets,
        )
        contribution = RuntimeContribution(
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
            relevance_projection_worker_runtime_facets=worker_facets,
        )
        self.assertEqual(
            relevance_projection_worker_runtime_facet_validation_failures_for((contribution,)),
            {},
        )

        escaped = RuntimeContribution(
            **{
                **contribution.__dict__,
                "plugin_result": PluginRuntimeLoadResult(
                    plugin_id=PLUGIN_ID,
                    state=PluginRuntimeLoadState.LOADED,
                    detail="runtime loaded",
                    _relevance_provider_runtime_facets=provider_facets,
                ),
            }
        )
        self.assertIn(
            PLUGIN_ID,
            relevance_projection_worker_runtime_facet_validation_failures_for((escaped,)),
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
            relevance_projection_worker_runtime_facets=worker_facets,
        )
        self.assertEqual(loading.provider_handler_count, 1)
        self.assertIs(
            loading.relevance_projection_worker_runtime_facets[0],
            result.relevance_projection_worker_runtime_facets[0],
        )

    def test_publication_rejects_duplicate_facet_in_place_of_an_exact_route(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="plugin_local_provider",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="authority_query",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
        )
        context.declare_relevance_host_projection_worker(
            provider_id=PROVIDER_ID,
            handler=host_projection_worker,
        )
        activated, snapshot, _artifact = activated_fixture(
            runtime_paths=("runtime.py", "worker.py"),
            provider_paths=("runtime.py", "worker.py"),
        )
        provenance = worker_provenance()
        provider_facets = provider_runtime_facets(
            context,
            activated=activated,
            snapshot=snapshot,
            provenance=provenance,
        )
        workers = materialize_relevance_projection_worker_runtime_facets(
            activated,
            provider_facets=provider_facets,
            declarations=context.relevance_projection_worker_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
            entrypoint_module_name="runtime",
            runtime_manifest_path="/fixture/runtime/plugin.json",
        )
        duplicated = (workers[0], workers[0])
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=provider_facets,
            _relevance_projection_worker_runtime_facets=duplicated,
        )
        contribution = RuntimeContribution(
            plugin_result=result,
            active_plugin=ActivePluginDescriptor(PLUGIN_ID),
            provider_descriptors=context.provider_descriptors,
            provider_handlers=context.provider_handlers,
            model_inference_authorities=(),
            model_inference_downstream_requirements=(),
            app_lifecycle_hook_descriptors=(),
            app_lifecycle_hook_handlers=(),
            relevance_provider_runtime_facets=provider_facets,
            relevance_projection_worker_runtime_facets=duplicated,
        )

        failures = relevance_projection_worker_runtime_facet_validation_failures_for(
            (contribution,)
        )
        self.assertIn(PLUGIN_ID, failures)
        self.assertIn("exactly cover", failures[PLUGIN_ID])


def worker_fixture():
    context = runtime_context()
    declare_host_local_support(context)
    declare_plugin_local_support(context)
    context.declare_relevance_host_projection_worker(
        provider_id=PROVIDER_ID,
        handler=host_projection_worker,
    )
    context.declare_relevance_plugin_local_projection_worker(
        provider_id=PROVIDER_ID,
        handler=plugin_local_projection_worker,
    )
    context.declare_relevance_host_projection_planner(
        provider_id=PROVIDER_ID,
        handler=host_projection_planner,
    )
    context.declare_relevance_authority_local_readiness(
        provider_id=PROVIDER_ID,
        corpus_id="fixture.relevance.records",
        handler=authority_local_readiness,
    )
    activated, snapshot, _artifact = activated_fixture(
        runtime_paths=("runtime.py", "worker.py"),
        provider_paths=("runtime.py", "worker.py"),
    )
    provenance = worker_provenance()
    facets = provider_runtime_facets(
        context,
        activated=activated,
        snapshot=snapshot,
        provenance=provenance,
    )
    return context, activated, snapshot, facets, provenance


def declare_plugin_local_support(context) -> None:
    context.declare_relevance_provider_runtime(
        provider_id=PROVIDER_ID,
        authority_kind="plugin_local_provider",
        provider_class="local_runtime",
        route_kind="authority_local_provider",
        query_mode="authority_query",
        connection_type_id=None,
        destination_id=PROVIDER_ID,
        data_egress_class="local_process",
    )


def worker_provenance() -> RuntimeArtifactImportProvenance:
    return RuntimeArtifactImportProvenance(
        code_objects=(
            relevance_handler.__code__,
            host_projection_worker.__code__,
            plugin_local_projection_worker.__code__,
            authority_local_readiness.__code__,
            host_projection_planner.__code__,
        ),
        code_artifact_paths=(
            (relevance_handler.__code__, "runtime.py"),
            (host_projection_worker.__code__, "worker.py"),
            (plugin_local_projection_worker.__code__, "worker.py"),
            (authority_local_readiness.__code__, "worker.py"),
            (host_projection_planner.__code__, "worker.py"),
        ),
    )


def provider_runtime_facets(
    context,
    *,
    activated,
    snapshot,
    provenance: RuntimeArtifactImportProvenance,
):
    return materialize_relevance_provider_runtime_facets(
        activated,
        providers=context.provider_descriptors,
        handlers=context.provider_handlers,
        sidecars=(contract_sidecar(),),
        declarations=context.relevance_provider_runtime_declarations,
        runtime_artifact_snapshot=snapshot,
        runtime_import_provenance=provenance,
    )


def core_relevance_source_record() -> SourcePluginRecord:
    source_root = REPOSITORY_ROOT / "plugins"
    return next(
        record
        for record in discover_source_plugins((source_root,)).records
        if record.manifest.id == RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
    )


if __name__ == "__main__":
    unittest.main()
