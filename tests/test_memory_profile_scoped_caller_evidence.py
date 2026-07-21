from __future__ import annotations

import ast
import copy
import json
import pickle
import shutil
import tempfile
import unittest
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import patch

import branespace.app.services.memory_operations.profile_scoped_callers as profile_scoped_callers
from branespace.app.services.agent_runs.memory_aware_bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory_operations.bindings import (
    derive_memory_observe_binding,
    derive_memory_recall_binding,
)
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory_operations.profile_scoped_callers import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _finalize_memory_profile_scoped_callers,
    _finalize_memory_recall_profile_caller,
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryProfileScopedCallerUnavailable,
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    AgentRunMemoryAwareRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.memory_operation_authority import (
    MemoryObserveAuthorityScope,
    MemoryRecallAuthorityScope,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from tests.test_capability_admission_inspection import install_enable_activate_plugin
from tests.test_memory_operation_plans import (
    _base_manifest,
    _observe_selection,
    _prepare_observe_plan,
    _prepare_recall_plan,
    _recall_selection,
    _write_json,
)
from tests.test_memory_operation_plans import (
    _build_fixture as _build_memory_plan_fixture,
)
from tests.test_memory_operation_plans import (
    _Fixture as _MemoryPlanFixture,
)

_AGENT_PLUGIN_ID = "ai.branespace.fixture.memory_profile_agent"
_AGENT_PROVIDER_ID = f"{_AGENT_PLUGIN_ID}.run"
_MODEL_PLUGIN_ID = "ai.branespace.fixture.memory_profile_model"
_MODEL_PROVIDER_ID = f"{_MODEL_PLUGIN_ID}.infer"
_MODEL_ID = "fixture:memory-profile-model-v1"
_OTHER_REQUIREMENT_DIGEST = "sha256:" + ("d" * 64)
_UNAVAILABLE = "Memory profile-scoped caller unavailable."

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_MODELS_MANIFEST = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
PROFILE_SCOPED_CALLERS_PATH = (
    PROJECT_ROOT
    / "branespace"
    / "app"
    / "services"
    / "memory_operations"
    / "profile_scoped_callers.py"
)


@dataclass(frozen=True)
class _Fixture:
    memory: _MemoryPlanFixture
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
    agent_activation: ActivatedPluginManifestDigest
    model_activation: ActivatedPluginManifestDigest
    requirement: AgentRunMemoryAwareRuntimeRequirementDescriptor
    recall_plan: PreparedMemoryRecallPlan
    observe_plan: PreparedMemoryObservePlan
    recall_prebinding: tuple[_MemoryRecallPrebindingSelection, ...]
    observe_prebinding: tuple[_MemoryObservePrebindingSelection, ...]
    binding: AgentRunMemoryAwareBinding
    authority_scope: AgentRunMemoryAwareAuthorityScope


class MemoryProfileScopedCallerEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary_directory = tempfile.TemporaryDirectory()
        cls.fixture = _build_fixture(Path(cls._temporary_directory.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary_directory.cleanup()

    def test_claims_consume_only_outer_prebinding_and_typed_lane_selections(self) -> None:
        fixture = self.fixture
        registry = fixture.runtime.active_capabilities
        self.assertEqual(
            registry.required_by_plugin(_AGENT_PLUGIN_ID),
            (MODEL_INFER_CAPABILITY_NAME,),
        )
        self.assertFalse(registry.plugin_requires(_AGENT_PLUGIN_ID, MEMORY_RECALL_CAPABILITY_NAME))
        self.assertFalse(registry.plugin_requires(_AGENT_PLUGIN_ID, MEMORY_OBSERVE_CAPABILITY_NAME))

        recall = _begin_recall(fixture)
        observe = _begin_observe(fixture)

        self.assertIs(type(recall), _MemoryRecallProfileCallerConstructionClaim)
        self.assertIs(type(observe), _MemoryObserveProfileCallerConstructionClaim)
        recall._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
        observe._revalidate_construction_evidence(**_observe_begin_arguments(fixture))
        self.assertEqual(_total_memory_provider_calls(fixture), 0)

    def test_plan_admission_is_lane_typed_dense_and_one_shot(self) -> None:
        fixture = self.fixture
        recall_claim = _begin_recall(fixture)
        observe_claim = _begin_observe(fixture)
        recall_lease = recall_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        observe_lease = observe_claim._begin_plan_admission(selections=fixture.observe_prebinding)
        self.assertIs(type(recall_lease), _MemoryRecallProfilePlanAdmissionLease)
        self.assertIs(type(observe_lease), _MemoryObserveProfilePlanAdmissionLease)

        recall_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        recall_lease._revalidate_bound_caller_activation(caller_activation=fixture.agent_activation)
        for selection in fixture.recall_prebinding:
            recall_lease._claim_selection_once(selection=selection)
        recall_lease._complete(plan=fixture.recall_plan)

        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            recall_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_lease._revalidate_bound_caller_activation(
                caller_activation=fixture.agent_activation
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_claim._outer_prebinding_for_joint_finalization(plan=fixture.recall_plan)

        observe_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_lease._claim_selection_once(
                selection=fixture.recall_prebinding[0],  # type: ignore[arg-type]
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_lease._claim_selection_once(selection=fixture.observe_prebinding[0])

    def test_selection_claim_returns_private_snapshot_before_later_source_mutation(self) -> None:
        fixture = self.fixture
        selections = tuple(replace(selection) for selection in fixture.recall_prebinding)
        claim = _begin_recall(fixture, selections=selections)
        lease = claim._begin_plan_admission(selections=selections)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)

        original_provider_id = selections[0].provider_id
        sealed_selection = lease._claim_selection_once(selection=selections[0])

        self.assertIs(type(sealed_selection), _MemoryRecallPrebindingSelection)
        self.assertIsNot(sealed_selection, selections[0])
        self.assertEqual(sealed_selection, selections[0])
        object.__setattr__(
            selections[0],
            "provider_id",
            "ai.branespace.fixture.mutated_memory_recall",
        )
        self.assertEqual(sealed_selection.provider_id, original_provider_id)
        self.assertNotEqual(sealed_selection.provider_id, selections[0].provider_id)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            lease._claim_selection_once(selection=selections[1])

    def test_plan_admission_binds_only_the_exact_outer_mounted_runtime(self) -> None:
        fixture = self.fixture
        roots = (fixture.memory.source_root,)
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)

        activation = lease._bind_exact_mounted_runtime(
            mounted_runtime=fixture.mounted_runtime,
            app_home=fixture.memory.app_home,
            source_roots=roots,
        )
        self.assertIs(activation, fixture.agent_activation)
        self.assertIs(
            lease._revalidate_exact_mounted_runtime(
                mounted_runtime=fixture.mounted_runtime,
                app_home=fixture.memory.app_home,
                source_roots=roots,
            ),
            fixture.agent_activation,
        )

        equivalent_mount = mount_plugin_runtime(
            home=fixture.memory.app_home,
            loading_result=fixture.runtime,
            source_roots=roots,
        )
        invalid_hosts = (
            (equivalent_mount, fixture.memory.app_home, roots),
            (fixture.mounted_runtime, fixture.memory.app_home / "other", roots),
            (
                fixture.mounted_runtime,
                fixture.memory.app_home,
                (fixture.memory.source_root / "other",),
            ),
        )
        for mounted_runtime, app_home, source_roots in invalid_hosts:
            with self.subTest(
                same_mount=mounted_runtime is fixture.mounted_runtime,
                same_home=app_home == fixture.memory.app_home,
                same_roots=source_roots == roots,
            ):
                rejected_claim = _begin_recall(fixture)
                rejected_lease = rejected_claim._begin_plan_admission(
                    selections=fixture.recall_prebinding
                )
                with self.assertRaisesRegex(
                    _MemoryProfileScopedCallerUnavailable,
                    f"^{_UNAVAILABLE}$",
                ):
                    rejected_lease._bind_exact_mounted_runtime(
                        mounted_runtime=mounted_runtime,
                        app_home=app_home,
                        source_roots=source_roots,
                    )
                with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                    rejected_lease._bind_caller_activation(
                        caller_activation=fixture.agent_activation
                    )

    def test_exact_mounted_runtime_revalidation_drift_revokes_the_lease(self) -> None:
        fixture = self.fixture
        roots = (fixture.memory.source_root,)

        outer = _new_outer_prebinding(fixture)
        outer_claim = _begin_memory_recall_profile_caller_construction(
            outer_prebinding=outer,
            selections=fixture.recall_prebinding,
        )
        outer_lease = outer_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        outer_lease._bind_exact_mounted_runtime(
            mounted_runtime=fixture.mounted_runtime,
            app_home=fixture.memory.app_home,
            source_roots=roots,
        )
        outer._revoke()
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            outer_lease._revalidate_exact_mounted_runtime(
                mounted_runtime=fixture.mounted_runtime,
                app_home=fixture.memory.app_home,
                source_roots=roots,
            )

        runtime_claim = _begin_recall(fixture)
        runtime_lease = runtime_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        runtime_lease._bind_exact_mounted_runtime(
            mounted_runtime=fixture.mounted_runtime,
            app_home=fixture.memory.app_home,
            source_roots=roots,
        )
        original_loading_result = fixture.mounted_runtime._loading_result
        fixture.mounted_runtime._loading_result = replace(fixture.runtime)
        try:
            with self.assertRaisesRegex(
                _MemoryProfileScopedCallerUnavailable,
                f"^{_UNAVAILABLE}$",
            ):
                runtime_lease._revalidate_exact_mounted_runtime(
                    mounted_runtime=fixture.mounted_runtime,
                    app_home=fixture.memory.app_home,
                    source_roots=roots,
                )
        finally:
            fixture.mounted_runtime._loading_result = original_loading_result
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            runtime_lease._revalidate_bound_caller_activation(
                caller_activation=fixture.agent_activation
            )

        source_claim = _begin_recall(fixture)
        source_lease = source_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        source_lease._bind_exact_mounted_runtime(
            mounted_runtime=fixture.mounted_runtime,
            app_home=fixture.memory.app_home,
            source_roots=roots,
        )
        manifest_path = fixture.memory.source_root / "memory_profile_agent" / "plugin.json"
        original_manifest = manifest_path.read_text(encoding="utf-8")
        drifted_manifest = json.loads(original_manifest)
        drifted_manifest["version"] = "1.0.1"
        _write_json(manifest_path, drifted_manifest)
        try:
            with self.assertRaisesRegex(
                _MemoryProfileScopedCallerUnavailable,
                f"^{_UNAVAILABLE}$",
            ):
                source_lease._revalidate_exact_mounted_runtime(
                    mounted_runtime=fixture.mounted_runtime,
                    app_home=fixture.memory.app_home,
                    source_roots=roots,
                )
        finally:
            manifest_path.write_text(original_manifest, encoding="utf-8")
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            source_lease._revalidate_bound_caller_activation(
                caller_activation=fixture.agent_activation
            )

    def test_exact_mounted_runtime_binding_preserves_base_exception_behavior(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        with (
            patch.object(
                _AgentRunMemoryAwareOuterPrebinding,
                "_caller_activation_for_exact_mounted_runtime",
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            lease._bind_exact_mounted_runtime(
                mounted_runtime=fixture.mounted_runtime,
                app_home=fixture.memory.app_home,
                source_roots=(fixture.memory.source_root,),
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._bind_caller_activation(caller_activation=fixture.agent_activation)

    def test_exact_mounted_runtime_revalidation_racing_revocation_fails_closed(
        self,
    ) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        roots = (fixture.memory.source_root,)
        lease._bind_exact_mounted_runtime(
            mounted_runtime=fixture.mounted_runtime,
            app_home=fixture.memory.app_home,
            source_roots=roots,
        )
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        exact_runtime_activation = (
            _AgentRunMemoryAwareOuterPrebinding._caller_activation_for_exact_mounted_runtime
        )

        def pause_revalidation(
            outer: _AgentRunMemoryAwareOuterPrebinding,
            *,
            mounted_runtime: MountedPluginRuntime,
            app_home: Path,
            source_roots: tuple[Path, ...],
        ) -> ActivatedPluginManifestDigest:
            barrier.wait()
            barrier.wait()
            return exact_runtime_activation(
                outer,
                mounted_runtime=mounted_runtime,
                app_home=app_home,
                source_roots=source_roots,
            )

        def revalidate_in_thread() -> None:
            try:
                lease._revalidate_exact_mounted_runtime(
                    mounted_runtime=fixture.mounted_runtime,
                    app_home=fixture.memory.app_home,
                    source_roots=roots,
                )
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=revalidate_in_thread, daemon=True)
        with patch.object(
            _AgentRunMemoryAwareOuterPrebinding,
            "_caller_activation_for_exact_mounted_runtime",
            new=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            lease._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)

    def test_plan_admission_rejects_activation_and_selection_replacements(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            claim._begin_plan_admission(selections=tuple(list(fixture.recall_prebinding)))
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim._begin_plan_admission(selections=fixture.recall_prebinding)

        activation_copy = replace(fixture.agent_activation)
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            lease._bind_caller_activation(caller_activation=activation_copy)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._bind_caller_activation(caller_activation=fixture.agent_activation)

        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            lease._claim_selection_once(selection=replace(fixture.recall_prebinding[0]))
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._claim_selection_once(selection=fixture.recall_prebinding[0])

    def test_plan_admission_rejects_replay_missing_ordinal_and_cross_lane_plan(self) -> None:
        fixture = self.fixture
        replay_claim = _begin_recall(fixture)
        replay_lease = replay_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        replay_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        replay_lease._claim_selection_once(selection=fixture.recall_prebinding[0])
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            replay_lease._claim_selection_once(selection=fixture.recall_prebinding[0])

        missing_claim = _begin_recall(fixture)
        missing_lease = missing_claim._begin_plan_admission(selections=fixture.recall_prebinding)
        missing_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        missing_lease._claim_selection_once(selection=fixture.recall_prebinding[0])
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            missing_lease._complete(plan=fixture.recall_plan)

        reordered_plan = PreparedMemoryRecallPlan(
            caller_activation=fixture.recall_plan.caller_activation,
            participants=tuple(reversed(fixture.recall_plan.participants)),
        )
        reordered_claim = _begin_recall(fixture)
        reordered_lease = reordered_claim._begin_plan_admission(
            selections=fixture.recall_prebinding
        )
        reordered_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        for selection in fixture.recall_prebinding:
            reordered_lease._claim_selection_once(selection=selection)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            reordered_lease._complete(plan=reordered_plan)

        cross_lane_claim = _begin_recall(fixture)
        cross_lane_lease = cross_lane_claim._begin_plan_admission(
            selections=fixture.recall_prebinding
        )
        cross_lane_lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        for selection in fixture.recall_prebinding:
            cross_lane_lease._claim_selection_once(selection=selection)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            cross_lane_lease._complete(
                plan=fixture.observe_plan,  # type: ignore[arg-type]
            )

    def test_plan_admission_base_exception_revokes_the_claim_and_lease(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        with (
            patch.object(
                _AgentRunMemoryAwareOuterPrebinding,
                "_revalidate_memory_plan_caller_activation",
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))

    def test_finalization_requires_the_exact_admitted_plan_object(self) -> None:
        fixture = self.fixture
        claim = _admit_recall(fixture)[0]
        replacement = PreparedMemoryRecallPlan(
            caller_activation=fixture.recall_plan.caller_activation,
            participants=fixture.recall_plan.participants,
        )
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _finalize_memory_recall_profile_caller(
                claim=claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=replacement,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

    def test_zero_lane_claims_and_final_seals_are_valid_and_empty(self) -> None:
        fixture = self.fixture
        zero_recall = PreparedMemoryRecallPlan(
            caller_activation=fixture.agent_activation,
            participants=(),
        )
        zero_observe = PreparedMemoryObservePlan(
            caller_activation=fixture.agent_activation,
            participants=(),
        )
        binding, authority = _outer_binding(
            fixture,
            recall_plan=zero_recall,
            observe_plan=zero_observe,
        )

        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=_admit_recall(fixture, selections=(), plan=zero_recall)[0],
            observe_claim=_admit_observe(fixture, selections=(), plan=zero_observe)[0],
            binding=binding,
            authority_scope=authority,
            recall_plan=zero_recall,
            observe_plan=zero_observe,
        )

        self.assertEqual(recall_seal._ordered_participant_seals(), ())
        self.assertEqual(observe_seal._ordered_participant_seals(), ())
        recall_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority,
            plan=zero_recall,
        )
        observe_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority,
            plan=zero_observe,
        )

    def test_finalization_binds_dense_ordered_plans_to_same_outer_objects(self) -> None:
        fixture = self.fixture
        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=_admit_recall(fixture)[0],
            observe_claim=_admit_observe(fixture)[0],
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            recall_plan=fixture.recall_plan,
            observe_plan=fixture.observe_plan,
        )

        self.assertIs(type(recall_seal), _FinalizedMemoryRecallCallerSeal)
        self.assertIs(type(observe_seal), _FinalizedMemoryObserveCallerSeal)
        recall_participants = recall_seal._ordered_participant_seals()
        observe_participants = observe_seal._ordered_participant_seals()
        self.assertEqual(len(recall_participants), 2)
        self.assertEqual(len(observe_participants), 2)
        for seal, participant in zip(
            recall_participants,
            fixture.recall_plan.participants,
            strict=True,
        ):
            seal._revalidate_owner_and_participant_structure(
                caller_seal=recall_seal,
                participant=participant,
            )
        for seal, participant in zip(
            observe_participants,
            fixture.observe_plan.participants,
            strict=True,
        ):
            seal._revalidate_owner_and_participant_structure(
                caller_seal=observe_seal,
                participant=participant,
            )
        self.assertEqual(_total_memory_provider_calls(fixture), 0)

    def test_joint_finalization_rejects_cross_sibling_complete_outer_states(self) -> None:
        fixture = self.fixture
        zero_observe = PreparedMemoryObservePlan(
            caller_activation=fixture.agent_activation,
            participants=(),
        )
        other_binding, other_authority = _outer_binding(
            fixture,
            recall_plan=fixture.recall_plan,
            observe_plan=zero_observe,
        )
        self.assertNotEqual(other_binding, fixture.binding)
        self.assertNotEqual(other_authority, fixture.authority_scope)

        recall_claim = _admit_recall(fixture)[0]
        observe_claim = _admit_observe(fixture, selections=(), plan=zero_observe)[0]
        captured_recall_seals: list[_FinalizedMemoryRecallCallerSeal] = []
        finalize_recall = profile_scoped_callers._finalize_memory_recall_profile_caller

        def capture_recall_seal(**arguments: object) -> _FinalizedMemoryRecallCallerSeal:
            seal = finalize_recall(**arguments)  # type: ignore[arg-type]
            captured_recall_seals.append(seal)
            return seal

        with (
            patch.object(
                profile_scoped_callers,
                "_finalize_memory_recall_profile_caller",
                side_effect=capture_recall_seal,
            ),
            self.assertRaisesRegex(
                _MemoryProfileScopedCallerUnavailable,
                f"^{_UNAVAILABLE}$",
            ),
        ):
            _finalize_memory_profile_scoped_callers(
                recall_claim=recall_claim,
                observe_claim=observe_claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                recall_plan=fixture.recall_plan,
                observe_plan=zero_observe,
            )

        self.assertEqual(len(captured_recall_seals), 1)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            captured_recall_seals[0]._revalidate_caller_and_seal_structure(
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._revalidate_construction_evidence(
                outer_prebinding=fixture.outer_prebinding,
                selections=(),
            )

        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=_admit_recall(fixture)[0],
            observe_claim=_admit_observe(fixture, selections=(), plan=zero_observe)[0],
            binding=other_binding,
            authority_scope=other_authority,
            recall_plan=fixture.recall_plan,
            observe_plan=zero_observe,
        )
        recall_seal._revalidate_caller_and_seal_structure(
            binding=other_binding,
            authority_scope=other_authority,
            plan=fixture.recall_plan,
        )
        observe_seal._revalidate_caller_and_seal_structure(
            binding=other_binding,
            authority_scope=other_authority,
            plan=zero_observe,
        )

    def test_joint_finalization_requires_one_exact_outer_prebinding(self) -> None:
        fixture = self.fixture
        other_outer = _new_outer_prebinding(fixture)
        recall_claim = _admit_recall(fixture)[0]
        observe_claim = _begin_memory_observe_profile_caller_construction(
            outer_prebinding=other_outer,
            selections=fixture.observe_prebinding,
        )
        observe_lease = observe_claim._begin_plan_admission(selections=fixture.observe_prebinding)
        observe_lease._bind_caller_activation(
            caller_activation=fixture.observe_plan.caller_activation
        )
        for selection in fixture.observe_prebinding:
            observe_lease._claim_selection_once(selection=selection)
        observe_lease._complete(plan=fixture.observe_plan)

        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _finalize_memory_profile_scoped_callers(
                recall_claim=recall_claim,
                observe_claim=observe_claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                recall_plan=fixture.recall_plan,
                observe_plan=fixture.observe_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            recall_claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._revalidate_construction_evidence(
                outer_prebinding=other_outer,
                selections=fixture.observe_prebinding,
            )

    def test_claim_revalidation_rejects_equivalent_outer_and_selection_objects(self) -> None:
        fixture = self.fixture
        equivalent_outer = _new_outer_prebinding(fixture)
        cases = (
            {"outer_prebinding": equivalent_outer},
            {"selections": tuple(list(fixture.recall_prebinding))},
        )
        for changes in cases:
            claim = _begin_recall(fixture)
            with (
                self.subTest(changes=tuple(changes)),
                self.assertRaisesRegex(
                    _MemoryProfileScopedCallerUnavailable,
                    f"^{_UNAVAILABLE}$",
                ),
            ):
                claim._revalidate_construction_evidence(
                    **(_recall_begin_arguments(fixture) | changes)
                )
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))

    def test_begin_and_final_revalidation_fail_closed_on_invalid_outer_evidence(self) -> None:
        fixture = self.fixture
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _begin_memory_recall_profile_caller_construction(
                outer_prebinding=object(),  # type: ignore[arg-type]
                selections=fixture.recall_prebinding,
            )

        revoked_outer = _new_outer_prebinding(fixture)
        revoked_outer._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _begin_memory_recall_profile_caller_construction(
                outer_prebinding=revoked_outer,
                selections=fixture.recall_prebinding,
            )

        live_outer = _new_outer_prebinding(fixture)
        claim = _begin_memory_recall_profile_caller_construction(
            outer_prebinding=live_outer,
            selections=fixture.recall_prebinding,
        )
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        for selection in fixture.recall_prebinding:
            lease._claim_selection_once(selection=selection)
        lease._complete(plan=fixture.recall_plan)
        live_outer._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=claim,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

    def test_selection_evidence_must_be_exact_typed_dense_unique_and_unchanged(self) -> None:
        fixture = self.fixture
        first = fixture.recall_prebinding[0]
        sparse = replace(first, participant_ordinal=1)
        duplicate = replace(
            fixture.recall_prebinding[1],
            provider_id=first.provider_id,
        )
        malformed = (
            (sparse,),
            (first, duplicate),
            fixture.observe_prebinding,
            list(fixture.recall_prebinding),
        )
        for selections in malformed:
            with (
                self.subTest(kind=type(selections).__name__),
                self.assertRaisesRegex(
                    _MemoryProfileScopedCallerUnavailable,
                    f"^{_UNAVAILABLE}$",
                ),
            ):
                _begin_memory_recall_profile_caller_construction(
                    outer_prebinding=fixture.outer_prebinding,
                    selections=selections,  # type: ignore[arg-type]
                )

        escaped = replace(first)
        exact_tuple = (escaped,)
        claim = _begin_recall(fixture, selections=exact_tuple)
        object.__setattr__(escaped, "participant_required", False)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            claim._revalidate_construction_evidence(
                outer_prebinding=fixture.outer_prebinding,
                selections=exact_tuple,
            )

    def test_finalization_rejects_mismatched_plan_selection_and_outer_requirement(self) -> None:
        fixture = self.fixture
        wrong_dependency = replace(
            fixture.recall_prebinding[0],
            dependency_id="fixture.memory.dependencies.wrong.v1",
        )
        selections = (wrong_dependency, fixture.recall_prebinding[1])
        claim = _begin_recall(fixture, selections=selections)
        lease = claim._begin_plan_admission(selections=selections)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        for selection in selections:
            lease._claim_selection_once(selection=selection)
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            lease._complete(plan=fixture.recall_plan)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim._revalidate_construction_evidence(
                outer_prebinding=fixture.outer_prebinding,
                selections=selections,
            )

        wrong_binding, wrong_scope = _outer_binding(
            fixture,
            recall_plan=fixture.recall_plan,
            observe_plan=fixture.observe_plan,
            runtime_requirement_digest=_OTHER_REQUIREMENT_DIGEST,
        )
        with self.assertRaisesRegex(
            _MemoryProfileScopedCallerUnavailable,
            f"^{_UNAVAILABLE}$",
        ):
            _finalize_memory_recall_profile_caller(
                claim=_admit_recall(fixture)[0],
                binding=wrong_binding,
                authority_scope=wrong_scope,
                plan=fixture.recall_plan,
            )

    def test_failed_or_successful_finalization_consumes_claim_exactly_once(self) -> None:
        fixture = self.fixture
        successful = _admit_recall(fixture)[0]
        _finalize_memory_recall_profile_caller(
            claim=successful,
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=successful,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

        failed = _admit_recall(fixture)[0]
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=failed,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.observe_plan,  # type: ignore[arg-type]
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            _finalize_memory_recall_profile_caller(
                claim=failed,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )

    def test_final_and_participant_seals_reject_replacements_and_revocation(self) -> None:
        fixture = self.fixture
        seal = _finalize_memory_recall_profile_caller(
            claim=_admit_recall(fixture)[0],
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        participant_seals = seal._ordered_participant_seals()
        equivalent_binding = AgentRunMemoryAwareBinding.from_payload(fixture.binding.payload)
        equivalent_authority = AgentRunMemoryAwareAuthorityScope.from_payload(
            fixture.authority_scope.payload
        )
        equivalent_plan = PreparedMemoryRecallPlan(
            caller_activation=fixture.agent_activation,
            participants=fixture.recall_plan.participants,
        )
        for binding, authority, plan in (
            (equivalent_binding, fixture.authority_scope, fixture.recall_plan),
            (fixture.binding, equivalent_authority, fixture.recall_plan),
            (fixture.binding, fixture.authority_scope, equivalent_plan),
        ):
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                seal._revalidate_caller_and_seal_structure(
                    binding=binding,
                    authority_scope=authority,
                    plan=plan,
                )

        first = participant_seals[0]
        equivalent_participant = replace(fixture.recall_plan.participants[0])
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            first._revalidate_owner_and_participant_structure(
                caller_seal=seal,
                participant=equivalent_participant,
            )
        first._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            first._revalidate_owner_and_participant_structure(
                caller_seal=seal,
                participant=fixture.recall_plan.participants[0],
            )
        participant_seals[1]._revalidate_owner_and_participant_structure(
            caller_seal=seal,
            participant=fixture.recall_plan.participants[1],
        )
        seal._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            participant_seals[1]._revalidate_owner_and_participant_structure(
                caller_seal=seal,
                participant=fixture.recall_plan.participants[1],
            )

        claim = _admit_recall(fixture)[0]
        claim_owned_seal = _finalize_memory_recall_profile_caller(
            claim=claim,
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        claim_owned_participant = claim_owned_seal._ordered_participant_seals()[0]
        claim._revoke()
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim_owned_seal._revalidate_caller_and_seal_structure(
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.recall_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            claim_owned_participant._revalidate_owner_and_participant_structure(
                caller_seal=claim_owned_seal,
                participant=fixture.recall_plan.participants[0],
            )

    def test_revalidation_racing_claim_revocation_fails_closed(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_evidence = profile_scoped_callers._revalidate_caller_evidence

        def pause_revalidation(**arguments: object) -> None:
            barrier.wait()
            barrier.wait()
            revalidate_evidence(**arguments)  # type: ignore[arg-type]

        def revalidate_in_thread() -> None:
            try:
                claim._revalidate_construction_evidence(**_recall_begin_arguments(fixture))
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=revalidate_in_thread, daemon=True)
        with patch.object(
            profile_scoped_callers,
            "_revalidate_caller_evidence",
            side_effect=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            claim._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)

    def test_bound_activation_revalidation_racing_lease_revocation_fails_closed(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_activation = (
            _AgentRunMemoryAwareOuterPrebinding._revalidate_memory_plan_caller_activation
        )

        def pause_revalidation(
            outer: _AgentRunMemoryAwareOuterPrebinding,
            caller_activation: ActivatedPluginManifestDigest,
        ) -> None:
            barrier.wait()
            barrier.wait()
            revalidate_activation(outer, caller_activation)

        def revalidate_in_thread() -> None:
            try:
                lease._revalidate_bound_caller_activation(
                    caller_activation=fixture.agent_activation
                )
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=revalidate_in_thread, daemon=True)
        with patch.object(
            _AgentRunMemoryAwareOuterPrebinding,
            "_revalidate_memory_plan_caller_activation",
            new=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            lease._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._claim_selection_once(selection=fixture.recall_prebinding[0])

    def test_selection_claim_racing_outer_revocation_fails_before_consumption(self) -> None:
        fixture = self.fixture
        outer = _new_outer_prebinding(fixture)
        claim = _begin_memory_recall_profile_caller_construction(
            outer_prebinding=outer,
            selections=fixture.recall_prebinding,
        )
        lease = claim._begin_plan_admission(selections=fixture.recall_prebinding)
        lease._bind_caller_activation(caller_activation=fixture.agent_activation)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_activation = (
            _AgentRunMemoryAwareOuterPrebinding._revalidate_memory_plan_caller_activation
        )

        def pause_revalidation(
            candidate: _AgentRunMemoryAwareOuterPrebinding,
            caller_activation: ActivatedPluginManifestDigest,
        ) -> None:
            if candidate is outer:
                barrier.wait()
                barrier.wait()
            revalidate_activation(candidate, caller_activation)

        def claim_in_thread() -> None:
            try:
                lease._claim_selection_once(selection=fixture.recall_prebinding[0])
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=claim_in_thread, daemon=True)
        with patch.object(
            _AgentRunMemoryAwareOuterPrebinding,
            "_revalidate_memory_plan_caller_activation",
            new=pause_revalidation,
        ):
            thread.start()
            barrier.wait()
            outer._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            lease._claim_selection_once(selection=fixture.recall_prebinding[0])

    def test_joint_finalization_racing_revocation_revokes_both_lanes(self) -> None:
        fixture = self.fixture
        recall_claim = _admit_recall(fixture)[0]
        observe_claim = _admit_observe(fixture)[0]
        barrier = Barrier(2, timeout=10)
        results: list[
            tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]
        ] = []
        errors: list[BaseException] = []
        captured_observe_seals: list[_FinalizedMemoryObserveCallerSeal] = []
        validate_final_plan = profile_scoped_callers._validate_final_plan
        finalize_observe = profile_scoped_callers._finalize_memory_observe_profile_caller

        def pause_observe_validation(**arguments: object) -> None:
            if arguments["plan"] is fixture.observe_plan:
                barrier.wait()
                barrier.wait()
            validate_final_plan(**arguments)  # type: ignore[arg-type]

        def capture_observe_seal(**arguments: object) -> _FinalizedMemoryObserveCallerSeal:
            seal = finalize_observe(**arguments)  # type: ignore[arg-type]
            captured_observe_seals.append(seal)
            return seal

        def finalize_in_thread() -> None:
            try:
                results.append(
                    _finalize_memory_profile_scoped_callers(
                        recall_claim=recall_claim,
                        observe_claim=observe_claim,
                        binding=fixture.binding,
                        authority_scope=fixture.authority_scope,
                        recall_plan=fixture.recall_plan,
                        observe_plan=fixture.observe_plan,
                    )
                )
            except BaseException as error:
                errors.append(error)

        thread = Thread(target=finalize_in_thread, daemon=True)
        with (
            patch.object(
                profile_scoped_callers,
                "_validate_final_plan",
                side_effect=pause_observe_validation,
            ),
            patch.object(
                profile_scoped_callers,
                "_finalize_memory_observe_profile_caller",
                side_effect=capture_observe_seal,
            ),
        ):
            thread.start()
            barrier.wait()
            recall_claim._revoke()
            barrier.wait()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [])
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), _MemoryProfileScopedCallerUnavailable)
        self.assertEqual(len(captured_observe_seals), 1)
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            captured_observe_seals[0]._revalidate_caller_and_seal_structure(
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                plan=fixture.observe_plan,
            )
        with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
            observe_claim._revalidate_construction_evidence(**_observe_begin_arguments(fixture))

    def test_claims_and_seals_are_repr_hidden_noncopyable_and_nonserializable(self) -> None:
        fixture = self.fixture
        claim, lease = _admit_recall(fixture)
        seal = _finalize_memory_recall_profile_caller(
            claim=claim,
            binding=fixture.binding,
            authority_scope=fixture.authority_scope,
            plan=fixture.recall_plan,
        )
        participant = seal._ordered_participant_seals()[0]
        for value in (claim, lease, seal, participant):
            rendered = repr(value)
            self.assertNotIn(_AGENT_PROVIDER_ID, rendered)
            self.assertNotIn(_AGENT_PLUGIN_ID, rendered)
            self.assertNotIn("sha256:", rendered)
            self.assertNotIn("0x", rendered)
            self.assertFalse(hasattr(value, "__dict__"))
            with self.assertRaises(TypeError):
                copy.copy(value)
            with self.assertRaises(TypeError):
                copy.deepcopy(value)
            with self.assertRaises(TypeError):
                pickle.dumps(value)
            with self.assertRaises(TypeError):
                json.dumps(value)

    def test_module_boundary_is_private_exact_typed_and_effect_free(self) -> None:
        source = PROFILE_SCOPED_CALLERS_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        all_assignment = next(
            node
            for node in tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__all__"
        )
        self.assertEqual(ast.literal_eval(all_assignment.value), ())
        self.assertEqual(
            tuple(
                node.name
                for node in tree.body
                if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("_")
            ),
            (),
        )

        type_checking_block = next(
            node
            for node in tree.body
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        )
        activation_type_imports = tuple(
            node
            for node in type_checking_block.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.app.services.plugin_runtime"
        )
        self.assertEqual(len(activation_type_imports), 1)
        allowed_activation_type_import = activation_type_imports[0]
        self.assertEqual(
            tuple((alias.name, alias.asname) for alias in allowed_activation_type_import.names),
            (
                ("ActivatedPluginManifestDigest", None),
                ("MountedPluginRuntime", None),
            ),
        )

        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        expected_entrypoints = {
            "_begin_memory_recall_profile_caller_construction": (
                (
                    (
                        "outer_prebinding",
                        "_AgentRunMemoryAwareOuterPrebinding",
                    ),
                    (
                        "selections",
                        "tuple[_MemoryRecallPrebindingSelection, ...]",
                    ),
                ),
                "_MemoryRecallProfileCallerConstructionClaim",
            ),
            "_begin_memory_observe_profile_caller_construction": (
                (
                    (
                        "outer_prebinding",
                        "_AgentRunMemoryAwareOuterPrebinding",
                    ),
                    (
                        "selections",
                        "tuple[_MemoryObservePrebindingSelection, ...]",
                    ),
                ),
                "_MemoryObserveProfileCallerConstructionClaim",
            ),
            "_finalize_memory_profile_scoped_callers": (
                (
                    (
                        "recall_claim",
                        "_MemoryRecallProfileCallerConstructionClaim",
                    ),
                    (
                        "observe_claim",
                        "_MemoryObserveProfileCallerConstructionClaim",
                    ),
                    ("binding", "AgentRunMemoryAwareBinding"),
                    ("authority_scope", "AgentRunMemoryAwareAuthorityScope"),
                    ("recall_plan", "PreparedMemoryRecallPlan"),
                    ("observe_plan", "PreparedMemoryObservePlan"),
                ),
                "tuple[_FinalizedMemoryRecallCallerSeal, _FinalizedMemoryObserveCallerSeal]",
            ),
        }
        for function_name, (expected_parameters, expected_return) in expected_entrypoints.items():
            with self.subTest(function_name=function_name):
                function = functions[function_name]
                self.assertIs(type(function), ast.FunctionDef)
                self.assertEqual(function.args.posonlyargs, [])
                self.assertEqual(function.args.args, [])
                self.assertIsNone(function.args.vararg)
                self.assertIsNone(function.args.kwarg)
                self.assertEqual(
                    tuple(
                        (argument.arg, ast.unparse(argument.annotation))
                        for argument in function.args.kwonlyargs
                    ),
                    expected_parameters,
                )
                self.assertEqual(function.args.kw_defaults, [None] * len(expected_parameters))
                self.assertIsNotNone(function.returns)
                assert function.returns is not None
                self.assertEqual(ast.unparse(function.returns), expected_return)

        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        expected_methods = {
            ("_MemoryRecallProfileCallerConstructionClaim", "_begin_plan_admission"): (
                (("selections", "tuple[_MemoryRecallPrebindingSelection, ...]"),),
                "_MemoryRecallProfilePlanAdmissionLease",
            ),
            ("_MemoryObserveProfileCallerConstructionClaim", "_begin_plan_admission"): (
                (("selections", "tuple[_MemoryObservePrebindingSelection, ...]"),),
                "_MemoryObserveProfilePlanAdmissionLease",
            ),
            ("_ProfilePlanAdmissionLease", "_bind_caller_activation"): (
                (("caller_activation", "ActivatedPluginManifestDigest"),),
                "None",
            ),
            ("_ProfilePlanAdmissionLease", "_bind_exact_mounted_runtime"): (
                (
                    ("mounted_runtime", "MountedPluginRuntime"),
                    ("app_home", "Path"),
                    ("source_roots", "tuple[Path, ...]"),
                ),
                "ActivatedPluginManifestDigest",
            ),
            ("_ProfilePlanAdmissionLease", "_revalidate_bound_caller_activation"): (
                (("caller_activation", "ActivatedPluginManifestDigest"),),
                "None",
            ),
            ("_ProfilePlanAdmissionLease", "_revalidate_exact_mounted_runtime"): (
                (
                    ("mounted_runtime", "MountedPluginRuntime"),
                    ("app_home", "Path"),
                    ("source_roots", "tuple[Path, ...]"),
                ),
                "ActivatedPluginManifestDigest",
            ),
            ("_ProfilePlanAdmissionLease", "_revalidate_exact_selections"): (
                (
                    (
                        "selections",
                        "tuple[_MemoryRecallPrebindingSelection, ...] | "
                        "tuple[_MemoryObservePrebindingSelection, ...]",
                    ),
                ),
                "None",
            ),
            ("_ProfilePlanAdmissionLease", "_revoke"): ((), "None"),
            ("_MemoryRecallProfilePlanAdmissionLease", "_claim_selection_once"): (
                (("selection", "_MemoryRecallPrebindingSelection"),),
                "_MemoryRecallPrebindingSelection",
            ),
            ("_MemoryRecallProfilePlanAdmissionLease", "_complete"): (
                (("plan", "PreparedMemoryRecallPlan"),),
                "None",
            ),
            ("_MemoryObserveProfilePlanAdmissionLease", "_claim_selection_once"): (
                (("selection", "_MemoryObservePrebindingSelection"),),
                "_MemoryObservePrebindingSelection",
            ),
            ("_MemoryObserveProfilePlanAdmissionLease", "_complete"): (
                (("plan", "PreparedMemoryObservePlan"),),
                "None",
            ),
        }
        for (class_name, method_name), (
            expected_parameters,
            expected_return,
        ) in expected_methods.items():
            with self.subTest(class_name=class_name, method_name=method_name):
                method = next(
                    node
                    for node in classes[class_name].body
                    if isinstance(node, ast.FunctionDef) and node.name == method_name
                )
                self.assertEqual(
                    tuple(argument.arg for argument in method.args.args),
                    ("self",),
                )
                self.assertIsNone(method.args.vararg)
                self.assertIsNone(method.args.kwarg)
                self.assertEqual(
                    tuple(
                        (argument.arg, ast.unparse(argument.annotation))
                        for argument in method.args.kwonlyargs
                    ),
                    expected_parameters,
                )
                self.assertEqual(method.args.kw_defaults, [None] * len(expected_parameters))
                self.assertIsNotNone(method.returns)
                assert method.returns is not None
                self.assertEqual(ast.unparse(method.returns), expected_return)

        forbidden_import_prefixes = (
            "sqlite3",
            "branespace.data_layer",
            "branespace.app.services.plugin_runtime",
            "branespace.app.services.memory_provider_databases",
            "branespace.app.services.memory_operations.database_facets",
            "branespace.kernel.services.secrets",
        )
        forbidden_identifier_fragments = (
            "callback",
            "content",
            "database",
            "handler",
            "host_identity",
            "mounted_runtime",
            "prompt",
            "request",
            "text_inputs",
        )
        forbidden_calls = {
            "append_event",
            "commit",
            "connect",
            "execute",
            "executemany",
            "grant",
            "handler",
            "invoke_capability_provider",
            "invoke_prepared_capability_provider",
            "invoke_provider_handler",
            "open",
            "resolve_secret",
            "rollback",
        }
        exact_mounted_runtime_method_lines = {
            line
            for method_name in (
                "_bind_exact_mounted_runtime",
                "_revalidate_exact_mounted_runtime",
            )
            for method in classes["_ProfilePlanAdmissionLease"].body
            if isinstance(method, ast.FunctionDef) and method.name == method_name
            for line in range(method.lineno, (method.end_lineno or method.lineno) + 1)
        }
        offenders: list[str] = []
        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_names = (node.module, *(alias.name for alias in node.names))
            for imported_name in imported_names:
                if node is not allowed_activation_type_import and imported_name.startswith(
                    forbidden_import_prefixes
                ):
                    offenders.append(f"imports {imported_name} on line {node.lineno}")
            identifier: str | None = None
            if isinstance(node, ast.Name):
                identifier = node.id
            elif isinstance(node, ast.Attribute):
                identifier = node.attr
            elif isinstance(node, ast.arg):
                identifier = node.arg
            if identifier is not None:
                matched_fragments = tuple(
                    fragment
                    for fragment in forbidden_identifier_fragments
                    if fragment in identifier.casefold()
                )
                if not (
                    matched_fragments == ("mounted_runtime",)
                    and node.lineno in exact_mounted_runtime_method_lines
                ):
                    for _fragment in matched_fragments:
                        offenders.append(f"references {identifier} on line {node.lineno}")
            if isinstance(node, ast.Call):
                callee_name = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else node.func.attr
                    if isinstance(node.func, ast.Attribute)
                    else None
                )
                if callee_name in forbidden_calls:
                    offenders.append(f"calls {callee_name} on line {node.lineno}")
        self.assertEqual(offenders, [])


def _build_fixture(
    root: Path,
    *,
    activate_memory_steward: bool = False,
    with_memory_provider_databases: bool = False,
) -> _Fixture:
    memory = _build_memory_plan_fixture(
        root,
        activate_steward=activate_memory_steward,
        with_provider_databases=with_memory_provider_databases,
    )
    _write_outer_plugins(memory.source_root)
    for plugin_id in (_MODEL_PLUGIN_ID, _AGENT_PLUGIN_ID):
        install_enable_activate_plugin(memory.app_home, plugin_id, memory.source_root)
    runtime = load_plugin_runtime_providers(
        home=memory.app_home,
        plugin_source_roots=(memory.source_root,),
    )
    mounted_runtime = mount_plugin_runtime(
        home=memory.app_home,
        loading_result=runtime,
        source_roots=(memory.source_root,),
    )
    outer_prebinding = _prepare_agent_run_memory_aware_outer_prebinding(
        home=memory.app_home,
        plugin_source_roots=(memory.source_root,),
        mounted_runtime=mounted_runtime,
        agent_provider_id=_AGENT_PROVIDER_ID,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_id=_MODEL_ID,
    )
    agent_activation = _activation(runtime, _AGENT_PLUGIN_ID)
    model_activation = _activation(runtime, _MODEL_PLUGIN_ID)
    requirement = next(
        item
        for item in runtime.agent_run_memory_aware_requirements
        if item.provider_id == _AGENT_PROVIDER_ID
    )
    current_memory = replace(memory, runtime=runtime)
    recall_source = _prepare_recall_plan(
        current_memory,
        (
            _recall_selection(current_memory, provider_number=1, ordinal=0),
            _recall_selection(current_memory, provider_number=2, ordinal=1, required=False),
        ),
    )
    observe_source = _prepare_observe_plan(
        current_memory,
        (
            _observe_selection(current_memory, provider_number=2, ordinal=0, required=False),
            _observe_selection(current_memory, provider_number=1, ordinal=1),
        ),
    )
    recall_plan = _retarget_recall_plan(recall_source, agent_activation)
    observe_plan = _retarget_observe_plan(observe_source, agent_activation)
    recall_prebinding = tuple(
        _MemoryRecallPrebindingSelection(
            provider_id=participant.selection.provider_id,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency_id=participant.selection.dependency.dependency_id,
        )
        for participant in recall_plan.participants
    )
    observe_prebinding = tuple(
        _MemoryObservePrebindingSelection(
            provider_id=participant.selection.provider_id,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency_id=participant.selection.dependency.dependency_id,
            retention_inference=participant.selection.dependency.retention_inference,
        )
        for participant in observe_plan.participants
    )
    partial = _Fixture(
        memory=current_memory,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        outer_prebinding=outer_prebinding,
        agent_activation=agent_activation,
        model_activation=model_activation,
        requirement=requirement,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
        recall_prebinding=recall_prebinding,
        observe_prebinding=observe_prebinding,
        binding=None,  # type: ignore[arg-type]
        authority_scope=None,  # type: ignore[arg-type]
    )
    binding, authority_scope = _outer_binding(
        partial,
        recall_plan=recall_plan,
        observe_plan=observe_plan,
    )
    return replace(partial, binding=binding, authority_scope=authority_scope)


def _write_outer_plugins(source_root: Path) -> None:
    core_models_dir = source_root / "core.models"
    core_models_dir.mkdir(parents=True)
    shutil.copy2(CORE_MODELS_MANIFEST, core_models_dir / "plugin.json")
    contract_reference = {
        "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_INFER_CONTRACT_ID,
        "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
    }
    agent_dir = source_root / "memory_profile_agent"
    agent_dir.mkdir(parents=True)
    _write_json(
        agent_dir / "plugin.json",
        _base_manifest(
            plugin_id=_AGENT_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [{"name": "agent.run", "risk_class": "high"}],
                "requires": [MODEL_INFER_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": MODEL_INFER_CAPABILITY_NAME,
                        "accepts": [contract_reference],
                    }
                ],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (agent_dir / "runtime.py").write_text(
        f"""async def handle(request, context):
    raise AssertionError("agent handler must not be called")


def register(context):
    context.provide_capability(
        provider_id={_AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
        handler=handle,
    )
    context.declare_agent_run_memory_aware_requirement(
        provider_id={_AGENT_PROVIDER_ID!r},
    )
""",
        encoding="utf-8",
    )

    model_dir = source_root / "memory_profile_model"
    model_dir.mkdir(parents=True)
    _write_json(
        model_dir / "plugin.json",
        _base_manifest(
            plugin_id=_MODEL_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": MODEL_INFER_CAPABILITY_NAME,
                        "risk_class": "high",
                        "contract_references": [contract_reference],
                    }
                ],
                "requires": [],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (model_dir / "runtime.py").write_text(
        f"""async def handle(request, context):
    raise AssertionError("model handler must not be called")


def register(context):
    context.provide_capability(
        provider_id={_MODEL_PROVIDER_ID!r},
        capability_name="model.infer",
        risk_class="high",
        handler=handle,
    )
    context.declare_model_inference_authority(
        provider_id={_MODEL_PROVIDER_ID!r},
        provider_class={PROVIDER_CLASS_DETERMINISTIC_TEST!r},
        data_egress_class={DATA_EGRESS_CLASS_NONE!r},
    )
    context.declare_provider_contract(
        provider_id={_MODEL_PROVIDER_ID!r},
        steward_plugin_id={MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_INFER_CONTRACT_ID!r},
        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},
    )
""",
        encoding="utf-8",
    )


def _retarget_recall_plan(
    source: PreparedMemoryRecallPlan,
    agent_activation: ActivatedPluginManifestDigest,
) -> PreparedMemoryRecallPlan:
    participants: list[PreparedMemoryRecallParticipant] = []
    for participant in source.participants:
        binding = derive_memory_recall_binding(
            caller_activation=agent_activation,
            provider=participant.provider,
            provider_activation=participant.provider_activation,
            provider_contract=participant.provider_contract,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency=participant.selection.dependency,
        )
        participants.append(
            PreparedMemoryRecallParticipant(
                selection=participant.selection,
                caller_activation=agent_activation,
                provider=participant.provider,
                provider_activation=participant.provider_activation,
                provider_contract=participant.provider_contract,
                provider_load_result=participant.provider_load_result,
                handler=participant.handler,
                binding=binding,
                authority_scope=MemoryRecallAuthorityScope.from_binding(binding),
            )
        )
    return PreparedMemoryRecallPlan(
        caller_activation=agent_activation,
        participants=tuple(participants),
    )


def _retarget_observe_plan(
    source: PreparedMemoryObservePlan,
    agent_activation: ActivatedPluginManifestDigest,
) -> PreparedMemoryObservePlan:
    participants: list[PreparedMemoryObserveParticipant] = []
    for participant in source.participants:
        binding = derive_memory_observe_binding(
            caller_activation=agent_activation,
            provider=participant.provider,
            provider_activation=participant.provider_activation,
            provider_contract=participant.provider_contract,
            participant_ordinal=participant.selection.participant_ordinal,
            participant_required=participant.selection.participant_required,
            memory_scope=participant.selection.memory_scope,
            recipient=participant.selection.recipient,
            downstream_flow=participant.selection.downstream_flow,
            policy=participant.selection.policy,
            limits=participant.selection.limits,
            dependency=participant.selection.dependency,
        )
        participants.append(
            PreparedMemoryObserveParticipant(
                selection=participant.selection,
                caller_activation=agent_activation,
                provider=participant.provider,
                provider_activation=participant.provider_activation,
                provider_contract=participant.provider_contract,
                provider_load_result=participant.provider_load_result,
                handler=participant.handler,
                binding=binding,
                authority_scope=MemoryObserveAuthorityScope.from_binding(binding),
            )
        )
    return PreparedMemoryObservePlan(
        caller_activation=agent_activation,
        participants=tuple(participants),
    )


def _outer_binding(
    fixture: _Fixture,
    *,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    runtime_requirement_digest: str | None = None,
) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=_MODEL_PROVIDER_ID,
        provider_plugin_id=_MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_id=_MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
    )
    binding = AgentRunMemoryAwareBinding.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        agent_activated_manifest_digest=fixture.agent_activation.manifest_digest,
        agent_runtime_artifact_revision=fixture.agent_activation.runtime_artifact_revision,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_provider_plugin_id=_MODEL_PLUGIN_ID,
        model_activated_manifest_digest=fixture.model_activation.manifest_digest,
        model_runtime_artifact_revision=fixture.model_activation.runtime_artifact_revision,
        model_provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_data_egress_class=DATA_EGRESS_CLASS_NONE,
        model_connection_type_id=None,
        selected_model_id=_MODEL_ID,
        model_authority_scope_digest=model_scope.digest,
        memory_recall_bindings=tuple(
            participant.binding for participant in recall_plan.participants
        ),
        memory_observe_bindings=tuple(
            participant.binding for participant in observe_plan.participants
        ),
        runtime_requirement_digest=(
            fixture.requirement.digest
            if runtime_requirement_digest is None
            else runtime_requirement_digest
        ),
    )
    authority_scope = AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=_AGENT_PROVIDER_ID,
        agent_provider_plugin_id=_AGENT_PLUGIN_ID,
        model_authority_scope=model_scope,
        binding=binding,
    )
    return binding, authority_scope


def _new_outer_prebinding(fixture: _Fixture) -> _AgentRunMemoryAwareOuterPrebinding:
    return _prepare_agent_run_memory_aware_outer_prebinding(
        home=fixture.memory.app_home,
        plugin_source_roots=(fixture.memory.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        agent_provider_id=_AGENT_PROVIDER_ID,
        model_provider_id=_MODEL_PROVIDER_ID,
        model_id=_MODEL_ID,
    )


def _activation(
    runtime: PluginRuntimeLoadingResult,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    return next(item for item in runtime.activated_manifest_digests if item.plugin_id == plugin_id)


def _recall_begin_arguments(fixture: _Fixture) -> dict[str, object]:
    return {
        "outer_prebinding": fixture.outer_prebinding,
        "selections": fixture.recall_prebinding,
    }


def _observe_begin_arguments(fixture: _Fixture) -> dict[str, object]:
    return {
        "outer_prebinding": fixture.outer_prebinding,
        "selections": fixture.observe_prebinding,
    }


def _begin_recall(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryRecallPrebindingSelection, ...] | None = None,
) -> _MemoryRecallProfileCallerConstructionClaim:
    return _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=fixture.recall_prebinding if selections is None else selections,
    )


def _begin_observe(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryObservePrebindingSelection, ...] | None = None,
) -> _MemoryObserveProfileCallerConstructionClaim:
    return _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=fixture.observe_prebinding if selections is None else selections,
    )


def _admit_recall(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryRecallPrebindingSelection, ...] | None = None,
    plan: PreparedMemoryRecallPlan | None = None,
) -> tuple[
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryRecallProfilePlanAdmissionLease,
]:
    exact_selections = fixture.recall_prebinding if selections is None else selections
    exact_plan = fixture.recall_plan if plan is None else plan
    claim = _begin_recall(fixture, selections=exact_selections)
    lease = claim._begin_plan_admission(selections=exact_selections)
    lease._bind_caller_activation(caller_activation=exact_plan.caller_activation)
    for selection in exact_selections:
        lease._claim_selection_once(selection=selection)
    lease._complete(plan=exact_plan)
    return claim, lease


def _admit_observe(
    fixture: _Fixture,
    *,
    selections: tuple[_MemoryObservePrebindingSelection, ...] | None = None,
    plan: PreparedMemoryObservePlan | None = None,
) -> tuple[
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryObserveProfilePlanAdmissionLease,
]:
    exact_selections = fixture.observe_prebinding if selections is None else selections
    exact_plan = fixture.observe_plan if plan is None else plan
    claim = _begin_observe(fixture, selections=exact_selections)
    lease = claim._begin_plan_admission(selections=exact_selections)
    lease._bind_caller_activation(caller_activation=exact_plan.caller_activation)
    for selection in exact_selections:
        lease._claim_selection_once(selection=selection)
    lease._complete(plan=exact_plan)
    return claim, lease


def _total_memory_provider_calls(fixture: _Fixture) -> int:
    return sum(
        len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
        for path in fixture.memory.call_logs
    )


if __name__ == "__main__":
    unittest.main()
