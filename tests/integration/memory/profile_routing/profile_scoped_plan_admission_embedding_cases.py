from __future__ import annotations

from contextlib import closing

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON,
    _MemoryActiveGenerationVectorSpaceMismatch,
)
from branespace.app.services.models.embedding.bindings import (
    _resolve_compatible_profile_scoped_model_embedding_operation_binding as _resolve_compatible_profile_binding,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from tests.integration.memory.profile_routing.profile_scoped_plan_admission_support import (
    _BOUNDED_LIMITS_ID,
    _GENERIC_FUNCTION_OWNERS,
    _GENERIC_SOURCE_HASHES,
    _PERSISTENCE_ADMITTED_POLICY_ID,
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_PROVIDER_ID,
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    MODEL_PROVIDER_PLUGIN_ID,
    Any,
    Callable,
    MemoryLimitsProfile,
    MemoryOperationPlanError,
    MemoryPolicyProfile,
    ModelInferenceDownstreamProviderRequirementDescriptor,
    Path,
    _admit_memory_observe_profile_plan,
    _admit_pin_observe,
    _admit_pin_recall,
    _begin_pin_observe,
    _build_profile_pin_fixture,
    _DriftControl,
    _equal_memory_route_reference_replacement,
    _equal_retention_route_reference_replacement,
    _exact_resolver,
    _LoggedRuntimeGetattributeNoise,
    _LoggedRuntimePropertyNoise,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _pin_retention_dependency,
    _prepare_agent_run_memory_aware_outer_prebinding,
    _read_prepared_memory_profile_active_generation_pin_database,
    _resolve_profile_scoped_model_embedding_operation_binding,
    _selected_embedding_options_resolver,
    active_generation_binding_resolution,
    active_generation_participant_materialization,
    asyncio,
    hashlib,
    inspect,
    load_plugin_runtime_providers,
    memory_plan_currentness,
    mount_plugin_runtime,
    patch,
    pin_fixtures,
    profile_fixtures,
    replace,
    tempfile,
)


class MemoryProfileScopedPlanAdmissionEmbeddingCases:
    def test_real_active_generation_vector_drift_is_specialized_and_inert(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_profile_pin_fixture(root)
            self.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
            pin_fixtures._insert_active_generation(fixture.pin)
            drifted_digest = "sha256:" + ("f" * 64)
            self.assertNotEqual(
                drifted_digest,
                fixture.pin.embedding_binding.vector_space_digest,
            )
            provider_database = pin_fixtures.connect_plugin_database(
                pin_fixtures.plugin_database_path(
                    fixture.pin.app_home,
                    plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
                )
            )
            try:
                provider_database.execute(
                    """
                    UPDATE active_generations
                    SET vector_space_digest = ?
                    WHERE memory_scope_id = ?
                    """,
                    (drifted_digest, pin_fixtures.ACTIVE_SCOPE_ID),
                )
            finally:
                provider_database.close()
            provider_state_before = _provider_database_dump(fixture.pin.app_home)
            durable_before = _durable_effect_counts(fixture.pin.app_home)
            call_paths = (
                fixture.pin.memory_handler_log,
                fixture.pin.model_handler_log,
            )
            calls_before = tuple(
                path.read_bytes() if path.exists() else None for path in call_paths
            )

            with (
                patch.object(
                    active_generation_participant_materialization,
                    "_resolve_active_embedding_binding_profile",
                    wraps=(
                        active_generation_participant_materialization._resolve_active_embedding_binding_profile
                    ),
                ) as resolve_active_profile,
                self.assertRaises(_MemoryActiveGenerationVectorSpaceMismatch) as raised,
            ):
                _admit_pin_recall(fixture, pin_fixtures.ACTIVE_SCOPE_ID)

            resolve_active_profile.assert_called_once()
            self.assertEqual(
                resolve_active_profile.call_args.kwargs["resolved"].vector_space_digest,
                drifted_digest,
            )
            self.assertEqual(
                str(raised.exception),
                MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON,
            )
            self.assertNotIn(drifted_digest, str(raised.exception))
            self.assertEqual(
                tuple(path.read_bytes() if path.exists() else None for path in call_paths),
                calls_before,
            )
            self.assertEqual(
                _durable_effect_counts(fixture.pin.app_home),
                durable_before,
            )
            self.assertEqual(
                _provider_database_dump(fixture.pin.app_home),
                provider_state_before,
            )

    def test_legacy_vector_survives_scoped_release_and_repeated_profile_revalidation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_pin_fixture(Path(tmpdir))
            current_mounted_runtime = None
            admitted = None
            try:
                pin_fixtures._insert_active_generation(fixture.pin)
                legacy_binding = fixture.pin.embedding_binding
                provider_state_before = _provider_database_dump(fixture.pin.app_home)
                pin_fixtures._replace_embedding_provider_release(
                    fixture.pin,
                    change_included_artifact=False,
                )
                current_runtime = load_plugin_runtime_providers(
                    home=fixture.pin.app_home,
                    plugin_source_roots=(fixture.pin.source_root,),
                )
                current_mounted_runtime = mount_plugin_runtime(
                    home=fixture.pin.app_home,
                    loading_result=current_runtime,
                    source_roots=(fixture.pin.source_root,),
                )
                current_outer_prebinding = _prepare_agent_run_memory_aware_outer_prebinding(
                    home=fixture.pin.app_home,
                    plugin_source_roots=(fixture.pin.source_root,),
                    mounted_runtime=current_mounted_runtime,
                    agent_provider_id=profile_fixtures._AGENT_PROVIDER_ID,
                    model_provider_id=profile_fixtures._MODEL_PROVIDER_ID,
                    model_id=profile_fixtures._MODEL_ID,
                )
                current_agent_activation = next(
                    activation
                    for activation in current_runtime.activated_manifest_digests
                    if activation.plugin_id == profile_fixtures._AGENT_PLUGIN_ID
                )
                current_fixture = replace(
                    fixture,
                    runtime=current_runtime,
                    mounted_runtime=current_mounted_runtime,
                    outer_prebinding=current_outer_prebinding,
                    agent_activation=current_agent_activation,
                )
                compatibility_results: list[tuple[Any, Any]] = []
                original_compatibility = _resolve_compatible_profile_binding

                def capture_compatible_binding(**kwargs: object) -> tuple[Any, Any]:
                    result = original_compatibility(**kwargs)  # type: ignore[arg-type]
                    compatibility_results.append(result)
                    return result

                with patch.object(
                    active_generation_binding_resolution,
                    "_resolve_compatible_profile_scoped_model_embedding_operation_binding",
                    side_effect=capture_compatible_binding,
                ):
                    admitted = _admit_pin_recall(
                        current_fixture,
                        pin_fixtures.ACTIVE_SCOPE_ID,
                    )

                self.assertEqual(len(compatibility_results), 1)
                compatible_binding, compatible_seal = compatibility_results[0]
                query_embedding = admitted.plan.participants[0].selection.dependency.query_embedding
                self.assertIsNotNone(query_embedding)
                assert query_embedding is not None
                self.assertIs(query_embedding.binding, compatible_binding)
                self.assertEqual(
                    query_embedding.binding.vector_space,
                    legacy_binding.vector_space,
                )
                self.assertEqual(
                    query_embedding.binding.vector_space_digest,
                    legacy_binding.vector_space_digest,
                )
                self.assertNotEqual(
                    query_embedding.binding.provider_runtime_artifact_revision,
                    legacy_binding.provider_runtime_artifact_revision,
                )
                current_provider_activation = next(
                    activation
                    for activation in current_runtime.activated_manifest_digests
                    if activation.plugin_id == pin_fixtures.EMBEDDING_PROVIDER_PLUGIN_ID
                )
                self.assertEqual(
                    query_embedding.binding.provider_runtime_artifact_revision,
                    current_provider_activation.runtime_artifact_revision,
                )
                self.assertEqual(
                    query_embedding.binding.provider_activated_manifest_digest,
                    current_provider_activation.manifest_digest,
                )

                for _ in range(2):
                    active_generation_participant_materialization._revalidate_profile_scoped_model_embedding_operation_binding(
                        plugin_source_roots=(fixture.pin.source_root,),
                        runtime_snapshot=current_runtime,
                        seal=compatible_seal,
                    )

                self.assertEqual(
                    _provider_database_dump(fixture.pin.app_home),
                    provider_state_before,
                )
                self.assertFalse(fixture.pin.memory_handler_log.exists())
                self.assertFalse(fixture.pin.model_handler_log.exists())
            finally:
                if admitted is not None:
                    admitted._revoke()
                if current_mounted_runtime is not None:
                    asyncio.run(current_mounted_runtime.stop())
                asyncio.run(fixture.mounted_runtime.stop())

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
            original_resolver = _resolve_profile_scoped_model_embedding_operation_binding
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
                        active_generation_binding_resolution,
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
            original_read = _read_prepared_memory_profile_active_generation_pin_database

            def drift_before_read(**kwargs: object) -> object:
                drift.mutate()
                return original_read(**kwargs)  # type: ignore[arg-type]

            object.__setattr__(selected_resolver, "resolver", counting_resolver)
            try:
                with (
                    patch.object(
                        active_generation_participant_materialization,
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
                if reference.provider_id == MODEL_INFER_PROVIDER_ID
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
                            provider_id=MODEL_INFER_PROVIDER_ID,
                            provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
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
                provider_id = MODEL_INFER_PROVIDER_ID
                provider_plugin_id = MODEL_PROVIDER_PLUGIN_ID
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
                with self.assertRaises(MemoryOperationPlanError):
                    memory_plan_currentness._profile_retention_validation_runtime_snapshot(
                        noisy_runtime,
                        selected_provider_id=MODEL_INFER_PROVIDER_ID,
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
                memory_plan_currentness._revalidate_memory_retention_inference_currentness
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
                        active_generation_binding_resolution,
                        "_revalidate_memory_retention_inference_currentness",
                        side_effect=revalidate_with_retention_only_noise,
                    ),
                    patch.object(
                        memory_plan_currentness,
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

            original_profile_resolver = _resolve_profile_scoped_model_embedding_operation_binding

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
                        active_generation_binding_resolution,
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
                    _resolve_profile_scoped_model_embedding_operation_binding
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
                            active_generation_binding_resolution,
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
                inspect.getsource(getattr(_GENERIC_FUNCTION_OWNERS[name], name)).encode()
            ).hexdigest()
            for name in _GENERIC_SOURCE_HASHES
        }
        self.assertEqual(actual, _GENERIC_SOURCE_HASHES)


def _durable_effect_counts(app_home: Path) -> tuple[int, ...]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        return tuple(
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "jobs",
                "runs",
                "moves",
                "branes",
                "relations",
                "events",
                "agent_run_sequential_supervised_challenges",
            )
        )


def _provider_database_dump(app_home: Path) -> str:
    connection = pin_fixtures.connect_plugin_database(
        pin_fixtures.plugin_database_path(
            app_home,
            plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
        )
    )
    try:
        return "\n".join(connection.iterdump())
    finally:
        connection.close()
