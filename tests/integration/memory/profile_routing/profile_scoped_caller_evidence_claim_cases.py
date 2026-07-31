from __future__ import annotations

from tests.integration.memory.profile_routing.profile_scoped_caller_evidence_support import (
    _AGENT_PLUGIN_ID,
    _UNAVAILABLE,
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MODEL_INFER_CAPABILITY_NAME,
    ActivatedPluginManifestDigest,
    Barrier,
    MountedPluginRuntime,
    Path,
    PreparedMemoryRecallPlan,
    Thread,
    _AgentRunMemoryAwareOuterPrebinding,
    _begin_memory_recall_profile_caller_construction,
    _begin_observe,
    _begin_recall,
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryProfileScopedCallerUnavailable,
    _MemoryRecallPrebindingSelection,
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryRecallProfilePlanAdmissionLease,
    _new_outer_prebinding,
    _observe_begin_arguments,
    _recall_begin_arguments,
    _total_memory_provider_calls,
    _write_json,
    caller_owners,
    json,
    mount_plugin_runtime,
    patch,
    replace,
)


class MemoryProfileScopedCallerEvidenceClaimCases:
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

    def test_revalidation_racing_claim_revocation_fails_closed(self) -> None:
        fixture = self.fixture
        claim = _begin_recall(fixture)
        barrier = Barrier(2, timeout=10)
        errors: list[BaseException] = []
        revalidate_evidence = caller_owners._revalidate_caller_evidence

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
            caller_owners,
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
