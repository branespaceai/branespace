from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugin_runtime_artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugin_runtime_snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.services.plugin_runtime.contribution_publication import (
    RuntimeContribution,
    relevance_provider_runtime_facet_validation_failures_for,
)
from branespace.app.services.plugin_runtime.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
)
from branespace.app.services.plugin_runtime.registration import RuntimeRegistrationContext
from branespace.app.services.plugin_runtime.relevance_provider_facets import (
    MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS,
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeDeclaration,
    RelevanceProviderRuntimeFacet,
    RelevanceProviderRuntimeFacetValidationError,
    materialize_relevance_provider_runtime_facets,
    typed_relevance_provider_runtime_declarations_from_context,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    derive_provider_runtime_artifact_digest,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_PROVIDER_CLASSES,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.plugins.activated_contracts import ActivatedPluginManifest

PLUGIN_ID = "ai.branespace.fixture.relevance"
PROVIDER_ID = "ai.branespace.fixture.relevance.provider"
VECTOR_SPACE_DIGEST = "sha256:" + "a" * 64
OTHER_VECTOR_SPACE_DIGEST = "sha256:" + "d" * 64
MANIFEST_DIGEST = "sha256:" + "b" * 64
RUNTIME_REVISION = "sha256:" + "c" * 64


def relevance_handler(request: object, context: object) -> None:
    del request, context


class RelevanceProviderRouteSupportTests(unittest.TestCase):
    def test_route_support_is_one_closed_non_cartesian_tuple(self) -> None:
        support = RelevanceProviderRouteSupport(
            authority_kind="external_provider",
            provider_class="cloud_api",
            route_kind="authority_local_provider",
            query_mode="authority_query",
            connection_type_id="fixture.relevance",
            destination_id=PROVIDER_ID,
            data_egress_class="external_provider",
        )

        self.assertEqual(support.route_kind.value, "authority_local_provider")
        self.assertEqual(support.query_mode.value, "authority_query")
        self.assertEqual(support.provider_class, "cloud_api")
        self.assertEqual(support.connection_type_id, "fixture.relevance")
        self.assertEqual(support.host_vector_space_digests, ())

    def test_host_local_support_requires_local_process_vector_and_no_connection(self) -> None:
        invalid_values = (
            {"connection_type_id": "fixture.relevance"},
            {"data_egress_class": "local_network"},
            {"host_vector_space_digests": ()},
            {"authority_kind": "external_provider"},
        )
        base = {
            "authority_kind": "core_local",
            "provider_class": "local_runtime",
            "route_kind": "host_local_projection",
            "query_mode": "host_vector",
            "connection_type_id": None,
            "destination_id": PROVIDER_ID,
            "data_egress_class": "local_process",
            "host_vector_space_digests": (VECTOR_SPACE_DIGEST,),
        }
        for updates in invalid_values:
            with (
                self.subTest(updates=updates),
                self.assertRaises(RelevanceProviderRuntimeFacetValidationError),
            ):
                RelevanceProviderRouteSupport(**(base | updates))

        authority_query = RelevanceProviderRouteSupport(
            **(
                base
                | {
                    "query_mode": "authority_query",
                    "host_vector_space_digests": (),
                }
            )
        )
        self.assertEqual(authority_query.query_mode.value, "authority_query")

    def test_authority_local_support_requires_connection_and_non_none_egress(self) -> None:
        base = {
            "authority_kind": "external_provider",
            "provider_class": "cloud_api",
            "route_kind": "authority_local_provider",
            "query_mode": "authority_query",
            "connection_type_id": "fixture.relevance",
            "destination_id": PROVIDER_ID,
            "data_egress_class": "external_provider",
        }
        for updates in (
            {"connection_type_id": None},
            {"data_egress_class": "none"},
            {"data_egress_class": "local_process"},
        ):
            with (
                self.subTest(updates=updates),
                self.assertRaises(RelevanceProviderRuntimeFacetValidationError),
            ):
                RelevanceProviderRouteSupport(**(base | updates))

    def test_plugin_local_authority_local_route_is_connectionless_local_process(self) -> None:
        base = {
            "authority_kind": "plugin_local_provider",
            "provider_class": "local_runtime",
            "route_kind": "authority_local_provider",
            "query_mode": "authority_query",
            "connection_type_id": None,
            "destination_id": PROVIDER_ID,
            "data_egress_class": "local_process",
        }
        authority_local = RelevanceProviderRouteSupport(**base)
        self.assertEqual(authority_local.authority_kind, "plugin_local_provider")
        self.assertIsNone(authority_local.connection_type_id)
        with self.assertRaisesRegex(
            RelevanceProviderRuntimeFacetValidationError,
            "cannot carry a connection type",
        ):
            RelevanceProviderRouteSupport(
                **(base | {"connection_type_id": "fixture.relevance"})
            )

        host_local = RelevanceProviderRouteSupport(
            **(
                base
                | {
                    "route_kind": "host_local_projection",
                    "query_mode": "host_vector",
                    "host_vector_space_digests": (VECTOR_SPACE_DIGEST,),
                }
            )
        )
        self.assertEqual(host_local.authority_kind, "plugin_local_provider")

    def test_host_and_plugin_local_supports_require_local_runtime_class(self) -> None:
        non_local_classes = MODEL_INFER_PROVIDER_CLASSES - {"local_runtime"}
        for authority_kind in ("core_local", "plugin_local_provider"):
            for provider_class in sorted(non_local_classes):
                with (
                    self.subTest(
                        authority_kind=authority_kind,
                        provider_class=provider_class,
                    ),
                    self.assertRaisesRegex(
                        RelevanceProviderRuntimeFacetValidationError,
                        "require local_runtime class",
                    ),
                ):
                    RelevanceProviderRouteSupport(
                        authority_kind=authority_kind,
                        provider_class=provider_class,
                        route_kind="host_local_projection",
                        query_mode="host_vector",
                        connection_type_id=None,
                        destination_id=PROVIDER_ID,
                        data_egress_class="local_process",
                        host_vector_space_digests=(VECTOR_SPACE_DIGEST,),
                    )

    def test_external_support_rejects_provider_class_outside_model_vocabulary(self) -> None:
        unsupported_provider_class = "fixture_unknown"
        self.assertNotIn(unsupported_provider_class, MODEL_INFER_PROVIDER_CLASSES)

        with self.assertRaisesRegex(
            RelevanceProviderRuntimeFacetValidationError,
            "provider class is unsupported",
        ):
            RelevanceProviderRouteSupport(
                authority_kind="external_provider",
                provider_class=unsupported_provider_class,
                route_kind="authority_local_provider",
                query_mode="authority_query",
                connection_type_id="fixture.relevance",
                destination_id=PROVIDER_ID,
                data_egress_class="external_provider",
            )


class RelevanceProviderRuntimeRegistrationTests(unittest.TestCase):
    def test_registration_accepts_multiple_exact_supports_and_rejects_duplicate(self) -> None:
        context = runtime_context()
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="core_local",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="host_vector",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
            host_vector_space_digests=(VECTOR_SPACE_DIGEST,),
        )
        context.declare_relevance_provider_runtime(
            provider_id=PROVIDER_ID,
            authority_kind="plugin_local_provider",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="host_vector",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
            host_vector_space_digests=(VECTOR_SPACE_DIGEST,),
        )

        self.assertEqual(len(context.relevance_provider_runtime_declarations), 2)
        with self.assertRaisesRegex(CapabilityRegistrationError, "already registered"):
            context.declare_relevance_provider_runtime(
                provider_id=PROVIDER_ID,
                authority_kind="plugin_local_provider",
                provider_class="local_runtime",
                route_kind="host_local_projection",
                query_mode="host_vector",
                connection_type_id=None,
                destination_id=PROVIDER_ID,
                data_egress_class="local_process",
                host_vector_space_digests=(VECTOR_SPACE_DIGEST,),
            )

    def test_typed_extraction_rejects_post_registration_support_mutation(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        declaration = context.relevance_provider_runtime_declarations[0]
        object.__setattr__(declaration.support, "authority_kind", "external_provider")

        declarations, error = typed_relevance_provider_runtime_declarations_from_context(context)

        self.assertEqual(declarations, ())
        self.assertEqual(error, "relevance provider runtime declarations are malformed")

    def test_registration_rejects_overlapping_host_vector_supports(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)

        with self.assertRaisesRegex(CapabilityRegistrationError, "must not overlap"):
            context.declare_relevance_provider_runtime(
                provider_id=PROVIDER_ID,
                authority_kind="core_local",
                provider_class="local_runtime",
                route_kind="host_local_projection",
                query_mode="host_vector",
                connection_type_id=None,
                destination_id=PROVIDER_ID,
                data_egress_class="local_process",
                host_vector_space_digests=(
                    VECTOR_SPACE_DIGEST,
                    OTHER_VECTOR_SPACE_DIGEST,
                ),
            )

    def test_registration_accepts_exact_per_provider_bound_and_rejects_overflow(self) -> None:
        context = runtime_context()
        for index in range(MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS):
            declare_host_local_support(
                context,
                vector_space_digest=vector_space_digest(index),
            )

        self.assertEqual(
            len(context.relevance_provider_runtime_declarations),
            MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS,
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "per-provider bound"):
            declare_host_local_support(
                context,
                vector_space_digest=vector_space_digest(MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS),
            )

    def test_typed_extraction_rejects_forged_per_provider_overflow(self) -> None:
        context = runtime_context()
        forged_declarations = tuple(
            host_local_declaration(index)
            for index in range(MAX_RELEVANCE_PROVIDER_ROUTE_SUPPORTS + 1)
        )

        class ForgedRegistrationContext:
            plugin_id = context.plugin_id
            provider_descriptors = context.provider_descriptors
            relevance_provider_runtime_declarations = forged_declarations

        declarations, error = typed_relevance_provider_runtime_declarations_from_context(
            ForgedRegistrationContext()
        )

        self.assertEqual(declarations, ())
        self.assertIsNotNone(error)
        self.assertIn("per-provider bound", error)


class RelevanceProviderRuntimeMaterializationTests(unittest.TestCase):
    def test_materializer_rejects_forged_overlapping_host_vector_supports(self) -> None:
        activated, snapshot, artifact = activated_fixture()
        context = runtime_context()
        declare_host_local_support(context)
        overlapping = RelevanceProviderRuntimeDeclaration(
            provider_id=PROVIDER_ID,
            support=RelevanceProviderRouteSupport(
                authority_kind="core_local",
                provider_class="local_runtime",
                route_kind="host_local_projection",
                query_mode="host_vector",
                connection_type_id=None,
                destination_id=PROVIDER_ID,
                data_egress_class="local_process",
                host_vector_space_digests=(
                    VECTOR_SPACE_DIGEST,
                    OTHER_VECTOR_SPACE_DIGEST,
                ),
            ),
        )

        with self.assertRaisesRegex(
            RelevanceProviderRuntimeFacetValidationError,
            "must not overlap",
        ):
            materialize_relevance_provider_runtime_facets(
                activated,
                providers=context.provider_descriptors,
                handlers=context.provider_handlers,
                sidecars=(contract_sidecar(),),
                declarations=(
                    context.relevance_provider_runtime_declarations[0],
                    overlapping,
                ),
                runtime_artifact_snapshot=snapshot,
                runtime_import_provenance=RuntimeArtifactImportProvenance(
                    code_objects=(relevance_handler.__code__,),
                    code_artifact_paths=((relevance_handler.__code__, artifact.path),),
                ),
            )

    def test_materializer_seals_exact_provider_artifact_contract_and_supports(self) -> None:
        activated, snapshot, artifact = activated_fixture()
        context = runtime_context()
        declare_host_local_support(context)
        sidecar = contract_sidecar()
        provenance = RuntimeArtifactImportProvenance(
            code_objects=(relevance_handler.__code__,),
            code_artifact_paths=((relevance_handler.__code__, artifact.path),),
        )

        facets = materialize_relevance_provider_runtime_facets(
            activated,
            providers=context.provider_descriptors,
            handlers=context.provider_handlers,
            sidecars=(sidecar,),
            declarations=context.relevance_provider_runtime_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=provenance,
        )

        self.assertEqual(len(facets), 1)
        facet = facets[0]
        self.assertIs(facet.provider, context.provider_descriptors[0])
        self.assertIs(facet.contract_sidecar, sidecar)
        self.assertEqual(facet.provider_plugin_version, "0.1.0")
        self.assertEqual(facet.artifact_paths, (artifact.path,))
        self.assertEqual(
            facet.provider_artifact_digest,
            derive_provider_runtime_artifact_digest(
                plugin_id=PLUGIN_ID,
                provider_id=PROVIDER_ID,
                capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                artifacts=(artifact,),
            ),
        )
        self.assertEqual(facet.route_supports[0].host_vector_space_digests, (VECTOR_SPACE_DIGEST,))

        with self.assertRaisesRegex(TypeError, "host materializer"):
            RelevanceProviderRuntimeFacet(
                provider=context.provider_descriptors[0],
                provider_plugin_version="0.1.0",
                activated_manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=RUNTIME_REVISION,
                provider_artifact_digest=RUNTIME_REVISION,
                artifact_paths=(artifact.path,),
                contract_sidecar=sidecar,
                route_supports=facet.route_supports,
                _guard=object(),
            )

    def test_materializer_rejects_handler_outside_provider_subset(self) -> None:
        activated, snapshot, _artifact = activated_fixture(
            runtime_paths=("other.py", "runtime.py"),
            provider_paths=("other.py",),
        )
        context = runtime_context()
        declare_host_local_support(context)
        provenance = RuntimeArtifactImportProvenance(
            code_objects=(relevance_handler.__code__,),
            code_artifact_paths=((relevance_handler.__code__, "runtime.py"),),
        )

        with self.assertRaisesRegex(
            RelevanceProviderRuntimeFacetValidationError,
            "declared runtime artifact subset",
        ):
            materialize_relevance_provider_runtime_facets(
                activated,
                providers=context.provider_descriptors,
                handlers=context.provider_handlers,
                sidecars=(contract_sidecar(),),
                declarations=context.relevance_provider_runtime_declarations,
                runtime_artifact_snapshot=snapshot,
                runtime_import_provenance=provenance,
            )

    def test_manifest_provider_subset_cannot_exist_without_runtime_provider(self) -> None:
        activated, snapshot, _artifact = activated_fixture()

        with self.assertRaisesRegex(
            RelevanceProviderRuntimeFacetValidationError,
            "must exactly cover",
        ):
            materialize_relevance_provider_runtime_facets(
                activated,
                providers=(),
                handlers=(),
                sidecars=(),
                declarations=(),
                runtime_artifact_snapshot=snapshot,
                runtime_import_provenance=RuntimeArtifactImportProvenance(code_objects=()),
            )

    def test_materializer_rejects_noncanonical_provider_plugin_version(self) -> None:
        activated, snapshot, artifact = activated_fixture()
        context = runtime_context()
        declare_host_local_support(context)

        with self.assertRaisesRegex(
            RelevanceProviderRuntimeFacetValidationError,
            "plugin version is invalid",
        ):
            materialize_relevance_provider_runtime_facets(
                replace(activated, version="v1"),
                providers=context.provider_descriptors,
                handlers=context.provider_handlers,
                sidecars=(contract_sidecar(),),
                declarations=context.relevance_provider_runtime_declarations,
                runtime_artifact_snapshot=snapshot,
                runtime_import_provenance=RuntimeArtifactImportProvenance(
                    code_objects=(relevance_handler.__code__,),
                    code_artifact_paths=((relevance_handler.__code__, artifact.path),),
                ),
            )

    def test_publication_requires_same_facet_in_load_result_custody(self) -> None:
        activated, snapshot, artifact = activated_fixture()
        context = runtime_context()
        declare_host_local_support(context)
        sidecar = contract_sidecar()
        facet = materialize_relevance_provider_runtime_facets(
            activated,
            providers=context.provider_descriptors,
            handlers=context.provider_handlers,
            sidecars=(sidecar,),
            declarations=context.relevance_provider_runtime_declarations,
            runtime_artifact_snapshot=snapshot,
            runtime_import_provenance=RuntimeArtifactImportProvenance(
                code_objects=(relevance_handler.__code__,),
                code_artifact_paths=((relevance_handler.__code__, artifact.path),),
            ),
        )[0]
        result = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            _relevance_provider_runtime_facets=(facet,),
        )
        contribution = RuntimeContribution(
            plugin_result=result,
            active_plugin=ActivePluginDescriptor(PLUGIN_ID),
            provider_descriptors=context.provider_descriptors,
            provider_handlers=context.provider_handlers,
            provider_contract_sidecars=(sidecar,),
            model_inference_authorities=(),
            model_inference_downstream_requirements=(),
            app_lifecycle_hook_descriptors=(),
            app_lifecycle_hook_handlers=(),
            relevance_provider_runtime_facets=(facet,),
        )

        self.assertEqual(
            relevance_provider_runtime_facet_validation_failures_for((contribution,)),
            {},
        )
        escaped = RuntimeContribution(
            **{
                **contribution.__dict__,
                "plugin_result": PluginRuntimeLoadResult(
                    plugin_id=PLUGIN_ID,
                    state=PluginRuntimeLoadState.LOADED,
                    detail="runtime loaded",
                ),
            }
        )
        self.assertIn(
            PLUGIN_ID,
            relevance_provider_runtime_facet_validation_failures_for((escaped,)),
        )


def runtime_context() -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        risk_class="high",
        handler=relevance_handler,
    )
    return context


def declare_host_local_support(
    context: RuntimeRegistrationContext,
    *,
    vector_space_digest: str = VECTOR_SPACE_DIGEST,
) -> None:
    context.declare_relevance_provider_runtime(
        provider_id=PROVIDER_ID,
        authority_kind="core_local",
        provider_class="local_runtime",
        route_kind="host_local_projection",
        query_mode="host_vector",
        connection_type_id=None,
        destination_id=PROVIDER_ID,
        data_egress_class="local_process",
        host_vector_space_digests=(vector_space_digest,),
    )


def host_local_declaration(index: int) -> RelevanceProviderRuntimeDeclaration:
    return RelevanceProviderRuntimeDeclaration(
        provider_id=PROVIDER_ID,
        support=RelevanceProviderRouteSupport(
            authority_kind="core_local",
            provider_class="local_runtime",
            route_kind="host_local_projection",
            query_mode="host_vector",
            connection_type_id=None,
            destination_id=PROVIDER_ID,
            data_egress_class="local_process",
            host_vector_space_digests=(vector_space_digest(index),),
        ),
    )


def vector_space_digest(index: int) -> str:
    return f"sha256:{index:064x}"


def activated_fixture(
    *,
    runtime_paths: tuple[str, ...] = ("runtime.py",),
    provider_paths: tuple[str, ...] = ("runtime.py",),
) -> tuple[ActivatedPluginManifest, PluginRuntimeArtifactSnapshot, RuntimeArtifactFile]:
    contents = tuple((path, f"# {path}\n".encode()) for path in sorted(runtime_paths))
    artifacts = tuple(runtime_artifact(path, content) for path, content in contents)
    manifest = PluginManifest.from_mapping(
        {
            "id": PLUGIN_ID,
            "name": "Relevance fixture",
            "version": "0.1.0",
            "type": "provider",
            "entrypoints": {"python": "runtime:register"},
            "capabilities": {
                "provides": [
                    {
                        "name": RELEVANCE_QUERY_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": (
                                    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
                                ),
                                "contract_id": RELEVANCE_QUERY_CONTRACT_ID,
                                "contract_digest": RELEVANCE_QUERY_CONTRACT_DIGEST,
                            }
                        ],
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
            "runtime_artifacts": list(runtime_paths),
            "provider_runtime_artifacts": [
                {
                    "provider_id": PROVIDER_ID,
                    "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
                    "artifact_paths": list(provider_paths),
                }
            ],
        }
    )
    activated = ActivatedPluginManifest(
        plugin_id=PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest=MANIFEST_DIGEST,
        manifest=manifest,
        runtime_artifact_revision=RUNTIME_REVISION,
    )
    snapshot = PluginRuntimeArtifactSnapshot(
        plugin_id=PLUGIN_ID,
        runtime_artifact_revision=RUNTIME_REVISION,
        root_path=Path("/fixture/runtime"),
        artifacts=artifacts,
        contents=contents,
    )
    artifact_by_path = {artifact.path: artifact for artifact in artifacts}
    return activated, snapshot, artifact_by_path[provider_paths[0]]


def runtime_artifact(path: str, content: bytes) -> RuntimeArtifactFile:
    return RuntimeArtifactFile(
        path=path,
        executable=False,
        size_bytes=len(content),
        content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
    )


def contract_sidecar() -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=RUNTIME_REVISION,
        steward_plugin_id=RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=RELEVANCE_QUERY_CONTRACT_ID,
        contract_digest=RELEVANCE_QUERY_CONTRACT_DIGEST,
    )


if __name__ == "__main__":
    unittest.main()
