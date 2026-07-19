from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Barrier, Thread
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.services.agent_runs.memory_aware_bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.memory_operations import active_generation_pins
from branespace.app.services.memory_operations import plans as memory_plans
from branespace.app.services.memory_operations.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory_operations.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory_operations.profile_scoped_callers import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryProfileScopedCallerUnavailable,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.model_inference.bindings import (
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    MemoryActiveGenerationPinResolverReference,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    handler_ready_active_capabilities,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_settings import replace_plugin_settings
from branespace.data_layer.sqlite.plugins.provider_database import (
    MemoryProviderDatabaseUnavailable,
)
from branespace.kernel.domain.capability_contracts import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    capability_contract_digest,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import PluginManifest
from tests import test_memory_active_generation_pin_materialization as pin_fixtures
from tests import test_memory_operation_plan_dependencies as dependency_fixtures
from tests import test_memory_operation_plans as plan_fixtures
from tests import test_memory_profile_scoped_caller_evidence as profile_fixtures
from tests.test_capability_admission_inspection import install_enable_activate_plugin

_GENERIC_SOURCE_HASHES = {
    "_admit_memory_recall_plan": (
        "38b5e13e36b9af551b01810f94cdc12c78ece7aec7b83357dc7c83645adfacf9"
    ),
    "_admit_memory_observe_plan": (
        "48d71028004181169fb9a0c31aaaf517758a62851c2df8bcfa22a6129fb48cff"
    ),
    "_admit_memory_recall_participant": (
        "65be7e8e4979ea5a175efce4c60d81d64b1f38a3baeb2199dc074da4ecf422e9"
    ),
    "_admit_memory_observe_participant": (
        "86491863c5ff6048b58f24329adabd0fcdb22daf003b7398604acdad2b2f8f0e"
    ),
    "_resolve_prebinding_runtime_evidence": (
        "4d9f7cf57382525cd3cb05527f9738b22948764d9d77022a412baf3c3c5d2c6d"
    ),
    "_materialize_memory_recall_participant": (
        "4bc1c23c8e79c883e73387e12da2adcf3d10d3f10e7eac71fb132ea098be4a52"
    ),
    "_materialize_memory_observe_participant": (
        "32d7e568022cba9e3c751cbfcc49d26fa15bd2c9f47352d81f053e1defb41d43"
    ),
    "_certify_unpinned_memory_recall_participant": (
        "d9e7321e34b97e2fb22c475163b0787c7146b5267cc480d73a86ffb3cf47f439"
    ),
    "_certify_unpinned_memory_observe_participant": (
        "5460a23f78b2aa89fe2ad2a8b8e028cd6de58b62506677205a5a77dc68826d7e"
    ),
    "_resolve_active_generation_pin": (
        "2a487e7b7cd558096447d4fc9a89bfd2e6a7131009e2148875b4eb0496235270"
    ),
}

_PERSISTENCE_ADMITTED_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_NO_PERSISTENCE_POLICY_ID = "agent.memory_policy.no_persistence.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"


@dataclass(frozen=True, slots=True)
class _ProfilePinFixture:
    pin: pin_fixtures._Fixture
    runtime: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding
    agent_activation: ActivatedPluginManifestDigest


class _FatalProbe(BaseException):
    pass


class _HostileResolverNoise:
    def __getattribute__(self, _name: str) -> object:
        raise AssertionError("unrelated resolver identity must not be inspected")

    def __eq__(self, _other: object) -> bool:
        raise AssertionError("unrelated resolver equality must not be invoked")


class _LoggedResolverNoise:
    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> object:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_resolver_noise"


class _LoggedRuntimePropertyNoise:
    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def _read(self, field_name: str) -> str:
        self._calls.append(field_name)
        return "ai.branespace.fixture.dynamic_runtime_noise"

    @property
    def plugin_id(self) -> str:
        return self._read("plugin_id")

    @property
    def provider_id(self) -> str:
        return self._read("provider_id")

    @property
    def provider_plugin_id(self) -> str:
        return self._read("provider_plugin_id")

    @property
    def capability_name(self) -> str:
        return self._read("capability_name")

    @property
    def steward_plugin_id(self) -> str:
        return self._read("steward_plugin_id")

    @property
    def contract_id(self) -> str:
        return self._read("contract_id")

    @property
    def contract_digest(self) -> str:
        return self._read("contract_digest")


class _LoggedRuntimeGetattributeNoise:
    def __init__(self, calls: list[str]) -> None:
        object.__setattr__(self, "_calls", calls)

    def __getattribute__(self, field_name: str) -> object:
        calls = object.__getattribute__(self, "_calls")
        calls.append(field_name)
        return "ai.branespace.fixture.dynamic_runtime_noise"


@dataclass(frozen=True, slots=True)
class _DriftControl:
    mutate: Callable[[], None]
    restore: Callable[[], None]


class MemoryProfileScopedPlanAdmissionTests(unittest.TestCase):
    def test_zero_lane_plans_use_exact_caller_without_touching_memory_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            recall_claim = _begin_memory_recall_profile_caller_construction(
                outer_prebinding=fixture.outer_prebinding,
                selections=(),
            )
            observe_claim = _begin_memory_observe_profile_caller_construction(
                outer_prebinding=fixture.outer_prebinding,
                selections=(),
            )
            recall_lease = recall_claim._begin_plan_admission(selections=())
            observe_lease = observe_claim._begin_plan_admission(selections=())

            forbidden = AssertionError("zero lanes must not inspect Memory services")
            with (
                patch.object(
                    active_generation_pins,
                    "_profile_memory_route_source_evidence",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "_exact_memory_profile_pin_resolver_or_none",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "_prepare_memory_active_generation_pin_database",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "resolve_activated_plugin_settings_schema",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "get_plugin_settings",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "_resolve_profile_scoped_model_embedding_operation_binding",
                    side_effect=forbidden,
                ),
                patch.object(active_generation_pins, "uuid4", side_effect=forbidden),
            ):
                recall = _admit_memory_recall_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=(),
                    ),
                    admission_lease=recall_lease,
                )
                observe = _admit_memory_observe_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryObservePrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=(),
                    ),
                    admission_lease=observe_lease,
                )

            self.assertIs(recall.plan.caller_activation, fixture.agent_activation)
            self.assertIs(observe.plan.caller_activation, fixture.agent_activation)
            self.assertEqual(recall.lanes, ())
            self.assertEqual(observe.lanes, ())
            self.assertEqual(profile_fixtures._total_memory_provider_calls(fixture), 0)
            recall._revoke()
            observe._revoke()

    def test_nonempty_plan_requires_the_exact_prebound_selection_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = _profile_recall_selections(fixture)
            claim = _begin_memory_recall_profile_caller_construction(
                outer_prebinding=fixture.outer_prebinding,
                selections=selections,
            )
            lease = claim._begin_plan_admission(selections=selections)
            copied_tuple = tuple(list(selections))
            self.assertIsNot(copied_tuple, selections)

            with (
                patch.object(active_generation_pins, "uuid4") as nonce_allocator,
                patch.object(
                    active_generation_pins,
                    "_profile_memory_route_source_evidence",
                ) as route_source,
                self.assertRaises(_MemoryActiveGenerationPinUnavailable),
            ):
                _admit_memory_recall_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=copied_tuple,
                    ),
                    admission_lease=lease,
                )

            nonce_allocator.assert_not_called()
            route_source.assert_not_called()
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                lease._bind_caller_activation(caller_activation=fixture.agent_activation)

    def test_exact_second_mount_is_rejected_before_memory_route_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = _profile_recall_selections(fixture, count=1)
            claim = _begin_memory_recall_profile_caller_construction(
                outer_prebinding=fixture.outer_prebinding,
                selections=selections,
            )
            lease = claim._begin_plan_admission(selections=selections)
            second_mount = mount_plugin_runtime(
                home=fixture.memory.app_home,
                loading_result=fixture.runtime,
                source_roots=(fixture.memory.source_root,),
            )
            self.addCleanup(lambda: asyncio.run(second_mount.stop()))

            with (
                patch.object(
                    active_generation_pins,
                    "_profile_memory_route_source_evidence",
                ) as route_source,
                self.assertRaises(_MemoryActiveGenerationPinUnavailable),
            ):
                _admit_memory_recall_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=second_mount,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=selections,
                    ),
                    admission_lease=lease,
                )

            route_source.assert_not_called()
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                lease._bind_caller_activation(caller_activation=fixture.agent_activation)

    def test_all_operation_nonces_precede_the_first_selection_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = _profile_recall_selections(fixture)
            lease = _begin_profile_recall(fixture, selections)
            fixed = (
                UUID("11111111-1111-4111-8111-111111111111"),
                UUID("22222222-2222-4222-8222-222222222222"),
            )
            allocations = iter(fixed)
            events: list[str] = []
            original_claim = _MemoryRecallProfilePlanAdmissionLease._claim_selection_once

            def allocate_uuid() -> UUID:
                events.append("allocate")
                try:
                    return next(allocations)
                except StopIteration:
                    return uuid4()

            def claim_selection(
                owner: _MemoryRecallProfilePlanAdmissionLease,
                *,
                selection: _MemoryRecallPrebindingSelection,
            ) -> _MemoryRecallPrebindingSelection:
                events.append(f"claim:{selection.participant_ordinal}")
                return original_claim(owner, selection=selection)

            with (
                patch.object(active_generation_pins, "uuid4", side_effect=allocate_uuid),
                patch.object(
                    _MemoryRecallProfilePlanAdmissionLease,
                    "_claim_selection_once",
                    new=claim_selection,
                ),
            ):
                admitted = _admit_memory_recall_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=selections,
                    ),
                    admission_lease=lease,
                )

            self.assertEqual(events[:2], ["allocate", "allocate"])
            self.assertEqual(
                tuple(lane.operation_nonce for lane in admitted.lanes),
                tuple(str(value) for value in fixed),
            )
            self.assertEqual(profile_fixtures._total_memory_provider_calls(fixture), 0)
            admitted._revoke()

    def test_nonce_failure_revokes_before_any_selection_or_memory_route(self) -> None:
        for failure_kind in ("fatal", "duplicates"):
            with self.subTest(failure_kind=failure_kind), tempfile.TemporaryDirectory() as tmpdir:
                fixture = profile_fixtures._build_fixture(Path(tmpdir))
                selections = _profile_recall_selections(fixture)
                lease = _begin_profile_recall(fixture, selections)
                fatal = _FatalProbe("nonce allocation interruption")
                if failure_kind == "fatal":
                    nonce_patch = patch.object(
                        active_generation_pins,
                        "uuid4",
                        side_effect=fatal,
                    )
                else:
                    nonce_patch = patch.object(
                        active_generation_pins,
                        "uuid4",
                        return_value=UUID("11111111-1111-4111-8111-111111111111"),
                    )
                try:
                    with (
                        nonce_patch,
                        patch.object(
                            _MemoryRecallProfilePlanAdmissionLease,
                            "_claim_selection_once",
                        ) as selection_claim,
                        patch.object(
                            active_generation_pins,
                            "_profile_memory_route_source_evidence",
                        ) as route_source,
                    ):
                        if failure_kind == "fatal":
                            with self.assertRaises(_FatalProbe) as raised:
                                _admit_memory_recall_profile_plan(
                                    home=fixture.memory.app_home,
                                    plugin_source_roots=(fixture.memory.source_root,),
                                    mounted_runtime=fixture.mounted_runtime,
                                    prebinding_plan=_MemoryRecallPrebindingPlan(
                                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                                        selections=selections,
                                    ),
                                    admission_lease=lease,
                                )
                            self.assertIs(raised.exception, fatal)
                        else:
                            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                                _admit_memory_recall_profile_plan(
                                    home=fixture.memory.app_home,
                                    plugin_source_roots=(fixture.memory.source_root,),
                                    mounted_runtime=fixture.mounted_runtime,
                                    prebinding_plan=_MemoryRecallPrebindingPlan(
                                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                                        selections=selections,
                                    ),
                                    admission_lease=lease,
                                )
                        selection_claim.assert_not_called()
                        route_source.assert_not_called()
                finally:
                    asyncio.run(fixture.mounted_runtime.stop())

                with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                    lease._revalidate_bound_caller_activation(
                        caller_activation=fixture.agent_activation
                    )

    def test_concurrent_post_claim_mutation_uses_only_the_sealed_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = _profile_recall_selections(fixture, count=1)
            original_selection = selections[0]
            original_required = original_selection.participant_required
            lease = _begin_profile_recall(fixture, selections)
            barrier = Barrier(2, timeout=10)
            sealed: list[_MemoryRecallPrebindingSelection] = []
            lane_inputs: list[_MemoryRecallPrebindingSelection] = []
            admitted_lanes: list[object] = []
            original_claim = _MemoryRecallProfilePlanAdmissionLease._claim_selection_once
            original_admit = active_generation_pins._admit_memory_recall_profile_participant

            def claim_then_pause(
                owner: _MemoryRecallProfilePlanAdmissionLease,
                *,
                selection: _MemoryRecallPrebindingSelection,
            ) -> _MemoryRecallPrebindingSelection:
                snapshot = original_claim(owner, selection=selection)
                sealed.append(snapshot)
                barrier.wait()
                barrier.wait()
                return snapshot

            def mutate_original() -> None:
                barrier.wait()
                object.__setattr__(
                    original_selection,
                    "participant_required",
                    not original_required,
                )
                barrier.wait()

            def capture_lane(**kwargs: object):
                lane_inputs.append(kwargs["selection"])  # type: ignore[arg-type]
                admission = original_admit(**kwargs)  # type: ignore[arg-type]
                admitted_lanes.append(admission.lane)
                return admission

            thread = Thread(target=mutate_original, daemon=True)
            thread.start()
            with (
                patch.object(
                    _MemoryRecallProfilePlanAdmissionLease,
                    "_claim_selection_once",
                    new=claim_then_pause,
                ),
                patch.object(
                    active_generation_pins,
                    "_admit_memory_recall_profile_participant",
                    side_effect=capture_lane,
                ),
                self.assertRaises(_MemoryActiveGenerationPinUnavailable),
            ):
                _admit_memory_recall_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=selections,
                    ),
                    admission_lease=lease,
                )
            thread.join(timeout=10)

            self.assertFalse(thread.is_alive())
            self.assertEqual(len(sealed), 1)
            self.assertIsNot(sealed[0], original_selection)
            self.assertIs(lane_inputs[0], sealed[0])
            self.assertIs(sealed[0].participant_required, original_required)
            self.assertIs(original_selection.participant_required, not original_required)
            self.assertEqual(len(admitted_lanes), 1)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted_lanes[0]._claim._claim_for_semantic_invocation()  # type: ignore[attr-defined]

    def test_later_lane_base_exception_preserves_identity_and_revokes_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = _profile_recall_selections(fixture)
            lease = _begin_profile_recall(fixture, selections)
            original_admit = active_generation_pins._admit_memory_recall_profile_participant
            admitted_lanes: list[object] = []
            fatal = _FatalProbe("profile lane interruption")

            def admit_then_interrupt(**kwargs: object):
                if admitted_lanes:
                    raise fatal
                admission = original_admit(**kwargs)  # type: ignore[arg-type]
                admitted_lanes.append(admission.lane)
                return admission

            with (
                patch.object(
                    active_generation_pins,
                    "_admit_memory_recall_profile_participant",
                    side_effect=admit_then_interrupt,
                ),
                self.assertRaises(_FatalProbe) as raised,
            ):
                _admit_memory_recall_profile_plan(
                    home=fixture.memory.app_home,
                    plugin_source_roots=(fixture.memory.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryRecallPrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=selections,
                    ),
                    admission_lease=lease,
                )

            self.assertIs(raised.exception, fatal)
            self.assertEqual(len(admitted_lanes), 1)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                admitted_lanes[0]._claim._claim_for_semantic_invocation()  # type: ignore[attr-defined]
            with self.assertRaises(_MemoryProfileScopedCallerUnavailable):
                lease._revalidate_bound_caller_activation(
                    caller_activation=fixture.agent_activation
                )

    def test_private_resolver_selection_ignores_only_unrelated_noise(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            original_references = fixture.runtime.memory_active_generation_pin_resolvers
            dynamic_accesses: list[str] = []
            noise = MemoryActiveGenerationPinResolverReference(
                provider_id="ai.branespace.fixture.unrelated.recall",
                provider_plugin_id="ai.branespace.fixture.unrelated",
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                resolver=lambda _query, _context: None,
            )
            object.__setattr__(
                fixture.runtime,
                "memory_active_generation_pin_resolvers",
                (
                    _HostileResolverNoise(),
                    _LoggedResolverNoise(dynamic_accesses),
                    noise,
                    *original_references,
                ),
            )
            try:
                admitted = _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "memory_active_generation_pin_resolvers",
                    original_references,
                )

            self.assertIs(admitted.lanes[0].pin_state, _MemoryActiveGenerationPinState.EMPTY)
            admitted._revoke()
            self.assertEqual(dynamic_accesses, [])
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_wrong_type_exact_resolver_identity_denies_without_dynamic_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selected = _exact_resolver(fixture, pin_fixtures.RECALL_PROVIDER_ID)
            dynamic_accesses: list[str] = []

            class WrongTypeExactResolver(_LoggedResolverNoise):
                provider_id = selected.provider_id
                provider_plugin_id = selected.provider_plugin_id
                capability_name = selected.capability_name

            original_references = fixture.runtime.memory_active_generation_pin_resolvers
            object.__setattr__(
                fixture.runtime,
                "memory_active_generation_pin_resolvers",
                (WrongTypeExactResolver(dynamic_accesses), *original_references),
            )
            try:
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "memory_active_generation_pin_resolvers",
                    original_references,
                )

            self.assertEqual(dynamic_accesses, [])
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_no_persistence_observe_never_inspects_resolver_database_or_embedding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selection = replace(
                pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                participant_ordinal=0,
                policy=MemoryPolicyProfile(_NO_PERSISTENCE_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            )
            selections = (selection,)
            lease = _begin_pin_observe(fixture, selections)
            forbidden = AssertionError("no-persistence Observe crossed a forbidden facet")

            with (
                patch.object(
                    active_generation_pins,
                    "_exact_memory_profile_pin_resolver_or_none",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "_prepare_memory_profile_active_generation_pin_database",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "resolve_activated_plugin_settings_schema",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "get_plugin_settings",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_pins,
                    "_resolve_profile_scoped_model_embedding_operation_binding",
                    side_effect=forbidden,
                ),
            ):
                admitted = _admit_memory_observe_profile_plan(
                    home=fixture.pin.app_home,
                    plugin_source_roots=(fixture.pin.source_root,),
                    mounted_runtime=fixture.mounted_runtime,
                    prebinding_plan=_MemoryObservePrebindingPlan(
                        caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                        selections=selections,
                    ),
                    admission_lease=lease,
                )

            self.assertIs(type(admitted.lanes[0]), _CertifiedUnpinnedMemoryObserveParticipant)
            self.assertIsNone(admitted.plan.participants[0].selection.dependency.document_embedding)
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())
            admitted._revoke()

    def test_exact_memory_contract_route_ignores_only_distinct_sidecar_noise(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(
                Path(tmpdir),
                include_unrelated_recall_contract=True,
            )
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            original_sidecars = fixture.runtime.provider_contract_sidecars
            same_route = tuple(
                sidecar
                for sidecar in original_sidecars
                if sidecar.provider_id == pin_fixtures.RECALL_PROVIDER_ID
                and sidecar.capability_name == MEMORY_RECALL_CAPABILITY_NAME
            )
            selected = tuple(
                sidecar
                for sidecar in same_route
                if sidecar.contract_digest == MEMORY_RECALL_CONTRACT_DIGEST
            )
            unrelated = tuple(
                sidecar
                for sidecar in same_route
                if sidecar.contract_digest != MEMORY_RECALL_CONTRACT_DIGEST
            )
            self.assertEqual(len(selected), 1)
            self.assertEqual(len(unrelated), 1)

            object.__setattr__(
                fixture.runtime,
                "provider_contract_sidecars",
                (object(), *original_sidecars),
            )
            try:
                admitted = _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "provider_contract_sidecars",
                    original_sidecars,
                )
            admitted._revoke()

            exact = selected[0]
            malformed = replace(exact, contract_digest="sha256:" + ("f" * 64))
            mutations = {
                "missing": tuple(sidecar for sidecar in original_sidecars if sidecar is not exact),
                "duplicate": (*original_sidecars, exact),
                "malformed": tuple(
                    malformed if sidecar is exact else sidecar for sidecar in original_sidecars
                ),
            }
            for mutation_name, sidecars in mutations.items():
                with self.subTest(mutation_name=mutation_name):
                    object.__setattr__(
                        fixture.runtime,
                        "provider_contract_sidecars",
                        sidecars,
                    )
                    try:
                        with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                            _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
                    finally:
                        object.__setattr__(
                            fixture.runtime,
                            "provider_contract_sidecars",
                            original_sidecars,
                        )

            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_duplicate_or_replaced_selected_resolver_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            original_references = fixture.runtime.memory_active_generation_pin_resolvers
            exact = _exact_resolver(fixture, pin_fixtures.RECALL_PROVIDER_ID)
            object.__setattr__(
                fixture.runtime,
                "memory_active_generation_pin_resolvers",
                (*original_references, exact),
            )
            try:
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "memory_active_generation_pin_resolvers",
                    original_references,
                )

            replacement = MemoryActiveGenerationPinResolverReference(
                provider_id=exact.provider_id,
                provider_plugin_id=exact.provider_plugin_id,
                capability_name=exact.capability_name,
                resolver=object.__getattribute__(exact, "resolver"),
            )
            original_read = (
                active_generation_pins._read_prepared_memory_profile_active_generation_pin_database
            )

            def replace_before_read(**kwargs: object):
                object.__setattr__(
                    fixture.runtime,
                    "memory_active_generation_pin_resolvers",
                    tuple(
                        replacement if reference is exact else reference
                        for reference in original_references
                    ),
                )
                return original_read(**kwargs)  # type: ignore[arg-type]

            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_read_prepared_memory_profile_active_generation_pin_database",
                        side_effect=replace_before_read,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "memory_active_generation_pin_resolvers",
                    original_references,
                )

            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_resolver_callback_callable_drift_is_rejected_inside_the_database_read(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            exact = _exact_resolver(fixture, pin_fixtures.RECALL_PROVIDER_ID)
            original_callable = object.__getattribute__(exact, "resolver")
            replacement_calls = 0

            def replacement_callable(_query: object, _context: object) -> object:
                nonlocal replacement_calls
                replacement_calls += 1
                raise AssertionError("replacement resolver must never run")

            def mutate_during_callback(query: object, context: object) -> object:
                result = original_callable(query, context)
                object.__setattr__(exact, "resolver", replacement_callable)
                return result

            object.__setattr__(exact, "resolver", mutate_during_callback)
            resolver_globals = _resolver_globals(original_callable)
            try:
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            finally:
                object.__setattr__(exact, "resolver", original_callable)

            self.assertEqual(replacement_calls, 0)
            retained_context = resolver_globals["RETAINED_CONTEXT"]
            retained_database = resolver_globals["RETAINED_DATABASE"]
            self.assertIsNotNone(retained_context)
            self.assertIsNotNone(retained_database)
            with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                _ = retained_context.provider_database
            with self.assertRaises(MemoryProviderDatabaseUnavailable):
                retained_database.fetch_one(
                    "SELECT generation_pin FROM active_generations WHERE memory_scope_id = ?",
                    (pin_fixtures.EMPTY_SCOPE_ID,),
                )
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_unpinned_observe_preserves_exact_retention_evidence_without_calls(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            source_root.mkdir(parents=True, exist_ok=True)
            profile_fixtures._write_outer_plugins(source_root)
            memory, model_call_log = dependency_fixtures._build_dependency_fixture(root)
            for plugin_id in (
                profile_fixtures._MODEL_PLUGIN_ID,
                profile_fixtures._AGENT_PLUGIN_ID,
            ):
                install_enable_activate_plugin(
                    memory.app_home,
                    plugin_id,
                    memory.source_root,
                )
            runtime = load_plugin_runtime_providers(
                home=memory.app_home,
                plugin_source_roots=(memory.source_root,),
            )
            memory = replace(memory, runtime=runtime)
            source_selection, _ = dependency_fixtures._dependent_selections(memory)
            dependency = source_selection.dependency
            selection = _MemoryObservePrebindingSelection(
                provider_id=source_selection.provider_id,
                participant_ordinal=0,
                participant_required=True,
                memory_scope=source_selection.memory_scope,
                recipient=source_selection.recipient,
                downstream_flow=source_selection.downstream_flow,
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                dependency_id=dependency.dependency_id,
                retention_inference=dependency.retention_inference,
            )
            selections = (selection,)
            mounted_runtime = mount_plugin_runtime(
                home=memory.app_home,
                loading_result=runtime,
                source_roots=(memory.source_root,),
            )
            self.addCleanup(lambda: asyncio.run(mounted_runtime.stop()))
            outer_prebinding = _prepare_agent_run_memory_aware_outer_prebinding(
                home=memory.app_home,
                plugin_source_roots=(memory.source_root,),
                mounted_runtime=mounted_runtime,
                agent_provider_id=profile_fixtures._AGENT_PROVIDER_ID,
                model_provider_id=profile_fixtures._MODEL_PROVIDER_ID,
                model_id=profile_fixtures._MODEL_ID,
            )
            claim = _begin_memory_observe_profile_caller_construction(
                outer_prebinding=outer_prebinding,
                selections=selections,
            )
            lease = claim._begin_plan_admission(selections=selections)

            admitted = _admit_memory_observe_profile_plan(
                home=memory.app_home,
                plugin_source_roots=(memory.source_root,),
                mounted_runtime=mounted_runtime,
                prebinding_plan=_MemoryObservePrebindingPlan(
                    caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                    selections=selections,
                ),
                admission_lease=lease,
            )

            self.assertIs(type(admitted.lanes[0]), _CertifiedUnpinnedMemoryObserveParticipant)
            prepared_dependency = admitted.plan.participants[0].selection.dependency
            self.assertEqual(
                prepared_dependency.retention_inference,
                dependency.retention_inference,
            )
            self.assertIsNone(prepared_dependency.document_embedding)
            self.assertEqual(
                runtime.active_capabilities.required_by_plugin(profile_fixtures._AGENT_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )
            self.assertEqual(dependency_fixtures._total_calls(memory), 0)
            self.assertFalse(model_call_log.exists())
            admitted._revoke()

    def test_lane_one_provider_source_or_handler_drift_revokes_both_lanes(self) -> None:
        for drift_kind in ("provider", "source", "handler"):
            with self.subTest(drift_kind=drift_kind), tempfile.TemporaryDirectory() as tmpdir:
                fixture = profile_fixtures._build_fixture(Path(tmpdir))
                selections = _profile_recall_selections(fixture)
                lease = _begin_profile_recall(fixture, selections)
                first_provider_id = selections[0].provider_id
                admitted_lanes: list[object] = []
                original_admit = active_generation_pins._admit_memory_recall_profile_participant
                restore = _lane_zero_drift(
                    fixture,
                    provider_id=first_provider_id,
                    drift_kind=drift_kind,
                )
                drifted = False

                def drift_while_admitting_lane_one(
                    _restore: _DriftControl = restore,
                    _original_admit: Callable[..., Any] = original_admit,
                    _admitted_lanes: list[object] = admitted_lanes,
                    **kwargs: object,
                ):
                    nonlocal drifted
                    selection = kwargs["selection"]
                    if selection.participant_ordinal == 1 and not drifted:  # type: ignore[union-attr]
                        _restore.mutate()
                        drifted = True
                    admission = _original_admit(**kwargs)
                    _admitted_lanes.append(admission.lane)
                    return admission

                try:
                    with (
                        patch.object(
                            active_generation_pins,
                            "_admit_memory_recall_profile_participant",
                            side_effect=drift_while_admitting_lane_one,
                        ),
                        self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                    ):
                        _admit_memory_recall_profile_plan(
                            home=fixture.memory.app_home,
                            plugin_source_roots=(fixture.memory.source_root,),
                            mounted_runtime=fixture.mounted_runtime,
                            prebinding_plan=_MemoryRecallPrebindingPlan(
                                caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                                selections=selections,
                            ),
                            admission_lease=lease,
                        )
                finally:
                    restore.restore()
                    asyncio.run(fixture.mounted_runtime.stop())

                self.assertTrue(drifted)
                self.assertEqual(len(admitted_lanes), 2)
                for lane in admitted_lanes:
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        lane._claim._claim_for_semantic_invocation()  # type: ignore[attr-defined]

    def test_lane_one_callback_free_build_cannot_leave_lane_zero_drift_unsealed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = profile_fixtures._build_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            selections = _profile_recall_selections(fixture)
            lease = _begin_profile_recall(fixture, selections)
            first_handler = next(
                reference
                for reference in fixture.runtime.provider_handlers
                if reference.provider_id == selections[0].provider_id
            )
            original_handler = object.__getattribute__(first_handler, "handler")
            original_prepare = active_generation_pins._prepare_memory_recall_profile_participant
            prepare_count = 0

            def drift_from_lane_one_participant_build(**kwargs: object):
                nonlocal prepare_count
                prepare_count += 1
                result = original_prepare(**kwargs)  # type: ignore[arg-type]
                if prepare_count == 2:
                    object.__setattr__(
                        first_handler,
                        "handler",
                        lambda _request: None,
                    )
                return result

            admitted = None
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_prepare_memory_recall_profile_participant",
                        side_effect=drift_from_lane_one_participant_build,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    admitted = _admit_memory_recall_profile_plan(
                        home=fixture.memory.app_home,
                        plugin_source_roots=(fixture.memory.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=_MemoryRecallPrebindingPlan(
                            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                            selections=selections,
                        ),
                        admission_lease=lease,
                    )
            finally:
                object.__setattr__(first_handler, "handler", original_handler)
                if admitted is not None:
                    admitted._revoke()

            self.assertEqual(prepare_count, 2)

    def test_empty_observe_options_callback_drift_fails_closed(self) -> None:
        for drift_kind in ("settings", "source", "provider"):
            with self.subTest(drift_kind=drift_kind), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_profile_pin_fixture(Path(tmpdir))
                original_resolver = (
                    active_generation_pins._resolve_profile_scoped_model_embedding_operation_binding
                )
                restore = _empty_observe_callback_drift(
                    fixture,
                    drift_kind=drift_kind,
                )
                callback_count = 0

                def resolve_then_drift(
                    _original_resolver: Callable[..., Any] = original_resolver,
                    _restore: _DriftControl = restore,
                    **kwargs: object,
                ) -> object:
                    nonlocal callback_count
                    result = _original_resolver(**kwargs)
                    callback_count += 1
                    if callback_count == 1:
                        _restore.mutate()
                    return result

                try:
                    with (
                        patch.object(
                            active_generation_pins,
                            "_resolve_profile_scoped_model_embedding_operation_binding",
                            side_effect=resolve_then_drift,
                        ),
                        self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                    ):
                        _admit_pin_observe(fixture, pin_fixtures.EMPTY_SCOPE_ID)
                finally:
                    restore.restore()
                    asyncio.run(fixture.mounted_runtime.stop())

                self.assertEqual(callback_count, 1)
                self.assertFalse(fixture.pin.memory_handler_log.exists())
                self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_later_lane_options_callback_cannot_drift_an_earlier_lane(self) -> None:
        for drift_kind in ("source", "provider"):
            with self.subTest(drift_kind=drift_kind), tempfile.TemporaryDirectory() as tmpdir:
                fixture = _build_profile_pin_fixture(
                    Path(tmpdir),
                    include_second_memory_provider=True,
                )
                pin_selection = replace(
                    pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                    participant_ordinal=1,
                    participant_required=True,
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                )
                earlier_selection = _MemoryObservePrebindingSelection(
                    provider_id=plan_fixtures._provider_id(2, "observe"),
                    participant_ordinal=0,
                    participant_required=True,
                    memory_scope=pin_selection.memory_scope,
                    recipient=pin_selection.recipient,
                    downstream_flow=pin_selection.downstream_flow,
                    policy=pin_selection.policy,
                    limits=pin_selection.limits,
                    dependency_id="fixture.memory.dependencies.earlier_unpinned.v1",
                    retention_inference=None,
                )
                selections = (earlier_selection, pin_selection)
                claim = _begin_memory_observe_profile_caller_construction(
                    outer_prebinding=fixture.outer_prebinding,
                    selections=selections,
                )
                lease = claim._begin_plan_admission(selections=selections)
                original_resolver = (
                    active_generation_pins._resolve_profile_scoped_model_embedding_operation_binding
                )
                restore = _second_provider_callback_drift(
                    fixture,
                    provider_id=earlier_selection.provider_id,
                    drift_kind=drift_kind,
                )
                original_admit = active_generation_pins._admit_memory_observe_profile_participant
                admitted_lanes: list[object] = []
                callback_count = 0

                def resolve_then_drift(
                    _original_resolver: Callable[..., Any] = original_resolver,
                    _restore: _DriftControl = restore,
                    **kwargs: object,
                ) -> object:
                    nonlocal callback_count
                    result = _original_resolver(**kwargs)
                    callback_count += 1
                    if callback_count == 1:
                        _restore.mutate()
                    return result

                def capture_lane(
                    _original_admit: Callable[..., Any] = original_admit,
                    _admitted_lanes: list[object] = admitted_lanes,
                    **kwargs: object,
                ):
                    admission = _original_admit(**kwargs)
                    _admitted_lanes.append(admission.lane)
                    return admission

                try:
                    with (
                        patch.object(
                            active_generation_pins,
                            "_resolve_profile_scoped_model_embedding_operation_binding",
                            side_effect=resolve_then_drift,
                        ),
                        patch.object(
                            active_generation_pins,
                            "_admit_memory_observe_profile_participant",
                            side_effect=capture_lane,
                        ),
                        self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                    ):
                        _admit_memory_observe_profile_plan(
                            home=fixture.pin.app_home,
                            plugin_source_roots=(fixture.pin.source_root,),
                            mounted_runtime=fixture.mounted_runtime,
                            prebinding_plan=_MemoryObservePrebindingPlan(
                                caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                                selections=selections,
                            ),
                            admission_lease=lease,
                        )
                finally:
                    restore.restore()
                    asyncio.run(fixture.mounted_runtime.stop())

                self.assertEqual(callback_count, 1)
                self.assertEqual(len(admitted_lanes), 2)
                for lane in admitted_lanes:
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                        lane._claim._claim_for_semantic_invocation()  # type: ignore[attr-defined]

    def test_final_embedding_revalidation_cannot_leave_provider_handler_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            pin_fixtures._insert_active_generation(fixture.pin)
            embedding_handler = next(
                reference
                for reference in fixture.runtime.provider_handlers
                if reference.provider_id == pin_fixtures.EMBEDDING_PROVIDER_ID
            )
            original_handler = object.__getattribute__(embedding_handler, "handler")
            original_resolver = (
                active_generation_pins._resolve_profile_scoped_model_embedding_operation_binding
            )
            callback_count = 0

            def resolve_then_drift(**kwargs: object) -> object:
                nonlocal callback_count
                result = original_resolver(**kwargs)  # type: ignore[arg-type]
                callback_count += 1
                if callback_count == 1:
                    object.__setattr__(
                        embedding_handler,
                        "handler",
                        lambda _request, _context: None,
                    )
                return result

            admitted = None
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_resolve_profile_scoped_model_embedding_operation_binding",
                        side_effect=resolve_then_drift,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    admitted = _admit_pin_recall(fixture, pin_fixtures.ACTIVE_SCOPE_ID)
            finally:
                object.__setattr__(embedding_handler, "handler", original_handler)
                if admitted is not None:
                    admitted._revoke()

            self.assertEqual(callback_count, 1)

    def test_embedding_callback_cannot_replace_exact_retention_route(self) -> None:
        replacement_kinds = (
            "provider",
            "activation",
            "sidecar",
            "load_result",
            "handler",
            "authority",
            "handler_callable",
        )
        for replacement_kind in replacement_kinds:
            with (
                self.subTest(replacement_kind=replacement_kind),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                root = Path(tmpdir)
                fixture = _build_profile_pin_fixture(
                    root,
                    memory_requires_retention_model=True,
                )
                retention = _pin_retention_dependency(fixture)
                selection = replace(
                    pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                    participant_ordinal=0,
                    participant_required=True,
                    policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                    limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                    retention_inference=retention,
                )
                selections = (selection,)
                lease = _begin_pin_observe(fixture, selections)
                drift = _equal_retention_route_reference_replacement(
                    fixture,
                    replacement_kind=replacement_kind,
                )
                options_resolver = _selected_embedding_options_resolver(fixture)
                original_options = object.__getattribute__(options_resolver, "resolver")
                callback_count = 0

                def make_drift_during_options(
                    drift_control: _DriftControl,
                    resolver: Callable[..., Any],
                ) -> Callable[[object, object], object]:
                    def drift_during_options(query: object, context: object) -> object:
                        nonlocal callback_count
                        callback_count += 1
                        drift_control.mutate()
                        return resolver(query, context)

                    return drift_during_options

                object.__setattr__(
                    options_resolver,
                    "resolver",
                    make_drift_during_options(drift, original_options),
                )
                admitted = None
                try:
                    with self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised:
                        admitted = _admit_memory_observe_profile_plan(
                            home=fixture.pin.app_home,
                            plugin_source_roots=(fixture.pin.source_root,),
                            mounted_runtime=fixture.mounted_runtime,
                            prebinding_plan=_MemoryObservePrebindingPlan(
                                caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                                selections=selections,
                            ),
                            admission_lease=lease,
                        )
                finally:
                    drift.restore()
                    object.__setattr__(options_resolver, "resolver", original_options)
                    if admitted is not None:
                        admitted._revoke()
                    asyncio.run(fixture.mounted_runtime.stop())

                self.assertEqual(
                    str(raised.exception),
                    "Memory active-generation pin unavailable.",
                )
                self.assertEqual(callback_count, 1)
                self.assertFalse(fixture.pin.memory_handler_log.exists())
                self.assertFalse(fixture.pin.model_handler_log.exists())
                self.assertFalse((root / "profile-retention-model-calls.log").exists())

    def test_retention_drift_denies_before_memory_resolver_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(
                Path(tmpdir),
                memory_requires_retention_model=True,
            )
            retention = _pin_retention_dependency(fixture)
            selection = replace(
                pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                participant_ordinal=0,
                participant_required=True,
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                retention_inference=retention,
            )
            selections = (selection,)
            selected_resolver = _exact_resolver(fixture, pin_fixtures.OBSERVE_PROVIDER_ID)
            original_resolver = object.__getattribute__(selected_resolver, "resolver")
            resolver_calls = 0

            def counting_resolver(query: object, context: object) -> object:
                nonlocal resolver_calls
                resolver_calls += 1
                return original_resolver(query, context)

            drift = _equal_retention_route_reference_replacement(
                fixture,
                replacement_kind="handler",
            )
            original_read = (
                active_generation_pins._read_prepared_memory_profile_active_generation_pin_database
            )

            def drift_before_read(**kwargs: object) -> object:
                drift.mutate()
                return original_read(**kwargs)  # type: ignore[arg-type]

            object.__setattr__(selected_resolver, "resolver", counting_resolver)
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_read_prepared_memory_profile_active_generation_pin_database",
                        side_effect=drift_before_read,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                ):
                    _admit_memory_observe_profile_plan(
                        home=fixture.pin.app_home,
                        plugin_source_roots=(fixture.pin.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=_MemoryObservePrebindingPlan(
                            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                            selections=selections,
                        ),
                        admission_lease=_begin_pin_observe(fixture, selections),
                    )
            finally:
                drift.restore()
                object.__setattr__(selected_resolver, "resolver", original_resolver)
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(resolver_calls, 0)
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_embedding_callback_retention_binding_drift_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_profile_pin_fixture(
                root,
                memory_requires_retention_model=True,
            )
            retention = _pin_retention_dependency(fixture)
            retention_handler = next(
                reference
                for reference in fixture.runtime.provider_handlers
                if reference.provider_id == dependency_fixtures.MODEL_INFER_PROVIDER_ID
            )
            self.assertFalse(retention_handler.accepts_context)
            selection = replace(
                pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                participant_ordinal=0,
                participant_required=True,
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                retention_inference=retention,
            )
            selections = (selection,)
            lease = _begin_pin_observe(fixture, selections)
            original_requirements = fixture.runtime.model_inference_downstream_requirements
            options_resolver = _selected_embedding_options_resolver(fixture)
            original_options = object.__getattribute__(options_resolver, "resolver")
            callback_count = 0

            def drift_during_options(query: object, context: object) -> object:
                nonlocal callback_count
                callback_count += 1
                object.__setattr__(
                    fixture.runtime,
                    "model_inference_downstream_requirements",
                    (
                        *original_requirements,
                        ModelInferenceDownstreamProviderRequirementDescriptor(
                            provider_id=dependency_fixtures.MODEL_INFER_PROVIDER_ID,
                            provider_plugin_id=dependency_fixtures.MODEL_PROVIDER_PLUGIN_ID,
                            execution_profile=(
                                MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE
                            ),
                        ),
                    ),
                )
                return original_options(query, context)

            object.__setattr__(options_resolver, "resolver", drift_during_options)
            try:
                with self.assertRaises(_MemoryActiveGenerationPinUnavailable):
                    _admit_memory_observe_profile_plan(
                        home=fixture.pin.app_home,
                        plugin_source_roots=(fixture.pin.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=_MemoryObservePrebindingPlan(
                            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                            selections=selections,
                        ),
                        admission_lease=lease,
                    )
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "model_inference_downstream_requirements",
                    original_requirements,
                )
                object.__setattr__(options_resolver, "resolver", original_options)
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(callback_count, 1)
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())
            self.assertFalse((root / "profile-retention-model-calls.log").exists())

    def test_wrong_type_exact_retention_requirement_denies_without_dynamic_access(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(
                Path(tmpdir),
                memory_requires_retention_model=True,
            )
            dynamic_accesses: list[str] = []

            class WrongTypeExactRequirement(_LoggedRuntimeGetattributeNoise):
                provider_id = dependency_fixtures.MODEL_INFER_PROVIDER_ID
                provider_plugin_id = dependency_fixtures.MODEL_PROVIDER_PLUGIN_ID
                execution_profile = MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE
                role = "model.infer.downstream_provider"
                capability_name = MODEL_INFER_CAPABILITY_NAME
                required = True

            wrong_type = WrongTypeExactRequirement(dynamic_accesses)
            noisy_runtime = replace(
                fixture.runtime,
                model_inference_downstream_requirements=(
                    *fixture.runtime.model_inference_downstream_requirements,
                    wrong_type,
                ),
            )
            try:
                with self.assertRaises(memory_plans.MemoryOperationPlanError):
                    memory_plans._profile_retention_validation_runtime_snapshot(
                        noisy_runtime,
                        selected_provider_id=dependency_fixtures.MODEL_INFER_PROVIDER_ID,
                    )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(dynamic_accesses, [])

    def test_retention_final_sweep_never_executes_wrong_type_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_profile_pin_fixture(
                root,
                memory_requires_retention_model=True,
            )
            retention = _pin_retention_dependency(fixture)
            selection = replace(
                pin_fixtures._observe_selection(pin_fixtures.EMPTY_SCOPE_ID),
                participant_ordinal=0,
                participant_required=True,
                policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
                limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
                retention_inference=retention,
            )
            selections = (selection,)
            lease = _begin_pin_observe(fixture, selections)
            dynamic_accesses: list[str] = []
            noise = (
                _LoggedRuntimePropertyNoise(dynamic_accesses),
                _LoggedRuntimeGetattributeNoise(dynamic_accesses),
            )
            original_requirements = fixture.runtime.model_inference_downstream_requirements
            options_resolver = _selected_embedding_options_resolver(fixture)
            original_options = object.__getattribute__(options_resolver, "resolver")
            original_retention_revalidation = (
                memory_plans._revalidate_memory_retention_inference_currentness
            )
            options_calls = 0
            retention_revalidations = 0

            def count_options(query: object, context: object) -> object:
                nonlocal options_calls
                options_calls += 1
                return original_options(query, context)

            def revalidate_with_retention_only_noise(**kwargs: object) -> None:
                nonlocal retention_revalidations
                retention_revalidations += 1
                object.__setattr__(
                    fixture.runtime,
                    "model_inference_downstream_requirements",
                    (*original_requirements, *noise),
                )
                try:
                    original_retention_revalidation(**kwargs)  # type: ignore[arg-type]
                finally:
                    object.__setattr__(
                        fixture.runtime,
                        "model_inference_downstream_requirements",
                        original_requirements,
                    )

            object.__setattr__(
                options_resolver,
                "resolver",
                count_options,
            )
            admitted = None
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_revalidate_memory_retention_inference_currentness",
                        side_effect=revalidate_with_retention_only_noise,
                    ),
                    patch.object(
                        memory_plans,
                        "_revalidate_memory_retention_inference_currentness",
                        side_effect=revalidate_with_retention_only_noise,
                    ),
                ):
                    admitted = _admit_memory_observe_profile_plan(
                        home=fixture.pin.app_home,
                        plugin_source_roots=(fixture.pin.source_root,),
                        mounted_runtime=fixture.mounted_runtime,
                        prebinding_plan=_MemoryObservePrebindingPlan(
                            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
                            selections=selections,
                        ),
                        admission_lease=lease,
                    )
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "model_inference_downstream_requirements",
                    original_requirements,
                )
                object.__setattr__(options_resolver, "resolver", original_options)
                if admitted is not None:
                    admitted._revoke()
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(options_calls, 1)
            self.assertGreater(retention_revalidations, 0)
            self.assertEqual(dynamic_accesses, [])
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())
            self.assertFalse((root / "profile-retention-model-calls.log").exists())

    def test_outer_agent_activation_drift_denies_before_embedding_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            pin_fixtures._insert_active_generation(fixture.pin)
            original_activations = fixture.runtime.activated_manifest_digests
            replacement = replace(fixture.agent_activation)
            options_resolver = _selected_embedding_options_resolver(fixture)
            original_options = object.__getattribute__(options_resolver, "resolver")
            options_calls = 0

            def count_options(query: object, context: object) -> object:
                nonlocal options_calls
                options_calls += 1
                return original_options(query, context)

            original_profile_resolver = (
                active_generation_pins._resolve_profile_scoped_model_embedding_operation_binding
            )

            def drift_before_embedding_resolution(**kwargs: object) -> object:
                object.__setattr__(
                    fixture.runtime,
                    "activated_manifest_digests",
                    tuple(
                        replacement if value is fixture.agent_activation else value
                        for value in original_activations
                    ),
                )
                return original_profile_resolver(**kwargs)  # type: ignore[arg-type]

            object.__setattr__(options_resolver, "resolver", count_options)
            try:
                with (
                    patch.object(
                        active_generation_pins,
                        "_resolve_profile_scoped_model_embedding_operation_binding",
                        side_effect=drift_before_embedding_resolution,
                    ),
                    self.assertRaises(_MemoryActiveGenerationPinUnavailable) as raised,
                ):
                    _admit_pin_recall(fixture, pin_fixtures.ACTIVE_SCOPE_ID)
            finally:
                object.__setattr__(
                    fixture.runtime,
                    "activated_manifest_digests",
                    original_activations,
                )
                object.__setattr__(options_resolver, "resolver", original_options)
                asyncio.run(fixture.mounted_runtime.stop())

            self.assertEqual(
                str(raised.exception),
                "Memory active-generation pin unavailable.",
            )
            self.assertEqual(options_calls, 0)
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_embedding_callback_cannot_replace_exact_memory_route_references(
        self,
    ) -> None:
        for replacement_kind in (
            "provider",
            "activation",
            "sidecar",
            "load_result",
            "handler",
        ):
            with (
                self.subTest(replacement_kind=replacement_kind),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = _build_profile_pin_fixture(Path(tmpdir))
                pin_fixtures._insert_active_generation(fixture.pin)
                replacement = _equal_memory_route_reference_replacement(
                    fixture,
                    replacement_kind=replacement_kind,
                )
                original_embedding_resolver = (
                    active_generation_pins._resolve_profile_scoped_model_embedding_operation_binding
                )
                callback_count = 0

                def resolve_then_replace(
                    _replacement: _DriftControl = replacement,
                    _original_embedding_resolver: Callable[..., Any] = (
                        original_embedding_resolver
                    ),
                    **kwargs: object,
                ) -> object:
                    nonlocal callback_count
                    result = _original_embedding_resolver(**kwargs)
                    callback_count += 1
                    _replacement.mutate()
                    return result

                admitted = None
                try:
                    with (
                        patch.object(
                            active_generation_pins,
                            "_resolve_profile_scoped_model_embedding_operation_binding",
                            side_effect=resolve_then_replace,
                        ),
                        self.assertRaises(_MemoryActiveGenerationPinUnavailable),
                    ):
                        admitted = _admit_pin_recall(
                            fixture,
                            pin_fixtures.ACTIVE_SCOPE_ID,
                        )
                finally:
                    replacement.restore()
                    asyncio.run(fixture.mounted_runtime.stop())
                    if admitted is not None:
                        admitted._revoke()

                self.assertEqual(callback_count, 1)

    def test_real_empty_and_active_embedding_states_need_no_semantic_handler_calls(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            registry = fixture.runtime.active_capabilities
            self.assertEqual(
                registry.required_by_plugin(profile_fixtures._AGENT_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )
            self.assertFalse(
                registry.plugin_requires(
                    profile_fixtures._AGENT_PLUGIN_ID,
                    MEMORY_RECALL_CAPABILITY_NAME,
                )
            )
            self.assertFalse(
                registry.plugin_requires(
                    profile_fixtures._AGENT_PLUGIN_ID,
                    MEMORY_OBSERVE_CAPABILITY_NAME,
                )
            )

            empty_recall = _admit_pin_recall(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            empty_observe = _admit_pin_observe(fixture, pin_fixtures.EMPTY_SCOPE_ID)
            pin_fixtures._insert_active_generation(fixture.pin)
            active_recall = _admit_pin_recall(fixture, pin_fixtures.ACTIVE_SCOPE_ID)
            active_observe = _admit_pin_observe(fixture, pin_fixtures.ACTIVE_SCOPE_ID)

            self.assertIs(empty_recall.lanes[0].pin_state, _MemoryActiveGenerationPinState.EMPTY)
            self.assertIs(empty_observe.lanes[0].pin_state, _MemoryActiveGenerationPinState.EMPTY)
            self.assertIs(active_recall.lanes[0].pin_state, _MemoryActiveGenerationPinState.ACTIVE)
            self.assertIs(active_observe.lanes[0].pin_state, _MemoryActiveGenerationPinState.ACTIVE)
            self.assertIsNone(
                empty_recall.plan.participants[0].selection.dependency.query_embedding
            )
            self.assertEqual(
                empty_observe.plan.participants[0].selection.dependency.document_embedding.binding,
                fixture.pin.embedding_binding,
            )
            self.assertEqual(
                active_recall.plan.participants[0].selection.dependency.query_embedding.binding,
                fixture.pin.embedding_binding,
            )
            self.assertEqual(
                active_observe.plan.participants[0].selection.dependency.document_embedding.binding,
                fixture.pin.embedding_binding,
            )
            for admitted in (
                empty_recall,
                empty_observe,
                active_recall,
                active_observe,
            ):
                self.assertIs(admitted.plan.caller_activation, fixture.agent_activation)
                admitted._revoke()
            self.assertFalse(fixture.pin.memory_handler_log.exists())
            self.assertFalse(fixture.pin.model_handler_log.exists())

    def test_generic_active_pin_functions_remain_byte_exact(self) -> None:
        actual = {
            name: hashlib.sha256(
                inspect.getsource(getattr(active_generation_pins, name)).encode()
            ).hexdigest()
            for name in _GENERIC_SOURCE_HASHES
        }
        self.assertEqual(actual, _GENERIC_SOURCE_HASHES)


def _build_profile_pin_fixture(
    root: Path,
    *,
    include_unrelated_recall_contract: bool = False,
    include_second_memory_provider: bool = False,
    memory_requires_retention_model: bool = False,
) -> _ProfilePinFixture:
    source_root = root / "plugins"
    source_root.mkdir(parents=True, exist_ok=True)
    profile_fixtures._write_outer_plugins(source_root)
    if memory_requires_retention_model:
        dependency_fixtures._write_model_provider(
            source_root,
            model_call_log=root / "profile-retention-model-calls.log",
        )
    if include_unrelated_recall_contract or memory_requires_retention_model:
        original_write_provider = pin_fixtures._write_memory_provider
        original_install = pin_fixtures.install_enable_activate_plugin
        retention_model_installed = False

        def write_provider_with_unrelated_contract(
            target_root: Path,
            *,
            handler_log: Path,
        ) -> None:
            original_write_provider(target_root, handler_log=handler_log)
            if include_unrelated_recall_contract:
                _add_unrelated_recall_contract(target_root)
            if memory_requires_retention_model:
                _add_memory_retention_model_requirement(target_root)

        def install_with_retention_model(
            app_home: Path,
            plugin_id: str,
            plugin_source_root: Path,
        ) -> None:
            nonlocal retention_model_installed
            if (
                memory_requires_retention_model
                and plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
                and not retention_model_installed
            ):
                original_install(
                    app_home,
                    profile_fixtures._MODEL_PLUGIN_ID,
                    plugin_source_root,
                )
                original_install(
                    app_home,
                    dependency_fixtures.MODEL_PROVIDER_PLUGIN_ID,
                    plugin_source_root,
                )
                retention_model_installed = True
            original_install(app_home, plugin_id, plugin_source_root)

        with (
            patch.object(
                pin_fixtures,
                "_write_memory_provider",
                side_effect=write_provider_with_unrelated_contract,
            ),
            patch.object(
                pin_fixtures,
                "install_enable_activate_plugin",
                side_effect=install_with_retention_model,
            ),
        ):
            pin = pin_fixtures._build_fixture(root)
    else:
        pin = pin_fixtures._build_fixture(root)
    asyncio.run(pin.mounted_runtime.stop())
    if include_second_memory_provider:
        plan_fixtures._write_provider(pin.source_root, provider_number=2)
        install_enable_activate_plugin(
            pin.app_home,
            plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
            pin.source_root,
        )
    for plugin_id in (
        profile_fixtures._MODEL_PLUGIN_ID,
        profile_fixtures._AGENT_PLUGIN_ID,
    ):
        install_enable_activate_plugin(pin.app_home, plugin_id, pin.source_root)
    runtime = load_plugin_runtime_providers(
        home=pin.app_home,
        plugin_source_roots=(pin.source_root,),
    )
    mounted_runtime = mount_plugin_runtime(
        home=pin.app_home,
        loading_result=runtime,
        source_roots=(pin.source_root,),
    )
    outer_prebinding = _prepare_agent_run_memory_aware_outer_prebinding(
        home=pin.app_home,
        plugin_source_roots=(pin.source_root,),
        mounted_runtime=mounted_runtime,
        agent_provider_id=profile_fixtures._AGENT_PROVIDER_ID,
        model_provider_id=profile_fixtures._MODEL_PROVIDER_ID,
        model_id=profile_fixtures._MODEL_ID,
    )
    agent_activation = next(
        activation
        for activation in runtime.activated_manifest_digests
        if activation.plugin_id == profile_fixtures._AGENT_PLUGIN_ID
    )
    return _ProfilePinFixture(
        pin=pin,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        outer_prebinding=outer_prebinding,
        agent_activation=agent_activation,
    )


def _add_unrelated_recall_contract(source_root: Path) -> None:
    plugin_dir = source_root / "memory_pin_materialization"
    manifest_path = plugin_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    package = {
        "contract_id": "memory.recall.fixture_alternative.v1",
        "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
        "semantic_profile": {
            "profile_id": "memory.recall.semantics.fixture_alternative.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "An unrelated valid Recall contract used only as route noise.",
        },
        "request_schema": {
            "schema_id": "memory.recall.request.fixture_alternative.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
        "response_schema": {
            "schema_id": "memory.recall.response.fixture_alternative.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }
    manifest["capabilities"]["contracts"] = [package]
    parsed = PluginManifest.from_source_mapping(manifest)
    digest = capability_contract_digest(
        steward_plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
        package=parsed.capabilities.contracts[0],
    )
    provision = next(
        item
        for item in manifest["capabilities"]["provides"]
        if item["name"] == MEMORY_RECALL_CAPABILITY_NAME
    )
    provision["contract_references"].append(
        {
            "steward_plugin_id": pin_fixtures.MEMORY_PLUGIN_ID,
            "contract_id": package["contract_id"],
            "contract_digest": digest,
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    runtime_path = plugin_dir / "runtime.py"
    runtime_path.write_text(
        runtime_path.read_text(encoding="utf-8")
        + f"""\n    context.declare_provider_contract(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        steward_plugin_id={pin_fixtures.MEMORY_PLUGIN_ID!r},
        contract_id={package["contract_id"]!r},
        contract_digest={digest!r},
    )
""",
        encoding="utf-8",
    )


def _add_memory_retention_model_requirement(source_root: Path) -> None:
    manifest_path = source_root / "memory_pin_materialization" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    capabilities = manifest["capabilities"]
    capabilities["requires"].append(MODEL_INFER_CAPABILITY_NAME)
    capabilities.setdefault("contract_requirements", []).append(
        {
            "name": MODEL_INFER_CAPABILITY_NAME,
            "accepts": [
                {
                    "steward_plugin_id": (profile_fixtures.MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID),
                    "contract_id": profile_fixtures.MODEL_INFER_CONTRACT_ID,
                    "contract_digest": profile_fixtures.MODEL_INFER_CONTRACT_DIGEST,
                }
            ],
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _begin_pin_recall(
    fixture: _ProfilePinFixture,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfilePlanAdmissionLease:
    claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)


def _begin_pin_observe(
    fixture: _ProfilePinFixture,
    selections: tuple[_MemoryObservePrebindingSelection, ...],
) -> _MemoryObserveProfilePlanAdmissionLease:
    claim = _begin_memory_observe_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)


def _profile_recall_selections(
    fixture: profile_fixtures._Fixture,
    *,
    count: int = 2,
) -> tuple[_MemoryRecallPrebindingSelection, ...]:
    return tuple(
        replace(
            selection,
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        )
        for selection in fixture.recall_prebinding[:count]
    )


def _begin_profile_recall(
    fixture: profile_fixtures._Fixture,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfilePlanAdmissionLease:
    claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)


def _exact_resolver(
    fixture: _ProfilePinFixture,
    provider_id: str,
) -> MemoryActiveGenerationPinResolverReference:
    return next(
        reference
        for reference in fixture.runtime.memory_active_generation_pin_resolvers
        if reference.provider_id == provider_id
    )


def _selected_embedding_options_resolver(fixture: _ProfilePinFixture) -> Any:
    return next(
        reference
        for reference in fixture.runtime.model_provider_option_resolvers
        if reference.provider_id == pin_fixtures.EMBEDDING_PROVIDER_ID
    )


def _pin_retention_dependency(
    fixture: _ProfilePinFixture,
) -> MemoryRetentionInferenceDependency:
    owner_activation = next(
        activation
        for activation in fixture.runtime.activated_manifest_digests
        if activation.plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
    )
    provider = next(
        descriptor
        for descriptor in fixture.runtime.active_capabilities.descriptors_for(
            MODEL_INFER_CAPABILITY_NAME
        )
        if descriptor.provider_id == dependency_fixtures.MODEL_INFER_PROVIDER_ID
    )
    provider_activation = next(
        activation
        for activation in fixture.runtime.activated_manifest_digests
        if activation.plugin_id == dependency_fixtures.MODEL_PROVIDER_PLUGIN_ID
    )
    provider_contract = next(
        sidecar
        for sidecar in fixture.runtime.provider_contract_sidecars
        if sidecar.provider_id == dependency_fixtures.MODEL_INFER_PROVIDER_ID
    )
    authority = next(
        descriptor
        for descriptor in fixture.runtime.model_inference_authorities
        if descriptor.provider_id == dependency_fixtures.MODEL_INFER_PROVIDER_ID
    )
    binding_plan = plan_model_inference_provider_bindings(
        active_capabilities=handler_ready_active_capabilities(
            fixture.runtime,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
        ),
        primary_provider_id=dependency_fixtures.MODEL_INFER_PROVIDER_ID,
        downstream_provider_id=None,
        downstream_requirements=fixture.runtime.model_inference_downstream_requirements,
    )
    binding_context = model_inference_provider_binding_context_from_plan(binding_plan)
    if binding_context is None:
        raise AssertionError("retention binding context did not resolve")
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=dependency_fixtures.RETENTION_MODEL_ID,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    return MemoryRetentionInferenceDependency(
        caller_activation=owner_activation,
        provider=provider,
        provider_activation=provider_activation,
        provider_contract=provider_contract,
        authority_scope=authority_scope,
        binding_context=binding_context,
    )


def _resolver_globals(resolver: Any) -> dict[str, Any]:
    while hasattr(resolver, "__wrapped__"):
        resolver = object.__getattribute__(resolver, "__wrapped__")
    return object.__getattribute__(resolver, "__globals__")


def _lane_zero_drift(
    fixture: profile_fixtures._Fixture,
    *,
    provider_id: str,
    drift_kind: str,
) -> _DriftControl:
    if drift_kind == "provider":
        provider = next(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors_for(
                MEMORY_RECALL_CAPABILITY_NAME
            )
            if descriptor.provider_id == provider_id
        )
        original = provider.risk_class
        return _DriftControl(
            mutate=lambda: object.__setattr__(provider, "risk_class", RiskClass.LOW),
            restore=lambda: object.__setattr__(provider, "risk_class", original),
        )
    if drift_kind == "handler":
        handler = next(
            reference
            for reference in fixture.runtime.provider_handlers
            if reference.provider_id == provider_id
        )
        original = object.__getattribute__(handler, "handler")
        return _DriftControl(
            mutate=lambda: object.__setattr__(
                handler,
                "handler",
                lambda _request, _context: None,
            ),
            restore=lambda: object.__setattr__(handler, "handler", original),
        )
    if drift_kind == "source":
        manifest_path = fixture.memory.source_root / "memory_plan_provider_1" / "plugin.json"
        original = manifest_path.read_text(encoding="utf-8")

        def mutate_source() -> None:
            manifest = json.loads(original)
            manifest["version"] = "9.9.9"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

        return _DriftControl(
            mutate=mutate_source,
            restore=lambda: manifest_path.write_text(original, encoding="utf-8"),
        )
    raise AssertionError(f"unsupported drift kind: {drift_kind}")


def _empty_observe_callback_drift(
    fixture: _ProfilePinFixture,
    *,
    drift_kind: str,
) -> _DriftControl:
    if drift_kind == "settings":
        return _DriftControl(
            mutate=lambda: replace_plugin_settings(
                home=fixture.pin.app_home,
                plugin_source_roots=(fixture.pin.source_root,),
                plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
                settings={
                    "embedding_target": {
                        "provider_id": pin_fixtures.EMBEDDING_PROVIDER_ID,
                        "model_id": pin_fixtures.FIXTURE_MODEL_ID,
                    }
                },
                expected_revision=fixture.pin.settings_revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            ),
            restore=lambda: None,
        )
    if drift_kind == "provider":
        provider = next(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors_for(
                MEMORY_OBSERVE_CAPABILITY_NAME
            )
            if descriptor.provider_id == pin_fixtures.OBSERVE_PROVIDER_ID
        )
        original = provider.risk_class
        return _DriftControl(
            mutate=lambda: object.__setattr__(provider, "risk_class", RiskClass.LOW),
            restore=lambda: object.__setattr__(provider, "risk_class", original),
        )
    if drift_kind == "source":
        manifest_path = fixture.pin.source_root / "memory_pin_materialization" / "plugin.json"
        original = manifest_path.read_text(encoding="utf-8")

        def mutate_source() -> None:
            manifest = json.loads(original)
            manifest["version"] = "9.9.9"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

        return _DriftControl(
            mutate=mutate_source,
            restore=lambda: manifest_path.write_text(original, encoding="utf-8"),
        )
    raise AssertionError(f"unsupported callback drift kind: {drift_kind}")


def _second_provider_callback_drift(
    fixture: _ProfilePinFixture,
    *,
    provider_id: str,
    drift_kind: str,
) -> _DriftControl:
    if drift_kind == "provider":
        provider = next(
            descriptor
            for descriptor in fixture.runtime.active_capabilities.descriptors_for(
                MEMORY_OBSERVE_CAPABILITY_NAME
            )
            if descriptor.provider_id == provider_id
        )
        original = provider.risk_class
        return _DriftControl(
            mutate=lambda: object.__setattr__(provider, "risk_class", RiskClass.LOW),
            restore=lambda: object.__setattr__(provider, "risk_class", original),
        )
    if drift_kind == "source":
        manifest_path = fixture.pin.source_root / "memory_plan_provider_2" / "plugin.json"
        original = manifest_path.read_text(encoding="utf-8")

        def mutate_source() -> None:
            manifest = json.loads(original)
            manifest["version"] = "9.9.9"
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )

        return _DriftControl(
            mutate=mutate_source,
            restore=lambda: manifest_path.write_text(original, encoding="utf-8"),
        )
    raise AssertionError(f"unsupported later-lane drift kind: {drift_kind}")


def _equal_memory_route_reference_replacement(
    fixture: _ProfilePinFixture,
    *,
    replacement_kind: str,
) -> _DriftControl:
    if replacement_kind == "provider":
        registry = fixture.runtime.active_capabilities
        buckets = object.__getattribute__(registry, "_descriptors_by_capability")
        bucket = buckets[MEMORY_RECALL_CAPABILITY_NAME]
        original = next(
            descriptor
            for descriptor in bucket
            if descriptor.provider_id == pin_fixtures.RECALL_PROVIDER_ID
        )
        replacement = replace(original)

        def mutate_provider() -> None:
            bucket.remove(original)
            bucket.add(replacement)

        def restore_provider() -> None:
            bucket.remove(replacement)
            bucket.add(original)

        control = _DriftControl(mutate=mutate_provider, restore=restore_provider)
    elif replacement_kind == "activation":
        original_values = fixture.runtime.activated_manifest_digests
        original = next(
            activation
            for activation in original_values
            if activation.plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="activated_manifest_digests",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "sidecar":
        original_values = fixture.runtime.provider_contract_sidecars
        original = next(
            sidecar
            for sidecar in original_values
            if sidecar.provider_id == pin_fixtures.RECALL_PROVIDER_ID
            and sidecar.contract_digest == MEMORY_RECALL_CONTRACT_DIGEST
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_contract_sidecars",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "load_result":
        original_values = fixture.runtime.plugin_results
        original = next(
            result
            for result in original_values
            if result.plugin_id == pin_fixtures.MEMORY_PLUGIN_ID
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="plugin_results",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "handler":
        original_values = fixture.runtime.provider_handlers
        original = next(
            handler
            for handler in original_values
            if handler.provider_id == pin_fixtures.RECALL_PROVIDER_ID
        )
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_handlers",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    else:
        raise AssertionError(f"unsupported Memory route replacement: {replacement_kind}")
    if replacement != original or replacement is original:
        raise AssertionError("route replacement must be equal but identity-distinct")
    return control


def _equal_retention_route_reference_replacement(
    fixture: _ProfilePinFixture,
    *,
    replacement_kind: str,
) -> _DriftControl:
    provider_id = dependency_fixtures.MODEL_INFER_PROVIDER_ID
    provider_plugin_id = dependency_fixtures.MODEL_PROVIDER_PLUGIN_ID
    if replacement_kind == "provider":
        registry = fixture.runtime.active_capabilities
        buckets = object.__getattribute__(registry, "_descriptors_by_capability")
        bucket = buckets[MODEL_INFER_CAPABILITY_NAME]
        original = next(
            descriptor for descriptor in bucket if descriptor.provider_id == provider_id
        )
        replacement = replace(original)

        def mutate_provider() -> None:
            bucket.remove(original)
            bucket.add(replacement)

        def restore_provider() -> None:
            bucket.remove(replacement)
            bucket.add(original)

        control = _DriftControl(mutate=mutate_provider, restore=restore_provider)
    elif replacement_kind == "activation":
        original_values = fixture.runtime.activated_manifest_digests
        original = next(value for value in original_values if value.plugin_id == provider_plugin_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="activated_manifest_digests",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "sidecar":
        original_values = fixture.runtime.provider_contract_sidecars
        original = next(value for value in original_values if value.provider_id == provider_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_contract_sidecars",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "load_result":
        original_values = fixture.runtime.plugin_results
        original = next(value for value in original_values if value.plugin_id == provider_plugin_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="plugin_results",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "handler":
        original_values = fixture.runtime.provider_handlers
        original = next(value for value in original_values if value.provider_id == provider_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="provider_handlers",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "authority":
        original_values = fixture.runtime.model_inference_authorities
        original = next(value for value in original_values if value.provider_id == provider_id)
        replacement = replace(original)
        control = _tuple_reference_replacement(
            fixture.runtime,
            field_name="model_inference_authorities",
            original_values=original_values,
            original=original,
            replacement=replacement,
        )
    elif replacement_kind == "handler_callable":
        original = next(
            value for value in fixture.runtime.provider_handlers if value.provider_id == provider_id
        )
        original_callable = object.__getattribute__(original, "handler")
        replacement_callable = (
            (lambda _request, _context: None)
            if original.accepts_context
            else (lambda _request: None)
        )
        return _DriftControl(
            mutate=lambda: object.__setattr__(original, "handler", replacement_callable),
            restore=lambda: object.__setattr__(original, "handler", original_callable),
        )
    else:
        raise AssertionError(f"unsupported retention route replacement: {replacement_kind}")
    if replacement != original or replacement is original:
        raise AssertionError("route replacement must be equal but identity-distinct")
    return control


def _tuple_reference_replacement(
    owner: object,
    *,
    field_name: str,
    original_values: tuple[Any, ...],
    original: object,
    replacement: object,
) -> _DriftControl:
    replacement_values = tuple(
        replacement if value is original else value for value in original_values
    )
    return _DriftControl(
        mutate=lambda: object.__setattr__(owner, field_name, replacement_values),
        restore=lambda: object.__setattr__(owner, field_name, original_values),
    )


def _admit_pin_recall(
    fixture: _ProfilePinFixture,
    scope_id: str,
):
    selections = (
        replace(
            pin_fixtures._recall_selection(scope_id),
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        ),
    )
    return _admit_memory_recall_profile_plan(
        home=fixture.pin.app_home,
        plugin_source_roots=(fixture.pin.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryRecallPrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=_begin_pin_recall(fixture, selections),
    )


def _admit_pin_observe(
    fixture: _ProfilePinFixture,
    scope_id: str,
):
    selections = (
        replace(
            pin_fixtures._observe_selection(scope_id),
            participant_ordinal=0,
            policy=MemoryPolicyProfile(_PERSISTENCE_ADMITTED_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
        ),
    )
    return _admit_memory_observe_profile_plan(
        home=fixture.pin.app_home,
        plugin_source_roots=(fixture.pin.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        prebinding_plan=_MemoryObservePrebindingPlan(
            caller_plugin_id=profile_fixtures._AGENT_PLUGIN_ID,
            selections=selections,
        ),
        admission_lease=_begin_pin_observe(fixture, selections),
    )


if __name__ == "__main__":
    unittest.main()
