from __future__ import annotations

import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.memory.preparation import (
    generation_fence as generation_fence_module,
)
from branespace.app.services.agents.runs.sequential.memory.preparation import (
    outer_prebinding as outer_module,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    _capture_sequential_memory_prebinding_admission_for_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _AgentRunSequentialMemoryOuterPrebindingUnavailable,
    _begin_sequential_memory_profile_caller_construction_pair,
    _mint_sequential_memory_profile_caller_execution_identity,
    _prepare_agent_run_sequential_memory_outer_prebinding,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderHandlerReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentityUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _finalize_sequential_memory_profile_scoped_callers,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    plan_admission as plan_admission_module,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_database_cleanup as profile_database_cleanup_module,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MemoryProfileProviderDatabaseCustody,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_requirements import (
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests.integration.memory.profile_routing.caller_evidence.test_caller_bridge_currentness import (
    _runtime_reads,
)
from tests.support.agents.sequential import runtime as runtime_support
from tests.support.agents.sequential.memory_runtime import (
    SequentialBoundMemoryAdmission,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    _binding,
    _copy_contract_stewards,
    _model_child,
    _require_runtime_ready,
    _write_agent_plugin,
    _write_computer_plugin,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
    _retention_dependency,
)
from tests.support.memory.operations.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    PROVIDER_TWO_PLUGIN_ID,
    _activation,
    _provider_id,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin

_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_CHANGED_DIGEST = "sha256:" + ("f" * 64)
_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': list(request['goal'])}\n"
)


class SequentialMemoryOuterPrebindingTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        base, _ = _build_dependency_fixture(root)
        base.runtime.close()
        _copy_contract_stewards(base.source_root)
        _write_agent_plugin(
            base.source_root,
            handler_source=_HANDLER_SOURCE,
            handler_name="handle",
        )
        _write_computer_plugin(
            base.source_root,
            response_payload={"schema_version": 1, "outcome": "launch_failed"},
        )
        for plugin_id in (
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.computer_resources",
            AGENT_PLUGIN_ID,
            runtime_support.COMPUTER_PLUGIN_ID,
        ):
            install_enable_activate_plugin(base.app_home, plugin_id, base.source_root)
        # The alternate mounts borrow the same provider and stop independently.
        selected = self.enterContext(select_core_storage(base.app_home))
        runtime = load_plugin_runtime_providers(
            home=base.app_home,
            storage_provider=selected.conversation_storage(),
            memory_native_vector_layouts=selected.memory_native_vector_layouts(),
            native_stats_repository=selected.native_statistics_repository(),
            plugin_source_roots=(base.source_root,),
        )
        _require_runtime_ready(runtime)
        self.fixture = replace(base, runtime=runtime)
        self.child = _model_child(self.fixture)
        self.mounted = self._mount(runtime)
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        records = self.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=(),
        )
        record = next(
            item
            for item in records
            if item.descriptor.display_label == "Sequential fixture computer"
        )
        prepared_computer = self.mounted.computer_resources.prepare_resource_for_challenge(
            resource_reference=record.descriptor.resource_reference,
            durable_quarantined_physical_resource_lock_ids=(),
        )
        self.computer_resource = prepare_sequential_run_computer_resource(
            app_home=self.fixture.app_home,
            storage_provider=runtime_storage_provider(self.fixture.app_home, runtime),
            catalog=self.mounted.computer_resources,
            prepared_resource=prepared_computer,
            presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=300,
            challenge_token="AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
        )
        self.facet = next(
            item
            for item in runtime.agent_run_sequential_worker_facets
            if item.provider_id == AGENT_PROVIDER_ID
        )

    def test_outer_sources_share_mount_reader_with_independent_fresh_checks(self) -> None:
        from branespace.data_layer.common.transactions import admission_rows
        from branespace.data_layer.sqlite.substrate.events import (
            profile_preparation_changes as changes,
        )
        from branespace.data_layer.sqlite.transactions import fixed_reads
        from tests.support.memory.operations.operation_plans import _total_calls

        mounted = self._mount(self.fixture.runtime)
        outers = []
        try:
            prepared = []
            original = outer_module._prepared_outer_source

            def capture(**kwargs):
                value = original(**kwargs)
                prepared.append(value[1])
                return value

            with patch.object(outer_module, "_prepared_outer_source", new=capture):
                outers.extend(self._outer(mounted_runtime=mounted) for _ in range(2))
            self.assertEqual(len(prepared), 2)
            proofs = tuple(value.publication for value in prepared)
            self.assertIsNot(proofs[0]._state, proofs[1]._state)
            self.assertIsNot(proofs[0]._state.invalidated, proofs[1]._state.invalidated)
            cursors = tuple(proof._state.cursor for proof in proofs)
            outers[0]._revalidate_currentness()
            self.assertIsNot(proofs[0]._state.cursor, cursors[0])
            self.assertIs(proofs[1]._state.cursor, cursors[1])
            with (
                patch.object(
                    changes, "connect_readonly_database", wraps=changes.connect_readonly_database
                ) as opened,
                patch.object(
                    fixed_reads,
                    "observe_preparation_current",
                    wraps=fixed_reads.observe_preparation_current,
                ) as snapshots,
            ):
                for outer in outers:
                    outer._revalidate_currentness()
            self.assertEqual(opened.call_count, 0)
            self.assertEqual(snapshots.call_count, 2)
            reader = mounted._published_currentness.reader
            for proof in proofs:
                self.assertIs(proof._mounted, mounted)
                self.assertIs(proof._state.reader, reader)
                self.assertFalse(proof._state.owns_reader)

            with (
                patch.object(
                    admission_rows,
                    "read_current_preparation_frontier",
                    side_effect=RuntimeError("fixture read fault"),
                ),
                self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable),
            ):
                outers[0]._revalidate_currentness()
            self.assertFalse(reader._closed)
            outers[0]._revalidate_currentness()

            proofs[0]._state.close()
            self.assertFalse(reader._closed)
            with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                outers[0]._revalidate_currentness()
            outers[1]._revalidate_currentness()
            asyncio.run(mounted.stop())
            self.assertTrue(reader._closed)
            with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                outers[1]._revalidate_currentness()
            self.assertEqual(_total_calls(self.fixture), 0)
        finally:
            for outer in outers:
                outer._revoke()
            asyncio.run(mounted.stop())

    def test_published_outer_checks_keep_fresh_lifecycle_without_rescanning_bytes(self) -> None:
        from branespace.app.services.agents.runs.memory_aware import outer_evidence
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from tests.support.memory.operations.operation_plans import _total_calls

        outer = self._outer()
        evidence = outer._AgentRunSequentialMemoryOuterPrebinding__evidence
        before = _total_calls(self.fixture)
        activation = evidence.agent.activation
        revision = activation.runtime_artifact_revision
        try:
            with patch.object(
                outer_evidence,
                "verify_plugin_runtime_artifact_stage",
                side_effect=AssertionError(
                    "published preparation must not reload executable bytes"
                ),
            ):
                for _ in range(3):
                    outer._revalidate_currentness()
                try:
                    object.__setattr__(activation, "runtime_artifact_revision", _CHANGED_DIGEST)
                    with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                        outer._revalidate_currentness()
                finally:
                    object.__setattr__(activation, "runtime_artifact_revision", revision)
                outer._revalidate_currentness()
                disable_plugin(
                    home=self.fixture.app_home,
                    plugin_id=AGENT_PLUGIN_ID,
                    plugin_source_roots=(self.fixture.source_root,),
                    command_origin="local.cli",
                )
                with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                    outer._revalidate_currentness()
            self.assertEqual(_total_calls(self.fixture), before)
        finally:
            outer._revoke()

    def test_exact_pair_constructs_once_and_requires_the_same_memory_activation(self) -> None:
        outer = self._outer()
        recall, observe = self._selections()

        claims = _begin_sequential_memory_profile_caller_construction_pair(
            outer_prebinding=outer,
            recall_selections=(recall,),
            observe_selections=(observe,),
        )

        self.assertEqual(len(claims), 2)
        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            _begin_sequential_memory_profile_caller_construction_pair(
                outer_prebinding=outer,
                recall_selections=(recall,),
                observe_selections=(observe,),
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claims[0]._begin_plan_admission(selections=(recall,))

        cross_plugin_outer = self._outer()
        cross_plugin_observe = replace(
            observe,
            provider_id=_provider_id(2, "observe"),
        )
        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            _begin_sequential_memory_profile_caller_construction_pair(
                outer_prebinding=cross_plugin_outer,
                recall_selections=(recall,),
                observe_selections=(cross_plugin_observe,),
            )

    def test_pair_rejects_equal_but_distinct_memory_activation_artifacts(self) -> None:
        outer = self._outer()
        recall, observe = self._selections()
        original = generation_fence_module._exact_activation
        memory_activation_calls = 0

        def substituted_activation(runtime, *, plugin_id: str, require_artifact: bool):
            nonlocal memory_activation_calls
            activation = original(
                runtime,
                plugin_id=plugin_id,
                require_artifact=require_artifact,
            )
            if plugin_id != PROVIDER_ONE_PLUGIN_ID:
                return activation
            memory_activation_calls += 1
            if memory_activation_calls == 1:
                return activation
            return ActivatedPluginManifestDigest(
                plugin_id=activation.plugin_id,
                manifest_digest=activation.manifest_digest,
                runtime_artifact_revision=activation.runtime_artifact_revision,
            )

        with (
            patch.object(
                generation_fence_module,
                "_exact_activation",
                substituted_activation,
            ),
            patch.object(
                outer_module,
                "_build_sequential_caller_evidence",
            ) as evidence_builder,
            self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable),
        ):
            _begin_sequential_memory_profile_caller_construction_pair(
                outer_prebinding=outer,
                recall_selections=(recall,),
                observe_selections=(observe,),
            )

        self.assertEqual(memory_activation_calls, 2)
        evidence_builder.assert_not_called()

    def test_invalid_pair_matrix_has_zero_caller_or_plan_preflight(self) -> None:
        recall, observe = self._selections()
        retention = observe.retention_inference
        assert retention is not None
        wrong_recipient = MemoryRecipientProfile("fixture.other.recipient.v1")
        wrong_flow = MemoryDownstreamFlowProfile("fixture.other.flow.v1")
        wrong_policy = MemoryPolicyProfile("fixture.other.policy.v1")
        wrong_limits = MemoryLimitsProfile("fixture.other.limits.v1")
        cases = {
            "missing_recall": ((), (observe,)),
            "missing_observe": ((recall,), ()),
            "multiple_recall": ((recall, replace(recall, participant_ordinal=1)), (observe,)),
            "optional_recall": ((replace(recall, participant_required=False),), (observe,)),
            "nonzero_observe": ((recall,), (replace(observe, participant_ordinal=1),)),
            "scope_mismatch": (
                (recall,),
                (replace(observe, memory_scope=MemoryScopeProfile("fixture.other.scope.v1")),),
            ),
            "recipient_mismatch": (
                (recall,),
                (replace(observe, recipient=wrong_recipient),),
            ),
            "flow_mismatch": (
                (recall,),
                (
                    replace(
                        observe,
                        downstream_flow=wrong_flow,
                    ),
                ),
            ),
            "policy_mismatch": (
                (recall,),
                (replace(observe, policy=wrong_policy),),
            ),
            "limits_mismatch": (
                (recall,),
                (replace(observe, limits=wrong_limits),),
            ),
            "dependency_mismatch": (
                (replace(recall, dependency_id="fixture.other.dependency.v1"),),
                (observe,),
            ),
            "fixed_recipient": (
                (replace(recall, recipient=wrong_recipient),),
                (replace(observe, recipient=wrong_recipient),),
            ),
            "fixed_flow": (
                (replace(recall, downstream_flow=wrong_flow),),
                (replace(observe, downstream_flow=wrong_flow),),
            ),
            "fixed_policy": (
                (replace(recall, policy=wrong_policy),),
                (replace(observe, policy=wrong_policy),),
            ),
            "fixed_limits": (
                (replace(recall, limits=wrong_limits),),
                (replace(observe, limits=wrong_limits),),
            ),
            "cross_plugin": (
                (recall,),
                (replace(observe, provider_id=_provider_id(2, "observe")),),
            ),
            "missing_required_retention_dependency": (
                (recall,),
                (replace(observe, retention_inference=None),),
            ),
            "foreign_retention_caller": (
                (recall,),
                (
                    replace(
                        observe,
                        retention_inference=replace(
                            retention,
                            caller_activation=_activation(
                                self.fixture,
                                PROVIDER_TWO_PLUGIN_ID,
                            ),
                        ),
                    ),
                ),
            ),
            "unexpected_retention_dependency": (
                (replace(recall, provider_id=_provider_id(2, "recall")),),
                (replace(observe, provider_id=_provider_id(2, "observe")),),
            ),
        }
        for label, (recall_selections, observe_selections) in cases.items():
            with self.subTest(case=label):
                outer = self._outer()
                with (
                    patch.object(
                        outer_module,
                        "_build_sequential_caller_evidence",
                    ) as evidence_builder,
                    patch.object(
                        plan_admission_module,
                        "_open_memory_profile_admission_fence",
                    ) as plan_preflight,
                    patch.object(
                        plan_admission_module,
                        "_admit_memory_recall_profile_participant",
                    ) as recall_preflight,
                    patch.object(
                        plan_admission_module,
                        "_admit_memory_observe_profile_participant",
                    ) as observe_preflight,
                    patch.object(
                        generation_fence_module,
                        "acquire_memory_active_generation_shared_scope_fence",
                    ) as shared_fence,
                    self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable),
                ):
                    _begin_sequential_memory_profile_caller_construction_pair(
                        outer_prebinding=outer,
                        recall_selections=recall_selections,
                        observe_selections=observe_selections,
                    )
                evidence_builder.assert_not_called()
                plan_preflight.assert_not_called()
                recall_preflight.assert_not_called()
                observe_preflight.assert_not_called()
                shared_fence.assert_not_called()
                with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                    outer._revalidate_currentness()

    def test_outer_requires_the_exact_published_facet_and_nested_load_result_facet(self) -> None:
        clone = AgentRunSequentialWorkerRuntimeFacet(
            provider=self.facet.provider,
            requirement=self.facet.runtime_requirement,
            recipe=self.facet.worker_launch_recipe,
        )
        self.assertIsNot(clone, self.facet)
        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            self._outer(worker_facet=clone)

        replaced_runtime = replace(
            self.fixture.runtime,
            agent_run_sequential_worker_facets=(clone,),
        )
        mounted = self._mount(replaced_runtime)
        try:
            with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                self._outer(mounted_runtime=mounted, worker_facet=clone)
        finally:
            asyncio.run(mounted.stop())

    def test_outer_rejects_dual_declaration_and_ordinary_agent_handler(self) -> None:
        memory_aware = AgentRunMemoryAwareRuntimeRequirementDescriptor(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=AGENT_PLUGIN_ID,
        )
        ordinary_handler = ProviderHandlerReference(
            provider_id=AGENT_PROVIDER_ID,
            provider_plugin_id=AGENT_PLUGIN_ID,
            capability_name="agent.run",
            handler=lambda _request: None,
        )
        for label, runtime in (
            (
                "dual_declaration",
                replace(
                    self.fixture.runtime,
                    agent_run_memory_aware_requirements=(memory_aware,),
                ),
            ),
            (
                "ordinary_handler",
                replace(
                    self.fixture.runtime,
                    provider_handlers=self.fixture.runtime.provider_handlers + (ordinary_handler,),
                ),
            ),
        ):
            with self.subTest(case=label):
                mounted = self._mount(runtime)
                try:
                    with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                        self._outer(mounted_runtime=mounted)
                finally:
                    asyncio.run(mounted.stop())
        outer = self._outer()
        self.addCleanup(outer._revoke)
        outer._revalidate_currentness()

    def test_final_join_requires_the_exact_outer_object_held_by_both_callers(self) -> None:
        admission = self._admission()
        substituted_admission = self._admission()
        binding, authority = self._bound_identity(substituted_admission)
        identity = _mint_sequential_memory_profile_caller_execution_identity(
            outer_prebinding=substituted_admission.outer_prebinding,
            binding=binding,
            authority_scope=authority,
            recall_plan=substituted_admission.recall_admitted.plan,
            observe_plan=substituted_admission.observe_admitted.plan,
        )

        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_sequential_memory_profile_scoped_callers(
                recall_claim=admission.recall_claim,
                observe_claim=admission.observe_claim,
                execution_identity=identity,
                recall_plan=admission.recall_admitted.plan,
                observe_plan=admission.observe_admitted.plan,
            )
        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            admission.outer_prebinding._revalidate_currentness()
        substituted_admission.outer_prebinding._revalidate_currentness()
        substituted_admission.revoke()
        admission.revoke()
        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            substituted_admission.outer_prebinding._revalidate_currentness()

    def test_final_join_rejects_model_agent_recipe_and_authority_substitutions(self) -> None:
        mutators = {
            "agent_provider": lambda payload: payload.update(
                agent_provider_id="ai.branespace.fixture.sequential_agent.other",
            ),
            "agent_manifest": lambda payload: payload.update(
                agent_manifest_digest=_CHANGED_DIGEST,
            ),
            "agent_recipe_revision": lambda payload: payload.update(
                agent_runtime_artifact_revision=_CHANGED_DIGEST,
            ),
            "model_manifest": lambda payload: payload.update(
                model_manifest_digest=_CHANGED_DIGEST,
            ),
            "model_recipe_revision": lambda payload: payload.update(
                model_runtime_artifact_revision=_CHANGED_DIGEST,
            ),
            "model_authority": self._mutate_model_authority,
        }
        for label, mutate in mutators.items():
            with self.subTest(case=label):
                admission = self._admission()
                binding, _ = self._bound_identity(admission)
                payload = dict(binding.payload)
                mutate(payload)
                if label == "agent_provider":
                    from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
                        AgentRunSequentialRuntimeRequirementDescriptor,
                    )

                    payload["runtime_requirement_digest"] = (
                        AgentRunSequentialRuntimeRequirementDescriptor(
                            provider_id=payload["agent_provider_id"],
                            provider_plugin_id=payload["agent_provider_plugin_id"],
                        ).digest
                    )
                substituted = SequentialAgentRunBinding(payload)
                authority = self._authority(substituted)
                with self.assertRaises(_MemoryProfileCallerExecutionIdentityUnavailable):
                    _mint_sequential_memory_profile_caller_execution_identity(
                        outer_prebinding=admission.outer_prebinding,
                        binding=substituted,
                        authority_scope=authority,
                        recall_plan=admission.recall_admitted.plan,
                        observe_plan=admission.observe_admitted.plan,
                    )
                admission.revoke()

    def test_binding_schema_closes_steward_sidecar_facet_and_requirement_fields(self) -> None:
        admission = self._admission()
        binding, _ = self._bound_identity(admission)
        for field_name, value in (
            ("agent_contract_digest", _CHANGED_DIGEST),
            ("agent_runtime_sidecar_contract_digest", _CHANGED_DIGEST),
            ("model_contract_digest", _CHANGED_DIGEST),
            ("model_runtime_sidecar_contract_digest", _CHANGED_DIGEST),
            ("agent_worker_handler_facet_id", "agent.run.worker_handler.other.v1"),
            ("runtime_requirement_digest", _CHANGED_DIGEST),
        ):
            with self.subTest(field=field_name):
                payload = dict(binding.payload)
                payload[field_name] = value
                with self.assertRaises(ValueError):
                    SequentialAgentRunBinding(payload)
        admission.revoke()

    def test_successful_transfer_keeps_observe_live_after_recall_retirement(self) -> None:
        admission = self._admission()
        binding, authority = self._bound_identity(admission)
        identity = _mint_sequential_memory_profile_caller_execution_identity(
            outer_prebinding=admission.outer_prebinding,
            binding=binding,
            authority_scope=authority,
            recall_plan=admission.recall_admitted.plan,
            observe_plan=admission.observe_admitted.plan,
        )
        with _runtime_reads(admission.outer_prebinding) as reads:
            recall_seal, observe_seal = _finalize_sequential_memory_profile_scoped_callers(
                recall_claim=admission.recall_claim,
                observe_claim=admission.observe_claim,
                execution_identity=identity,
                recall_plan=admission.recall_admitted.plan,
                observe_plan=admission.observe_admitted.plan,
            )
        # Local wrapper handoffs must not repeat the canonical pair inspection.
        self.assertGreater(len(reads), 0)
        self.assertLessEqual(len(reads), 11)

        recall_seal._revoke()

        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_seal._ordered_participant_seals()
        self.assertEqual(len(observe_seal._ordered_participant_seals()), 1)
        identity._revalidate_pair(
            recall_plan=admission.recall_admitted.plan,
            observe_plan=admission.observe_admitted.plan,
        )
        admission.outer_prebinding._revalidate_currentness()
        observe_seal._revoke()
        admission.revoke()
        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            admission.outer_prebinding._revalidate_currentness()

    def test_abandoning_either_lane_revokes_the_joint_outer_before_transfer(self) -> None:
        outer = self._outer()
        recall, observe = self._selections()
        recall_claim, observe_claim = _begin_sequential_memory_profile_caller_construction_pair(
            outer_prebinding=outer,
            recall_selections=(recall,),
            observe_selections=(observe,),
        )

        recall_claim._revoke()

        with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
            outer._revalidate_currentness()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._begin_plan_admission(selections=(observe,))

    def test_response_construction_pair_retries_each_admission_before_fence(self) -> None:
        def fail_once(exact, selected):
            failed = False

            def cleanup(owner: object) -> None:
                nonlocal failed
                if owner is selected and not failed:
                    failed = True
                    raise KeyboardInterrupt
                exact(owner)

            return cleanup

        for target in (0, 1):
            with self.subTest(role=("recall", "observe")[target]):
                admission = self._admission(retain_for_response_construction=True)
                outer = admission.outer_prebinding
                pair = outer._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody
                claims = pair._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims  # noqa: E501
                exact = type(claims[target])._revoke_for_sequential_response_construction_cleanup

                with patch.object(
                    type(claims[target]),
                    "_revoke_for_sequential_response_construction_cleanup",
                    new=fail_once(exact, claims[target]),
                ):
                    with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                        outer._revoke_for_response_construction_preparation_handoff()
                    retained = pair._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims  # noqa: E501
                    self.assertIs(retained[target], claims[target])
                    self.assertIsNone(retained[1 - target])
                    self.assertIsNotNone(
                        outer._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
                    )
                    outer._revoke_for_response_construction_preparation_handoff()
                self.assertIsNone(
                    outer._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
                )
                self.assertIsNone(
                    outer._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody
                )

    def _outer(
        self,
        *,
        mounted_runtime=None,
        worker_facet=None,
    ):
        return _prepare_agent_run_sequential_memory_outer_prebinding(
            home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.mounted if mounted_runtime is None else mounted_runtime,
            worker_facet=self.facet if worker_facet is None else worker_facet,
            model_provider_id=MODEL_INFER_PROVIDER_ID,
            model_id=RETENTION_MODEL_ID,
        )

    def _mount(self, runtime):
        return mount_plugin_runtime(
            home=self.fixture.app_home,
            loading_result=runtime,
            source_roots=(self.fixture.source_root,),
        )

    def _admission(
        self,
        *,
        retain_for_response_construction: bool = False,
    ) -> SequentialBoundMemoryAdmission:
        outer = self._outer()
        recall, observe = self._selections()
        recall_selections = (recall,)
        observe_selections = (observe,)
        recall_claim, observe_claim = _begin_sequential_memory_profile_caller_construction_pair(
            outer_prebinding=outer,
            recall_selections=recall_selections,
            observe_selections=observe_selections,
        )
        try:
            recall_admitted = _admit_memory_recall_profile_plan(
                home=self.fixture.app_home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.mounted,
                prebinding_plan=_MemoryRecallPrebindingPlan(
                    caller_plugin_id=AGENT_PLUGIN_ID,
                    selections=recall_selections,
                ),
                admission_lease=recall_claim._begin_plan_admission(selections=recall_selections),
                _retain_for_response_construction=retain_for_response_construction,
            )
            observe_admitted = _admit_memory_observe_profile_plan(
                home=self.fixture.app_home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.mounted,
                prebinding_plan=_MemoryObservePrebindingPlan(
                    caller_plugin_id=AGENT_PLUGIN_ID,
                    selections=observe_selections,
                ),
                admission_lease=observe_claim._begin_plan_admission(selections=observe_selections),
                _retain_for_response_construction=retain_for_response_construction,
            )
        except BaseException:
            recall_claim._revoke()
            observe_claim._revoke()
            outer._revoke()
            raise
        return SequentialBoundMemoryAdmission(
            outer_prebinding=outer,
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            initial_challenge_prebinding=(
                _capture_sequential_memory_prebinding_admission_for_initial_challenge(
                    outer_prebinding=outer,
                    recall_admitted=recall_admitted,
                    observe_admitted=observe_admitted,
                )
            ),
        )

    def _bound_identity(self, admission):
        binding = _binding(
            runtime=self.fixture.runtime,
            child=self.child,
            computer_binding=self.computer_resource.binding,
            requirement_digest=self.facet.runtime_requirement.digest,
            recipe=self.facet.worker_launch_recipe,
            memory_admission=admission,
        )
        return binding, self._authority(binding)

    @staticmethod
    def _authority(binding):
        return sequential_agent_run_authority_scope(
            initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
            binding=binding,
            plan_commitment=_PLAN_COMMITMENT,
        )

    @staticmethod
    def _mutate_model_authority(payload: dict[str, object]) -> None:
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=str(payload["model_provider_id"]),
            provider_plugin_id=str(payload["model_provider_plugin_id"]),
            provider_class="deterministic_test",
            model_id="fixture.memory.retention.other.v1",
            data_egress_class="none",
            connection_type_id=None,
        )
        payload["model_id"] = "fixture.memory.retention.other.v1"
        payload["model_authority_scope_digest"] = scope.digest

    def _selections(self):
        profiles = {
            "memory_scope": MemoryScopeProfile("fixture.memory.scope.sequential.v1"),
            "recipient": MemoryRecipientProfile("agent.memory_recipient.sequential_agent.v1"),
            "downstream_flow": MemoryDownstreamFlowProfile(
                "agent.memory_downstream_flow.sequential_bound_model.v1"
            ),
            "policy": MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
            "limits": MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
        }
        return (
            _MemoryRecallPrebindingSelection(
                provider_id=_provider_id(1, "recall"),
                participant_ordinal=0,
                participant_required=True,
                dependency_id="agent.memory_dependency.recall.v1",
                **profiles,
            ),
            _MemoryObservePrebindingSelection(
                provider_id=_provider_id(1, "observe"),
                participant_ordinal=0,
                participant_required=True,
                dependency_id="agent.memory_dependency.observe.v1",
                retention_inference=_retention_dependency(self.fixture),
                **profiles,
            ),
        )


class SequentialMemoryWithoutPrebindingTests(unittest.TestCase):
    def test_selected_cleanup_retries_failed_database_interrupt_without_losing_custody(
        self,
    ) -> None:
        snapshot = object()

        class FailOnceOperation:
            def __init__(self) -> None:
                self.attempts = 0

            def interrupt_and_revoke(self) -> object:
                self.attempts += 1
                if self.attempts == 1:
                    raise RuntimeError("interrupt")
                return snapshot

        operation = FailOnceOperation()
        prepared = object()
        transaction_attempt = object()
        database = _MemoryProfileProviderDatabaseCustody(
            token=None,  # type: ignore[arg-type]
            activation_attempt=None,
            prepared=prepared,  # type: ignore[arg-type]
            state="active",
            operation=operation,  # type: ignore[arg-type]
            snapshot=None,
            transaction_attempt=transaction_attempt,  # type: ignore[arg-type]
        )
        capsule = SimpleNamespace(
            _VolatileMemoryProfilePlanCoordinationCapsule__lock=RLock(),
            _VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody=[
                database
            ],
        )
        cleanup = profile_database_cleanup_module._MemoryProfileDatabaseCleanupMixin._revoke_profile_provider_databases_for_sequential_response_construction_cleanup  # noqa: E501, SLF001

        with (
            patch.object(
                profile_database_cleanup_module,
                "_MemoryProfileProviderDatabaseOperation",
                FailOnceOperation,
            ),
            patch.object(
                profile_database_cleanup_module,
                "_validate_memory_profile_provider_database_snapshot",
                side_effect=lambda value: value,
            ),
        ):
            self.assertFalse(cleanup(capsule))
            self.assertIs(database.operation, operation)
            self.assertIs(database.prepared, prepared)
            self.assertEqual(database.state, "active")

            self.assertTrue(cleanup(capsule))

        self.assertEqual(operation.attempts, 2)
        self.assertIsNone(database.operation)
        self.assertIsNone(database.prepared)
        self.assertIsNone(database.transaction_attempt)
        self.assertIs(database.snapshot, snapshot)
        self.assertEqual(database.state, "revoked_closed")
        self.assertEqual(
            capsule._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody,
            [],
        )

    def test_disabled_mode_does_not_enter_any_memory_resolution_path(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(
                runtime_support,
                "prepare_sequential_bound_memory_admission",
            ) as prepare_memory,
            patch.object(
                runtime_support,
                "finalize_sequential_bound_memory_coordination",
            ) as finalize_memory,
            patch.object(
                runtime_support,
                "build_sequential_bound_memory_runtime_owners",
            ) as build_memory,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="disabled",
            ),
        ):
            pass
        prepare_memory.assert_not_called()
        finalize_memory.assert_not_called()
        build_memory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
