from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import branespace.app.services.memory.operation_coordination.plans.currentness as currentness
import branespace.app.services.memory.operation_coordination.plans.preparation as preparation
import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as runtime_evidence
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    ProviderHandlerReference,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    _build_dependency_fixture,
    _dependent_selections,
    _model_call_count,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    PROVIDER_ONE_PLUGIN_ID,
    _activation,
    _assert_unavailable,
    _provider_id,
    _recall_selection,
    _total_calls,
)
from tests.support.memory.profiles.profile_routes import (
    _build_model_only_caller_fixture,
    _profile_route_and_provider,
    _recall_contract_identity,
)


class MemoryProfilePlanHelperTests(unittest.TestCase):
    def test_prepared_outer_source_joins_host_observation_and_rejects_lifecycle_change(self):
        import asyncio

        from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
            _prepared_outer_source,
        )
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.data_layer.sqlite.transactions import fixed_reads
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.memory.profiles import profile_scoped_callers as profiles
        from tests.support.memory.profiles.profile_plan_admission import _build_profile_pin_fixture

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            publication = fixture.runtime._publication_metadata
            arguments = dict(
                app_home=fixture.pin.app_home,
                source_roots=(fixture.pin.source_root,),
                runtime=fixture.runtime,
                mounted_runtime=fixture.mounted_runtime,
                selected_runtime_plugin_ids=(profiles._AGENT_PLUGIN_ID,),
                source_plugin_ids=(profiles._AGENT_PLUGIN_ID,),
            )
            source, prepared = _prepared_outer_source(**arguments, prepared=None)
            with PreparationObservations(
                provider=publication.storage_provider,
                history=publication.history,
                require_local=lambda: None,
            ) as owner:
                with owner.host_runtime((prepared.publication,)):
                    with mock.patch.object(
                        fixed_reads,
                        "observe_preparation_current",
                        side_effect=AssertionError("pure host source reopened runtime read"),
                    ):
                        current, retained = _prepared_outer_source(
                            **arguments,
                            prepared=prepared,
                            host_observations=owner,
                        )
                    self.assertIs(current, source)
                    self.assertIs(retained, prepared)
                disable_plugin(
                    home=fixture.pin.app_home,
                    plugin_id=profiles._AGENT_PLUGIN_ID,
                    plugin_source_roots=(fixture.pin.source_root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                with self.assertRaises(ValueError):
                    _prepared_outer_source(**arguments, prepared=prepared, host_observations=owner)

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
                lambda: preparation.prepare_memory_recall_participant(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    selection=selection,
                ),
            )

            composed = runtime_evidence._compose_memory_runtime_evidence(
                caller_activation=caller_activation,
                provider_evidence=provider_evidence,
            )
            participant = preparation._prepare_memory_recall_participant_from_exact_evidence(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                source=source,
                caller_activation=caller_activation,
                provider_evidence=provider_evidence,
                selection=selection,
            )

            self.assertIs(composed.caller_activation, caller_activation)
            self.assertIs(participant.caller_activation, caller_activation)
            self.assertEqual(participant.provider, provider_evidence.provider)
            equal_but_unsealed = replace(caller_activation)
            self.assertEqual(equal_but_unsealed, caller_activation)
            self.assertIsNot(equal_but_unsealed, caller_activation)
            _assert_unavailable(
                self,
                lambda: preparation._prepare_memory_recall_participant_from_exact_evidence(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    source=source,
                    caller_activation=equal_but_unsealed,
                    provider_evidence=provider_evidence,
                    selection=selection,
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
                runtime_evidence._source_evidence(
                    home=fixture.app_home,
                    source_roots=(fixture.source_root,),
                )

            participant = preparation._prepare_memory_recall_participant_from_exact_evidence(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                source=source,
                caller_activation=_activation(fixture, CALLER_PLUGIN_ID),
                provider_evidence=provider_evidence,
                selection=selection,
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

            current = runtime_evidence._revalidate_memory_provider_prebinding_runtime_evidence(
                runtime_snapshot=fixture.runtime,
                source=source,
                evidence=evidence,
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
                            runtime_evidence._revalidate_memory_provider_prebinding_runtime_evidence(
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
                    currentness,
                    "_revalidate_retention_inference",
                    wraps=currentness._revalidate_retention_inference,
                ) as revalidate_retention,
                mock.patch.object(
                    currentness,
                    "_revalidate_embedding",
                    wraps=currentness._revalidate_embedding,
                ) as revalidate_embedding,
            ):
                participant = preparation._prepare_memory_observe_participant_from_exact_evidence(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    source=source,
                    caller_activation=_activation(fixture, CALLER_PLUGIN_ID),
                    provider_evidence=provider_evidence,
                    selection=observe_selection,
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


def _observe_contract_identity() -> tuple[str, str, str]:
    return (
        MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        MEMORY_OBSERVE_CONTRACT_ID,
        MEMORY_OBSERVE_CONTRACT_DIGEST,
    )


if __name__ == "__main__":
    unittest.main()
