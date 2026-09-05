from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.composition_options import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptions,
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryBoundCompositionOption,
    SequentialRunMemoryScopeCandidate,
    SequentialRunModelCompositionOption,
    _ModelWitness,
    query_sequential_run_composition_options,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_AVAILABLE,
    MODEL_PROVIDER_OPTIONS_READY,
    MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
    ModelProviderOption,
    ModelProviderOptionsResult,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.sequential_runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.memory.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    PROVIDER_TWO_PLUGIN_ID,
    _provider_id,
)

_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': 'unused'}]}\n"
)
_MEMORY_SCOPE_ID = "fixture.memory.scope.personal.v1"
_PRIVATE_MARKER = "private-query-failure-e91ac2"


class SequentialAgentCompositionOptionsTests(unittest.TestCase):
    def test_exact_adapter_supported_model_is_composed_even_when_not_in_default_listing(
        self,
    ) -> None:
        exact_model_id = "account-visible-exact-model"
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
            ) as fixture,
            patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                ),
            ),
        ):
            listed = _model_options_result(
                fixture,
                requested_provider_id=MODEL_INFER_PROVIDER_ID,
            ).options[0]
            with patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "resolve_model_provider_option",
                return_value=replace(listed, model_id=exact_model_id),
            ) as resolve:
                result = _query(
                    fixture,
                    exact_model_provider_id=MODEL_INFER_PROVIDER_ID,
                    exact_model_id=exact_model_id,
                )

            self.assertIs(result.state, SequentialRunCompositionOptionsState.READY)
            assert result.options is not None
            self.assertEqual(
                tuple(option.model_id for option in result.options.model_options),
                (exact_model_id, RETENTION_MODEL_ID),
            )
            self.assertEqual(resolve.call_count, 1)

    def test_exact_only_model_query_does_not_enumerate_provider_catalogs(self) -> None:
        exact_model_id = "account-visible-exact-model"
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
        ):
            listed = _model_options_result(
                fixture,
                requested_provider_id=MODEL_INFER_PROVIDER_ID,
            ).options[0]
            candidate = SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id=_MEMORY_SCOPE_ID,
            )
            with (
                patch(
                    "branespace.app.services.agent_runs.sequential.composition_options."
                    "list_model_provider_options_from_mounted_runtime",
                    side_effect=AssertionError("exact availability must not enumerate models"),
                ) as list_options,
                patch(
                    "branespace.app.services.agent_runs.sequential.composition_options."
                    "resolve_model_provider_option",
                    return_value=replace(listed, model_id=exact_model_id),
                ) as resolve,
            ):
                result = _query(
                    fixture,
                    exact_model_provider_id=MODEL_INFER_PROVIDER_ID,
                    exact_model_id=exact_model_id,
                    exact_model_only=True,
                    memory_scope_candidates=(candidate,),
                )

        self.assertIs(result.state, SequentialRunCompositionOptionsState.READY)
        assert result.options is not None
        self.assertEqual(
            tuple(
                (option.model_provider_id, option.model_id)
                for option in result.options.model_options
            ),
            ((MODEL_INFER_PROVIDER_ID, exact_model_id),),
        )
        self.assertEqual(
            tuple(option.memory_scope_id for option in result.options.memory_bound_options),
            (_MEMORY_SCOPE_ID,),
        )
        list_options.assert_not_called()
        resolve.assert_called_once()

    def test_projection_is_exact_safe_non_authorizing_and_candidate_scoped(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
            patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                ),
            ),
        ):
            grants_before = _grant_snapshot(fixture)
            provider_calls_before = _provider_call_snapshot(fixture)

            without_candidates = _query(fixture)
            self.assertIs(
                without_candidates.state,
                SequentialRunCompositionOptionsState.READY,
            )
            assert without_candidates.options is not None
            self.assertEqual(without_candidates.options.memory_bound_options, ())

            valid = SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id=_MEMORY_SCOPE_ID,
            )
            valid_second = SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=_provider_id(2, "recall"),
                memory_observe_provider_id=_provider_id(2, "observe"),
                memory_scope_id=_MEMORY_SCOPE_ID,
            )
            cross_plugin = SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(2, "observe"),
                memory_scope_id=_MEMORY_SCOPE_ID,
            )
            result = _query(
                fixture,
                memory_scope_candidates=(valid_second, cross_plugin, valid),
            )

            self.assertIs(result.state, SequentialRunCompositionOptionsState.READY)
            self.assertIsNone(result.reason)
            self.assertIsNotNone(result.options)
            assert result.options is not None
            payload = to_json_compatible(result.options.payload)
            self.assertEqual(
                set(payload),
                {
                    "schema_id",
                    "schema_version",
                    "execution_profile",
                    "host_generation_id",
                    "agent_provider_id",
                    "model_options",
                    "memory_disabled_available",
                    "memory_bound_options",
                    "computer_options",
                },
            )
            self.assertEqual(payload["schema_id"], SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID)
            self.assertEqual(payload["schema_version"], 2)
            self.assertEqual(
                payload["execution_profile"],
                AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            )
            self.assertEqual(
                payload["host_generation_id"],
                fixture.binding.payload["host_generation_id"],
            )
            self.assertEqual(payload["agent_provider_id"], AGENT_PROVIDER_ID)
            self.assertIs(payload["memory_disabled_available"], True)
            self.assertEqual(
                payload["model_options"],
                [
                    {
                        "model_provider_id": MODEL_INFER_PROVIDER_ID,
                        "model_id": RETENTION_MODEL_ID,
                        "model_provider_class": "deterministic_test",
                        "model_data_egress_class": "none",
                    }
                ],
            )
            self.assertEqual(
                payload["memory_bound_options"],
                [
                    {
                        "memory_recall_provider_id": _provider_id(1, "recall"),
                        "memory_observe_provider_id": _provider_id(1, "observe"),
                        "memory_plugin_id": PROVIDER_ONE_PLUGIN_ID,
                        "memory_scope_id": _MEMORY_SCOPE_ID,
                    },
                    {
                        "memory_recall_provider_id": _provider_id(2, "recall"),
                        "memory_observe_provider_id": _provider_id(2, "observe"),
                        "memory_plugin_id": PROVIDER_TWO_PLUGIN_ID,
                        "memory_scope_id": _MEMORY_SCOPE_ID,
                    },
                ],
            )
            self.assertEqual(len(payload["computer_options"]), 1)
            computer = payload["computer_options"][0]
            self.assertEqual(
                set(computer),
                {"computer_selection_id", "resource_reference", "descriptor"},
            )
            binding = fixture.computer_resource.binding
            self.assertEqual(
                computer["computer_selection_id"],
                derive_computer_selection_id(
                    provider_plugin_id=binding["provider_plugin_id"],
                    provider_id=binding["provider_id"],
                    provider_resource_id=binding["provider_resource_id"],
                ).value,
            )
            self.assertEqual(
                computer["resource_reference"],
                computer["descriptor"]["resource_reference"],
            )
            self.assertEqual(
                computer["descriptor"],
                to_json_compatible(fixture.computer_plan.payload["safe_resource_descriptor"]),
            )
            forbidden = {
                "activated_manifest_digest",
                "authority_scope",
                "binding_digest",
                "connection_type_id",
                "handler",
                "physical_resource_lock_id",
                "pin",
                "policy_digest",
                "principal_digest",
                "provider_artifact_digest",
                "provider_plugin_id",
                "runtime_artifact_revision",
                "secret",
            }
            self.assertTrue(forbidden.isdisjoint(_nested_keys(payload)))

            model_provider = next(
                provider
                for provider in fixture.mounted_runtime.loading_result.active_capabilities.descriptors_for(
                    MODEL_INFER_CAPABILITY_NAME
                )
                if provider.provider_id == MODEL_INFER_PROVIDER_ID
            )
            model_witnesses = tuple(
                sorted(
                    (
                        _ModelWitness(
                            option=SequentialRunModelCompositionOption(
                                model_provider_id=MODEL_INFER_PROVIDER_ID,
                                model_id=RETENTION_MODEL_ID,
                                model_provider_class="deterministic_test",
                                model_data_egress_class="none",
                            ),
                            provider_plugin_id=model_provider.provider_plugin_id,
                        ),
                        _ModelWitness(
                            option=SequentialRunModelCompositionOption(
                                model_provider_id="zz.memory-owned.model.provider",
                                model_id="memory-owned-model",
                                model_provider_class="deterministic_test",
                                model_data_egress_class="none",
                            ),
                            provider_plugin_id=PROVIDER_ONE_PLUGIN_ID,
                        ),
                    ),
                    key=lambda witness: (
                        witness.option.model_provider_id,
                        witness.option.model_id,
                    ),
                )
            )
            with patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "_model_witnesses",
                return_value=model_witnesses,
            ):
                compatible = _query(
                    fixture,
                    memory_scope_candidates=(valid, valid_second),
                )
            self.assertIs(
                compatible.state,
                SequentialRunCompositionOptionsState.READY,
            )
            assert compatible.options is not None
            self.assertEqual(
                tuple(
                    option.memory_plugin_id for option in compatible.options.memory_bound_options
                ),
                (PROVIDER_TWO_PLUGIN_ID,),
            )
            self.assertEqual(_grant_snapshot(fixture), grants_before)
            self.assertEqual(_provider_call_snapshot(fixture), provider_calls_before)

    def test_explicit_agent_has_no_fallback_and_failures_are_sanitized(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
            ) as fixture,
        ):
            with patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=AssertionError("model query must not run"),
            ):
                missing = _query(
                    fixture,
                    agent_provider_id="ai.branespace.missing.agent",
                )
            self.assertIs(missing.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
            self.assertEqual(missing.reason, SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
            self.assertIsNone(missing.options)

            with patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=RuntimeError(_PRIVATE_MARKER),
            ):
                failed = _query(fixture)
            self.assertIs(failed.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
            self.assertEqual(failed.reason, SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
            self.assertNotIn(_PRIVATE_MARKER, repr(failed))
            self.assertNotIn(_PRIVATE_MARKER, failed.reason or "")

            with (
                patch(
                    "branespace.app.services.agent_runs.sequential.composition_options."
                    "list_model_provider_options_from_mounted_runtime",
                    side_effect=AssertionError("exact availability must not enumerate models"),
                ),
                patch(
                    "branespace.app.services.agent_runs.sequential.composition_options."
                    "resolve_model_provider_option",
                    side_effect=RuntimeError(_PRIVATE_MARKER),
                ),
            ):
                failed_exact = _query(
                    fixture,
                    exact_model_provider_id=MODEL_INFER_PROVIDER_ID,
                    exact_model_id=RETENTION_MODEL_ID,
                    exact_model_only=True,
                )
            self.assertIs(
                failed_exact.state,
                SequentialRunCompositionOptionsState.UNAVAILABLE,
            )
            self.assertEqual(
                failed_exact.reason,
                SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
            )
            self.assertNotIn(_PRIVATE_MARKER, repr(failed_exact))

    def test_empty_model_candidates_stay_empty_without_fallback(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
            ) as fixture,
            patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _unavailable_model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                ),
            ),
        ):
            candidate = SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id=_MEMORY_SCOPE_ID,
            )
            result = _query(fixture, memory_scope_candidates=(candidate,))

            self.assertIs(result.state, SequentialRunCompositionOptionsState.READY)
            assert result.options is not None
            self.assertEqual(result.options.model_options, ())
            self.assertEqual(result.options.memory_bound_options, ())
            self.assertEqual(len(result.options.computer_options), 1)

            with patch(
                "branespace.app.services.agent_runs.sequential.composition_options."
                "list_model_provider_options_from_mounted_runtime",
                side_effect=lambda **values: _unavailable_model_options_result(
                    fixture,
                    requested_provider_id=values["provider_id"],
                    reason=_PRIVATE_MARKER,
                ),
            ):
                malformed = _query(fixture)
            self.assertIs(
                malformed.state,
                SequentialRunCompositionOptionsState.UNAVAILABLE,
            )
            self.assertEqual(
                malformed.reason,
                SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
            )
            self.assertNotIn(_PRIVATE_MARKER, repr(malformed))

    def test_candidate_input_is_closed_bounded_and_checked_before_runtime(self) -> None:
        for invalid_scope_id in ("invalid scope", "X"):
            with self.assertRaises(ValueError) as raised:
                SequentialRunMemoryScopeCandidate(
                    memory_recall_provider_id="memory.recall.example",
                    memory_observe_provider_id="memory.observe.example",
                    memory_scope_id=invalid_scope_id,
                )
            self.assertEqual(
                str(raised.exception),
                SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
            )

        forged = object.__new__(SequentialRunMemoryScopeCandidate)
        object.__setattr__(forged, "memory_recall_provider_id", "memory.recall.example")
        object.__setattr__(forged, "memory_observe_provider_id", "memory.observe.example")
        object.__setattr__(forged, "memory_scope_id", "invalid scope")
        forged_result = query_sequential_run_composition_options(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=object(),  # type: ignore[arg-type]
            agent_provider_id="agent.example",
            memory_scope_candidates=(forged,),
        )
        self.assertIs(
            forged_result.state,
            SequentialRunCompositionOptionsState.UNAVAILABLE,
        )

        forged_option = object.__new__(SequentialRunMemoryBoundCompositionOption)
        object.__setattr__(
            forged_option,
            "memory_recall_provider_id",
            "memory.recall.example",
        )
        object.__setattr__(
            forged_option,
            "memory_observe_provider_id",
            "memory.observe.example",
        )
        object.__setattr__(forged_option, "memory_plugin_id", "memory.plugin.example")
        object.__setattr__(forged_option, "memory_scope_id", "invalid scope")
        with self.assertRaises(ValueError) as forged_output_error:
            SequentialRunCompositionOptions(
                schema_id=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID,
                schema_version=1,
                execution_profile=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                host_generation_id="00000000-0000-4000-8000-000000000001",
                agent_provider_id="agent.example",
                model_options=(),
                memory_disabled_available=True,
                memory_bound_options=(forged_option,),
                computer_options=(),
            )
        self.assertEqual(
            str(forged_output_error.exception),
            SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
        )

        candidates = tuple(
            SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id="memory.recall.example",
                memory_observe_provider_id="memory.observe.example",
                memory_scope_id=f"memory.scope.item_{index}",
            )
            for index in range(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES + 1)
        )
        overflow = query_sequential_run_composition_options(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=object(),  # type: ignore[arg-type]
            agent_provider_id="agent.example",
            memory_scope_candidates=candidates,
        )
        self.assertIs(overflow.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
        self.assertEqual(overflow.reason, SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)

        candidate = candidates[0]
        duplicate = query_sequential_run_composition_options(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=object(),  # type: ignore[arg-type]
            agent_provider_id="agent.example",
            memory_scope_candidates=(candidate, candidate),
        )
        self.assertIs(duplicate.state, SequentialRunCompositionOptionsState.UNAVAILABLE)

        wrong_container = query_sequential_run_composition_options(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=object(),  # type: ignore[arg-type]
            agent_provider_id="agent.example",
            memory_scope_candidates=[candidate],  # type: ignore[arg-type]
        )
        self.assertIs(wrong_container.state, SequentialRunCompositionOptionsState.UNAVAILABLE)

        incomplete_model = query_sequential_run_composition_options(
            home=None,
            plugin_source_roots=(),
            mounted_runtime=object(),  # type: ignore[arg-type]
            agent_provider_id="agent.example",
            exact_model_provider_id="model.provider.example",
        )
        self.assertIs(
            incomplete_model.state,
            SequentialRunCompositionOptionsState.UNAVAILABLE,
        )


def _query(
    fixture: SequentialRuntimeFixture,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    memory_scope_candidates: tuple[SequentialRunMemoryScopeCandidate, ...] = (),
    exact_model_provider_id: str | None = None,
    exact_model_id: str | None = None,
    exact_model_only: bool = False,
):
    return query_sequential_run_composition_options(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        agent_provider_id=agent_provider_id,
        memory_scope_candidates=memory_scope_candidates,
        exact_model_provider_id=exact_model_provider_id,
        exact_model_id=exact_model_id,
        exact_model_only=exact_model_only,
    )


def _model_options_result(
    fixture: SequentialRuntimeFixture,
    *,
    requested_provider_id: str,
) -> ModelProviderOptionsResult:
    self_provider = next(
        provider
        for provider in fixture.mounted_runtime.loading_result.active_capabilities.descriptors_for(
            MODEL_INFER_CAPABILITY_NAME
        )
        if provider.provider_id == requested_provider_id
    )
    activation = next(
        item
        for item in fixture.mounted_runtime.loading_result.activated_manifest_digests
        if item.plugin_id == self_provider.provider_plugin_id
    )
    authority = next(
        item
        for item in fixture.mounted_runtime.loading_result.model_inference_authorities
        if item.provider_id == requested_provider_id
    )
    assert activation.runtime_artifact_revision is not None
    option = ModelProviderOption(
        schema_id=MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
        provider_id=requested_provider_id,
        provider_plugin_id=self_provider.provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        provider_artifact_digest=activation.runtime_artifact_revision,
        model_id=RETENTION_MODEL_ID,
        availability=MODEL_PROVIDER_OPTION_AVAILABLE,
        vector_space=None,
    )
    return ModelProviderOptionsResult(
        app_home=fixture.app_home,
        state=MODEL_PROVIDER_OPTIONS_READY,
        reason=None,
        requested_provider_id=requested_provider_id,
        provider_id=requested_provider_id,
        provider_plugin_id=self_provider.provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
        provider_artifact_digest=activation.runtime_artifact_revision,
        options=(option,),
    )


def _unavailable_model_options_result(
    fixture: SequentialRuntimeFixture,
    *,
    requested_provider_id: str,
    reason: str = MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
) -> ModelProviderOptionsResult:
    return ModelProviderOptionsResult(
        app_home=fixture.app_home,
        state=MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
        reason=reason,
        requested_provider_id=requested_provider_id,
        provider_id=None,
        provider_plugin_id=None,
        capability_name=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        provider_artifact_digest=None,
        options=(),
    )


def _grant_snapshot(fixture: SequentialRuntimeFixture) -> tuple[tuple, tuple]:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        return (
            SQLitePermissionGrantStore(connection).list_grants(),
            SQLiteScopedPermissionGrantStore(connection).list_grants(),
        )


def _provider_call_snapshot(fixture: SequentialRuntimeFixture) -> tuple[bytes | None, ...]:
    paths = (fixture.model_call_log, *fixture.memory_call_logs)
    return tuple(path.read_bytes() if path.exists() else None for path in paths)


def _nested_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if type(value) is dict:
        for key, nested in value.items():
            keys.add(key)
            keys.update(_nested_keys(nested))
    elif type(value) is list:
        for nested in value:
            keys.update(_nested_keys(nested))
    return keys


if __name__ == "__main__":
    unittest.main()
