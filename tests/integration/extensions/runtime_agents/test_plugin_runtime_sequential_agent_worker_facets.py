from __future__ import annotations

import copy
import pickle
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerFacetValidationError,
    materialize_agent_run_sequential_worker_facets,
    typed_agent_run_sequential_worker_declarations_from_context,
)
from branespace.app.services.extensions.runtime.loading import (
    queries,
    runtime_loading,
)
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_CAPABILITY_NAME
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import RuntimeArtifactFile
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

PLUGIN_ID = "ai.example.agent"
PROVIDER_ID = "ai.example.agent.sequential"
PROFILE = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE
MANIFEST_DIGEST = "sha256:" + "a" * 64
ARTIFACT_REVISION = "sha256:" + "b" * 64
REQUIREMENT_DIGEST = "sha256:5e8632ada70a37e51e0fcddaa35fa7674b4f329f25ad332163de9a3c8ed110f1"


def forbidden_parent_handler(request: object, context: object) -> object:
    raise AssertionError("dynamic agent handler must never run in the parent")


class SequentialAgentWorkerRegistrationTests(unittest.TestCase):
    def test_combined_declaration_is_handlerless_closed_and_exactly_once(self) -> None:
        context = sequential_context()

        declare_worker(context)

        self.assertEqual(context.provider_handlers, ())
        self.assertEqual(len(context.agent_run_sequential_worker_declarations), 1)
        declaration = context.agent_run_sequential_worker_declarations[0]
        self.assertEqual(
            dict(declaration.payload),
            {
                "schema_id": AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
                "schema_version": 1,
                "provider_id": PROVIDER_ID,
                "provider_plugin_id": PLUGIN_ID,
                "execution_profile": PROFILE,
                "staged_module_name": "sequential",
                "handler_name": "handle",
            },
        )
        with self.assertRaisesRegex(CapabilityRegistrationError, "already declared"):
            declare_worker(context)

    def test_same_provider_can_declare_distinct_sequential_profiles(self) -> None:
        context = sequential_context()

        declare_worker(context)
        context.declare_agent_run_worker_handler(
            provider_id=PROVIDER_ID,
            execution_profile=(AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE),
            staged_module_name="sequential",
            handler_name="handle",
        )

        declarations, error = typed_agent_run_sequential_worker_declarations_from_context(
            context,
            providers=context.provider_descriptors,
            handlers=context.provider_handlers,
        )

        self.assertIsNone(error)
        self.assertEqual(
            tuple(declaration.execution_profile for declaration in declarations),
            (
                PROFILE,
                AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
            ),
        )

    def test_registration_rejects_in_process_wrong_provider_risk_profile_and_names(self) -> None:
        in_process = sequential_context(handler=forbidden_parent_handler)
        with self.assertRaisesRegex(CapabilityRegistrationError, "in-process handler"):
            declare_worker(in_process)

        low_risk = sequential_context(risk_class=RiskClass.MEDIUM)
        with self.assertRaisesRegex(CapabilityRegistrationError, "risk class must be high"):
            declare_worker(low_risk)

        missing = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
        with self.assertRaisesRegex(CapabilityRegistrationError, "not registered exactly once"):
            declare_worker(missing)

        for profile, module_name, handler_name in (
            ("agent.run.unsupported.v1", "sequential", "handle"),
            (PROFILE, "../sequential", "handle"),
            (PROFILE, "sequential", "handle.value"),
        ):
            with self.subTest(profile=profile, module=module_name, handler=handler_name):
                context = sequential_context()
                with self.assertRaises(CapabilityRegistrationError):
                    context.declare_agent_run_worker_handler(
                        provider_id=PROVIDER_ID,
                        execution_profile=profile,
                        staged_module_name=module_name,
                        handler_name=handler_name,
                    )


class SequentialAgentWorkerFacetTests(unittest.TestCase):
    def test_launch_recipe_is_runtime_owned_and_carries_only_closed_identity(self) -> None:
        self.assertEqual(
            AgentRunSequentialWorkerLaunchRecipe.__module__,
            "branespace.app.runtime.agent_worker.recipe",
        )
        recipe = materialized_facet().worker_launch_recipe
        self.assertEqual(
            recipe.contract_sidecar_identity,
            (
                "ai.branespace.core.agent_runtime",
                PROFILE,
                "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6",
            ),
        )
        for forbidden in ("handler", "request", "settings", "plan", "callback"):
            self.assertFalse(hasattr(recipe, forbidden))

    def test_facet_materializes_without_importing_or_retaining_the_handler(self) -> None:
        context = sequential_context()
        declare_worker(context)
        facet = materialize_agent_run_sequential_worker_facets(
            activated_agent_plugin(),
            providers=context.provider_descriptors,
            declarations=context.agent_run_sequential_worker_declarations,
            runtime_artifact_snapshot=agent_artifact_snapshot(),
            runtime_import_provenance=RuntimeArtifactImportProvenance(
                code_objects=(),
                module_names=("runtime",),
            ),
        )[0]

        self.assertEqual(facet.provider_id, PROVIDER_ID)
        self.assertEqual(facet.runtime_requirement.digest, REQUIREMENT_DIGEST)
        self.assertEqual(
            facet.worker_launch_recipe.runtime_artifact_snapshot_identity,
            (PLUGIN_ID, ARTIFACT_REVISION, ("runtime.py", "sequential.py")),
        )
        self.assertEqual(facet.worker_launch_recipe.staged_module_name, "sequential")
        self.assertEqual(facet.worker_launch_recipe.handler_name, "handle")
        self.assertFalse(hasattr(facet, "handler"))
        self.assertFalse(hasattr(facet.worker_launch_recipe, "handler"))
        self.assertNotIn("sequential.py", repr(facet))
        self.assertNotIn("handle", repr(facet))
        for value in (facet, facet.worker_launch_recipe):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(TypeError):
                    pickle.dumps(value)
                with self.assertRaises(TypeError):
                    copy.copy(value)
                with self.assertRaises(TypeError):
                    copy.deepcopy(value)

    def test_missing_snapshot_module_or_parent_import_fails_closed(self) -> None:
        context = sequential_context()
        declare_worker(context)
        common = {
            "providers": context.provider_descriptors,
            "declarations": context.agent_run_sequential_worker_declarations,
            "runtime_import_provenance": RuntimeArtifactImportProvenance(
                code_objects=(),
                module_names=("runtime",),
            ),
        }
        with self.assertRaisesRegex(
            AgentRunSequentialWorkerFacetValidationError,
            "exact runtime artifact snapshot",
        ):
            materialize_agent_run_sequential_worker_facets(
                activated_agent_plugin(),
                runtime_artifact_snapshot=None,
                **common,
            )

        missing_module_snapshot = agent_artifact_snapshot(
            runtime_artifacts=("runtime.py",),
        )
        with self.assertRaisesRegex(
            AgentRunSequentialWorkerFacetValidationError,
            "module is absent",
        ):
            materialize_agent_run_sequential_worker_facets(
                activated_agent_plugin(runtime_artifacts=("runtime.py",)),
                runtime_artifact_snapshot=missing_module_snapshot,
                **common,
            )

        with self.assertRaisesRegex(
            AgentRunSequentialWorkerFacetValidationError,
            "imported in the parent",
        ):
            materialize_agent_run_sequential_worker_facets(
                activated_agent_plugin(),
                providers=context.provider_descriptors,
                declarations=context.agent_run_sequential_worker_declarations,
                runtime_artifact_snapshot=agent_artifact_snapshot(),
                runtime_import_provenance=RuntimeArtifactImportProvenance(
                    code_objects=(),
                    module_names=("runtime", "sequential"),
                ),
            )

    def test_loader_and_publication_keep_dynamic_handler_out_of_generic_lane(self) -> None:
        activated = activated_agent_plugin()
        snapshot = agent_artifact_snapshot()

        def register(
            entrypoint: str,
            *,
            manifest_path: str,
            context: RuntimeRegistrationContext,
            runtime_artifact_snapshot: object | None = None,
        ) -> RuntimeArtifactImportProvenance:
            del entrypoint, manifest_path, runtime_artifact_snapshot
            context.provide_capability(
                provider_id=PROVIDER_ID,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
            )
            declare_worker(context)
            return RuntimeArtifactImportProvenance(
                code_objects=(),
                module_names=("runtime",),
            )

        with (
            patch.object(
                runtime_loading,
                "snapshot_plugin_runtime_artifact_stage",
                return_value=snapshot,
            ),
            patch.object(
                runtime_loading,
                "verify_plugin_runtime_artifact_stage",
                return_value=snapshot,
            ),
            patch.object(runtime_loading, "run_runtime_entrypoint", register),
        ):
            loaded = runtime_loading.load_runtime_contribution(
                activated,
                app_home=Path("/fixture/home"),
            )

        self.assertIs(loaded[0].state, queries.PluginRuntimeLoadState.LOADED)
        self.assertEqual(loaded[3], ())
        self.assertEqual(loaded[0].provider_handler_ids, (PROVIDER_ID,))
        self.assertEqual(len(loaded), 16)
        self.assertEqual(len(loaded[0].agent_run_sequential_worker_facets), 1)
        facet = loaded[0].agent_run_sequential_worker_facets[0]
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(PLUGIN_ID),),
            providers=loaded[2],
        )
        registry.seal()
        runtime = queries.PluginRuntimeLoadingResult(
            plugin_results=(loaded[0],),
            active_capabilities=registry,
            provider_handlers=loaded[3],
            agent_run_sequential_worker_facets=(facet,),
        )

        self.assertEqual(runtime.provider_handler_count, 1)
        self.assertEqual(
            queries.handler_ready_active_capabilities(
                runtime,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
            ).descriptors(),
            (),
        )
        inspection = queries.runtime_inspection_from_loading_result(
            runtime,
            source_roots=(),
        )
        self.assertTrue(inspection.active_providers[0].handler_registered)
        self.assertTrue(inspection.active_providers[0].handler_accepts_context)
        self.assertEqual(facet.provider, loaded[2][0])


def sequential_context(
    *,
    handler=None,
    risk_class: RiskClass = RiskClass.HIGH,
) -> RuntimeRegistrationContext:
    context = RuntimeRegistrationContext(plugin_id=PLUGIN_ID)
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        risk_class=risk_class,
        handler=handler,
    )
    return context


def materialized_facet():
    context = sequential_context()
    declare_worker(context)
    return materialize_agent_run_sequential_worker_facets(
        activated_agent_plugin(),
        providers=context.provider_descriptors,
        declarations=context.agent_run_sequential_worker_declarations,
        runtime_artifact_snapshot=agent_artifact_snapshot(),
        runtime_import_provenance=RuntimeArtifactImportProvenance(
            code_objects=(),
            module_names=("runtime",),
        ),
    )[0]


def declare_worker(context: RuntimeRegistrationContext) -> None:
    context.declare_agent_run_worker_handler(
        provider_id=PROVIDER_ID,
        execution_profile=PROFILE,
        staged_module_name="sequential",
        handler_name="handle",
    )


def activated_agent_plugin(
    *,
    runtime_artifacts: tuple[str, ...] = ("runtime.py", "sequential.py"),
) -> ActivatedPluginManifest:
    manifest = PluginManifest.from_mapping(
        {
            "id": PLUGIN_ID,
            "name": "Sequential agent fixture",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "runtime:register"},
            "runtime_artifacts": list(runtime_artifacts),
            "capabilities": {
                "provides": [
                    {
                        "name": AGENT_RUN_CAPABILITY_NAME,
                        "risk_class": "high",
                    }
                ],
                "requires": [MODEL_INFER_CAPABILITY_NAME],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )
    return ActivatedPluginManifest(
        plugin_id=PLUGIN_ID,
        name=manifest.name,
        version=manifest.version,
        manifest_path="/fixture/plugin.json",
        manifest_digest=MANIFEST_DIGEST,
        manifest=manifest,
        runtime_artifact_revision=ARTIFACT_REVISION,
    )


def agent_artifact_snapshot(
    *,
    runtime_artifacts: tuple[str, ...] = ("runtime.py", "sequential.py"),
) -> PluginRuntimeArtifactSnapshot:
    contents = tuple(
        (
            path,
            b"def register(context):\n    pass\n"
            if path == "runtime.py"
            else b"def handle(request, context):\n    return {}\n",
        )
        for path in runtime_artifacts
    )
    return PluginRuntimeArtifactSnapshot(
        plugin_id=PLUGIN_ID,
        runtime_artifact_revision=ARTIFACT_REVISION,
        root_path=Path("/fixture/runtime-artifact"),
        artifacts=tuple(
            RuntimeArtifactFile(
                path=path,
                executable=False,
                size_bytes=len(content),
                content_digest="sha256:" + "c" * 64,
            )
            for path, content in contents
        ),
        contents=contents,
    )


if __name__ == "__main__":
    unittest.main()
