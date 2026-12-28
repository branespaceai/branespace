from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.services.extensions.runtime.facets.relevance_provider_facets import (
    RelevanceProviderRouteSupport,
    RelevanceProviderRuntimeDeclaration,
    RelevanceProviderRuntimeFacetValidationError,
    materialize_relevance_provider_runtime_facets,
    typed_relevance_provider_runtime_declarations_from_context,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ProviderContractSidecarResult,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_CONTRACT_DIGEST,
    RELEVANCE_QUERY_CONTRACT_ID,
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

PLUGIN_ID = "ai.branespace.fixture.relevance"
PROVIDER_ID = "ai.branespace.fixture.relevance.provider"
VECTOR_SPACE_DIGEST = "sha256:" + "a" * 64
OTHER_VECTOR_SPACE_DIGEST = "sha256:" + "d" * 64
MANIFEST_DIGEST = "sha256:" + "b" * 64
RUNTIME_REVISION = "sha256:" + "c" * 64


def relevance_handler(request: object, context: object) -> None:
    del request, context


class RelevanceProviderRouteSupportTests(unittest.TestCase):
    def test_authority_local_support_requires_connection_and_non_none_egress(self) -> None:
        base = external_query_route()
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


class RelevanceProviderRuntimeRegistrationTests(unittest.TestCase):
    def test_registration_accepts_multiple_exact_supports_and_rejects_duplicate(self) -> None:
        context = runtime_context()
        declare_host_local_support(context)
        declare_host_local_support(context, authority_kind="plugin_local_provider")

        self.assertEqual(len(context.relevance_provider_runtime_declarations), 2)
        with self.assertRaisesRegex(CapabilityRegistrationError, "already registered"):
            declare_host_local_support(context, authority_kind="plugin_local_provider")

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
                **_host_vector_route(digests=(VECTOR_SPACE_DIGEST, OTHER_VECTOR_SPACE_DIGEST)),
            )


class RelevanceProviderRuntimeMaterializationTests(unittest.TestCase):
    def test_materializer_rejects_forged_overlapping_host_vector_supports(self) -> None:
        activated, snapshot, artifact = activated_fixture()
        context = runtime_context()
        declare_host_local_support(context)
        overlapping = RelevanceProviderRuntimeDeclaration(
            provider_id=PROVIDER_ID,
            support=RelevanceProviderRouteSupport(
                **_host_vector_route(digests=(VECTOR_SPACE_DIGEST, OTHER_VECTOR_SPACE_DIGEST))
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
                runtime_import_provenance=_provider_provenance(artifact.path),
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


def _host_vector_route(
    *, authority_kind="core_local", provider_class="local_runtime", digests=(VECTOR_SPACE_DIGEST,)
):
    return {
        "authority_kind": authority_kind,
        "provider_class": provider_class,
        "route_kind": "host_local_projection",
        "query_mode": "host_vector",
        "connection_type_id": None,
        "destination_id": PROVIDER_ID,
        "data_egress_class": "local_process",
        "host_vector_space_digests": digests,
    }


def external_query_route(*, provider_class="cloud_api"):
    return {
        "authority_kind": "external_provider",
        "provider_class": provider_class,
        "route_kind": "authority_local_provider",
        "query_mode": "authority_query",
        "connection_type_id": "fixture.relevance",
        "destination_id": PROVIDER_ID,
        "data_egress_class": "external_provider",
    }


def declare_host_local_support(
    context: RuntimeRegistrationContext,
    *,
    authority_kind: str = "core_local",
    vector_space_digest: str = VECTOR_SPACE_DIGEST,
) -> None:
    context.declare_relevance_provider_runtime(
        provider_id=PROVIDER_ID,
        **_host_vector_route(authority_kind=authority_kind, digests=(vector_space_digest,)),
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
                                "steward_plugin_id": (RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID),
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


def _provider_provenance(path: str) -> RuntimeArtifactImportProvenance:
    return RuntimeArtifactImportProvenance(
        code_objects=(relevance_handler.__code__,),
        code_artifact_paths=((relevance_handler.__code__, path),),
    )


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
