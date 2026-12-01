from __future__ import annotations

from .profile_scoped_plan_admission_support import (
    UUID,
    Barrier,
    Path,
    Thread,
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _begin_profile_recall,
    _FatalProbe,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryProfileScopedCallerUnavailable,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
    _MemoryRecallProfilePlanAdmissionLease,
    _profile_recall_selections,
    active_generation_binding_resolution,
    active_generation_plan_admission,
    active_generation_profile_participant_admission,
    asyncio,
    mount_plugin_runtime,
    patch,
    profile_fixtures,
    tempfile,
    uuid4,
)


class MemoryProfileScopedPlanAdmissionClaimCases:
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
                    active_generation_profile_participant_admission,
                    "_profile_memory_route_source_evidence",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_profile_participant_admission,
                    "_exact_memory_profile_pin_resolver_or_none",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_binding_resolution,
                    "_prepare_memory_active_generation_pin_database",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_binding_resolution,
                    "resolve_activated_plugin_settings_schema",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_binding_resolution,
                    "get_plugin_settings",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_binding_resolution,
                    "_resolve_profile_scoped_model_embedding_operation_binding",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_binding_resolution,
                    "uuid4",
                    side_effect=forbidden,
                ),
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
                patch.object(
                    active_generation_binding_resolution,
                    "uuid4",
                ) as nonce_allocator,
                patch.object(
                    active_generation_profile_participant_admission,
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
                    active_generation_profile_participant_admission,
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
                runtime_observation,
            ) -> _MemoryRecallPrebindingSelection:
                events.append(f"claim:{selection.participant_ordinal}")
                return original_claim(
                    owner, selection=selection, runtime_observation=runtime_observation
                )

            with (
                patch.object(
                    active_generation_binding_resolution,
                    "uuid4",
                    side_effect=allocate_uuid,
                ),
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
            self.assertEqual(
                events,
                [
                    "allocate",
                    "allocate",
                    *(f"claim:{selection.participant_ordinal}" for selection in selections),
                ],
            )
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
                        active_generation_binding_resolution,
                        "uuid4",
                        side_effect=fatal,
                    )
                else:
                    nonce_patch = patch.object(
                        active_generation_binding_resolution,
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
                            active_generation_profile_participant_admission,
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
            original_admit = active_generation_profile_participant_admission._admit_memory_recall_profile_participant

            def claim_then_pause(
                owner: _MemoryRecallProfilePlanAdmissionLease,
                *,
                selection: _MemoryRecallPrebindingSelection,
                runtime_observation,
            ) -> _MemoryRecallPrebindingSelection:
                snapshot = original_claim(
                    owner, selection=selection, runtime_observation=runtime_observation
                )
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
                    active_generation_plan_admission,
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
            original_admit = active_generation_profile_participant_admission._admit_memory_recall_profile_participant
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
                    active_generation_plan_admission,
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
