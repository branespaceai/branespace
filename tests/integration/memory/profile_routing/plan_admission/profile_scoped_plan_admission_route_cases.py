from __future__ import annotations

from .profile_scoped_plan_admission_support import (
    _BOUNDED_LIMITS_ID,
    _NO_PERSISTENCE_POLICY_ID,
    _PERSISTENCE_ADMITTED_POLICY_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MODEL_INFER_CAPABILITY_NAME,
    Any,
    Callable,
    MemoryActiveGenerationPinResolverReference,
    MemoryCorpusUnavailable,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    Path,
    _admit_memory_observe_profile_participant,
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_participant,
    _admit_memory_recall_profile_plan,
    _admit_pin_observe,
    _admit_pin_recall,
    _begin_memory_observe_profile_caller_construction,
    _begin_pin_observe,
    _begin_profile_recall,
    _build_dependency_fixture,
    _build_profile_pin_fixture,
    _CertifiedUnpinnedMemoryObserveParticipant,
    _dependent_selections,
    _DriftControl,
    _empty_observe_callback_drift,
    _exact_resolver,
    _HostileResolverNoise,
    _lane_zero_drift,
    _LoggedResolverNoise,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _prepare_agent_run_memory_aware_outer_prebinding,
    _profile_recall_selections,
    _read_prepared_memory_profile_active_generation_pin_database,
    _resolve_profile_scoped_model_embedding_operation_binding,
    _resolver_globals,
    _second_provider_callback_drift,
    active_generation_binding_resolution,
    active_generation_participant_materialization,
    active_generation_plan_admission,
    active_generation_profile_participant_admission,
    asyncio,
    install_enable_activate_plugin,
    load_plugin_runtime_providers,
    memory_plan_preparation,
    mount_plugin_runtime,
    patch,
    pin_fixtures,
    plan_fixtures,
    profile_fixtures,
    replace,
    tempfile,
)


class MemoryProfileScopedPlanAdmissionRouteCases:
    def test_unpinned_profile_certifications_share_pure_host_observation(self):
        from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
            _prepare_sequential_bound_memory,
        )
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.sqlite.transactions import fixed_reads
        from branespace.data_layer.transactions.connections import StorageVisitCounter
        from tests.integration.agents.runs.sequential.memory.test_outer_prebinding import (
            SequentialMemoryOuterPrebindingTests,
        )
        from tests.support.memory.operations.operation_plan_dependencies import (
            MODEL_INFER_PROVIDER_ID,
            RETENTION_MODEL_ID,
        )

        harness = SequentialMemoryOuterPrebindingTests()
        harness.setUp()
        self.addCleanup(harness.tearDown)
        publication = harness.fixture.runtime._publication_metadata
        observed_lanes = []
        original_recall = active_generation_profile_participant_admission._certify_unpinned_memory_recall_profile_participant
        original_observe = active_generation_profile_participant_admission._certify_unpinned_memory_observe_profile_participant

        def certify(original, **kwargs):
            with patch.object(
                fixed_reads,
                "observe_preparation_current",
                side_effect=AssertionError("pure host certification reopened runtime read"),
            ):
                lane = original(**kwargs)
            observed_lanes.append(lane)
            return lane

        recall, observe = harness._selections()
        counter = StorageVisitCounter()
        with (
            PreparationObservations(
                provider=publication.storage_provider,
                history=publication.history,
                require_local=lambda: None,
            ) as owner,
            patch.object(
                active_generation_profile_participant_admission,
                "_certify_unpinned_memory_recall_profile_participant",
                new=lambda **kwargs: certify(original_recall, **kwargs),
            ),
            patch.object(
                active_generation_profile_participant_admission,
                "_certify_unpinned_memory_observe_profile_participant",
                new=lambda **kwargs: certify(original_observe, **kwargs),
            ),
            counter.capture(),
        ):
            prepared = _prepare_sequential_bound_memory(
                app_home=harness.fixture.app_home,
                source_roots=(harness.fixture.source_root,),
                mounted_runtime=harness.mounted,
                worker_facet=harness.facet,
                model_provider_id=MODEL_INFER_PROVIDER_ID,
                model_id=RETENTION_MODEL_ID,
                recall_selection=recall,
                observe_selection=observe,
                host_observations=owner,
            )
            prepared.revoke()
        self.assertEqual(len(observed_lanes), 2)
        self.assertLessEqual(counter.snapshot()["visits"], 3)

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
                    active_generation_profile_participant_admission,
                    "_exact_memory_profile_pin_resolver_or_none",
                    side_effect=forbidden,
                ),
                patch.object(
                    active_generation_participant_materialization,
                    "_prepare_memory_profile_active_generation_pin_database",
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
            original_read = _read_prepared_memory_profile_active_generation_pin_database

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
                        active_generation_participant_materialization,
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
            with self.assertRaises(MemoryCorpusUnavailable):
                retained_database.snapshot()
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
            memory, model_call_log = _build_dependency_fixture(root)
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
            source_selection, _ = _dependent_selections(memory)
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
            self.assertEqual(plan_fixtures._total_calls(memory), 0)
            self.assertFalse(model_call_log.exists())
            admitted._revoke()

    def test_lane_one_provider_lifecycle_or_handler_drift_revokes_both_lanes(self) -> None:
        for drift_kind in ("provider", "lifecycle", "handler"):
            with self.subTest(drift_kind=drift_kind), tempfile.TemporaryDirectory() as tmpdir:
                fixture = profile_fixtures._build_fixture(Path(tmpdir))
                selections = _profile_recall_selections(fixture)
                lease = _begin_profile_recall(fixture, selections)
                first_provider_id = selections[0].provider_id
                admitted_lanes: list[object] = []
                original_admit = _admit_memory_recall_profile_participant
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
                            active_generation_plan_admission,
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
            original_prepare = memory_plan_preparation._prepare_memory_recall_profile_participant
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
                        active_generation_participant_materialization,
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
                original_resolver = _resolve_profile_scoped_model_embedding_operation_binding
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
                            active_generation_binding_resolution,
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
        for drift_kind in ("lifecycle", "provider"):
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
                original_resolver = _resolve_profile_scoped_model_embedding_operation_binding
                restore = _second_provider_callback_drift(
                    fixture,
                    provider_id=earlier_selection.provider_id,
                    drift_kind=drift_kind,
                )
                original_admit = _admit_memory_observe_profile_participant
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
                            active_generation_binding_resolution,
                            "_resolve_profile_scoped_model_embedding_operation_binding",
                            side_effect=resolve_then_drift,
                        ),
                        patch.object(
                            active_generation_plan_admission,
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
