from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.inspection.options import (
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
from branespace.app.services.computer_executions.direct.queries import (
    list_mounted_computer_resources,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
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
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.substrate.persistence import test_conversation_storage as _storage_base
from tests.integration.substrate.persistence import test_runtime_storage as _runtime_base
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    COMPUTER_PLUGIN_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
)
from tests.support.memory.operations.operation_plans import (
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
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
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
                "branespace.app.services.agents.runs.sequential.inspection.options.resolve_model_provider_option",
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
                    "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
                    side_effect=AssertionError("exact availability must not enumerate models"),
                ) as list_options,
                patch(
                    "branespace.app.services.agents.runs.sequential.inspection.options.resolve_model_provider_option",
                    return_value=replace(
                        listed, model_id=exact_model_id, supports_image_input=True
                    ),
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
        self.assertIs(result.options.model_options[0].supports_image_input, True)
        self.assertNotIn("supports_image_input", result.options.model_options[0].payload)

    def test_projection_is_exact_safe_non_authorizing_and_candidate_scoped(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                memory_mode="bound",
            ) as fixture,
            patch(
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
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
                "branespace.app.services.agents.runs.sequential.inspection.options._model_witnesses",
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

    def test_participant_disabled_during_inspection_invalidates_the_options(self) -> None:
        disabled_plugins = []

        def inspect_then_disable(plugin_id, **values):
            records = list_mounted_computer_resources(**values)
            change = disable_plugin(
                home=values["home"],
                storage_provider=values["storage_provider"],
                plugin_id=plugin_id,
                command_origin="local.cli",
            )
            if change.changed:
                disabled_plugins.append(plugin_id)
            return records

        for plugin_id in (MODEL_PROVIDER_PLUGIN_ID, PROVIDER_ONE_PLUGIN_ID, COMPUTER_PLUGIN_ID):
            with (
                self.subTest(plugin_id=plugin_id),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(
                    Path(temporary), handler_source=_HANDLER_SOURCE, memory_mode="bound"
                ) as fixture,
                patch(
                    "branespace.app.services.agents.runs.sequential.inspection.options."
                    "list_model_provider_options_from_mounted_runtime",
                    side_effect=lambda **values: _model_options_result(
                        fixture, requested_provider_id=values["provider_id"]
                    ),
                ),
            ):
                candidate = SequentialRunMemoryScopeCandidate(
                    _provider_id(1, "recall"), _provider_id(1, "observe"), _MEMORY_SCOPE_ID
                )
                options = _query(fixture, memory_scope_candidates=(candidate,)).options
                assert options is not None
                self.assertTrue(options.model_options)
                self.assertTrue(options.memory_bound_options)
                self.assertTrue(options.computer_options)

                with patch(
                    "branespace.app.services.agents.runs.sequential.inspection.options."
                    "list_mounted_computer_resources",
                    side_effect=partial(inspect_then_disable, plugin_id),
                ):
                    result = _query(fixture, memory_scope_candidates=(candidate,))
                self.assertIn(plugin_id, disabled_plugins)
                self.assertIs(result.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
                self.assertIsNone(result.options)

    def test_explicit_agent_has_no_fallback_and_failures_are_sanitized(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
            ) as fixture,
        ):
            with patch(
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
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
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
                side_effect=RuntimeError(_PRIVATE_MARKER),
            ):
                failed = _query(fixture)
            self.assertIs(failed.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
            self.assertEqual(failed.reason, SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
            self.assertNotIn(_PRIVATE_MARKER, repr(failed))
            self.assertNotIn(_PRIVATE_MARKER, failed.reason or "")

            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
                    side_effect=AssertionError("exact availability must not enumerate models"),
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.inspection.options.resolve_model_provider_option",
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
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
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
                "branespace.app.services.agents.runs.sequential.inspection.options.list_model_provider_options_from_mounted_runtime",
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


class SelectedSequentialOptionsContract:
    def test_real_selected_model_computer_options_and_partial_profile_guards(self):
        from branespace.app.services.agents.sequential_presets import (
            create_sequential_agent_run_composition_preset_v5,
            inspect_sequential_agent_run_composition_preset_availability,
        )
        from branespace.app.services.agents.sequential_presets.storage import (
            select_sequential_profile_storage,
        )
        from branespace.app.services.extensions.runtime import (
            load_plugin_runtime_providers,
            mount_plugin_runtime,
        )
        from tests.support.agents.sequential import runtime as sequential
        from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT

        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir)
            call_log = source / "computer-calls.log"
            sequential._write_computer_plugin(
                source,
                response_payload={"schema_version": 1, "outcome": "launch_failed"},
                call_log_path=call_log,
            )
            roots = (
                CORE_PLUGIN_SOURCE_ROOT,
                Path(os.environ["BRANESPACE_TEST_ENGINE_ROOT"]),
                source,
            )
            agent_plugin = "ai.branespace.core.agentic_engine"
            agent_provider = agent_plugin + ".agent_run.sequential_trusted_host"
            model_plugin = "ai.branespace.provider.openai"
            model_provider = model_plugin + ".default"
            compaction_plugin = "ai.branespace.context.compaction"
            for plugin in (
                model_plugin,
                compaction_plugin,
                sequential.COMPUTER_PLUGIN_ID,
                agent_plugin,
            ):
                result = _runtime_base.RuntimeStorageContract.activate(self, plugin, roots)
                self.assertTrue(result.activated, result.failure_detail)
            runtime = load_plugin_runtime_providers(
                home=self.home,
                storage_provider=self.provider,
                plugin_source_roots=roots,
            )
            mounted = mount_plugin_runtime(
                home=self.home, source_roots=roots, loading_result=runtime
            )
            self.addCleanup(lambda: asyncio.run(mounted.stop()))
            context = select_sequential_profile_storage(self.home, self.provider)
            args = dict(
                home=self.home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                agent_provider_id=agent_provider,
                exact_model_provider_id=model_provider,
                exact_model_id="gpt-5.6",
                exact_model_only=True,
                storage_context=context,
            )
            result = query_sequential_run_composition_options(**args)
            self.assertEqual(
                result.state, SequentialRunCompositionOptionsState.READY, result.reason
            )
            self.assertEqual(result.options.model_options[0].model_id, "gpt-5.6")
            self.assertEqual(len(result.options.computer_options), 1)
            created = create_sequential_agent_run_composition_preset_v5(
                home=self.home,
                storage_provider=self.provider,
                display_name="Selected profile",
                agent_provider_id=agent_provider,
                agent_provider_plugin_id=agent_plugin,
                model_provider_id=model_provider,
                model_provider_plugin_id=model_plugin,
                model_id="gpt-5.6",
                memory_mode="disabled",
                memory_plugin_id=None,
                memory_recall_provider_id=None,
                memory_observe_provider_id=None,
                memory_scope_id=None,
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                computer_selection_id=result.options.computer_options[0].computer_selection_id,
                command_origin="local.cli",
            ).preset
            availability_args = dict(
                home=self.home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                storage_context=context,
            )
            available = inspect_sequential_agent_run_composition_preset_availability(
                created,
                **availability_args,
            )
            self.assertEqual(available.state, "available", available.reason)
            with (
                patch(
                    "branespace.app.services.agents.sequential_presets.availability."
                    "prepare_sequential_memory_child_authority",
                    side_effect=AssertionError("partial profile must not prepare local Memory"),
                ),
                patch(
                    "branespace.app.services.agents.sequential_presets.availability."
                    "resolve_agent_tool_provider_option",
                    side_effect=AssertionError(
                        "partial profile must not inspect local tool checks"
                    ),
                ),
            ):
                for replacement in (
                    {"memory_mode": "bound", "memory_plugin_id": "fixture.memory"},
                    {"image_generation_provider_id": "fixture.image"},
                    {"web_search_provider_id": "fixture.search"},
                ):
                    blocked = inspect_sequential_agent_run_composition_preset_availability(
                        replace(created, **replacement),
                        **availability_args,
                    )
                    self.assertEqual(blocked.state, "indeterminate")
            candidates = (
                SequentialRunMemoryScopeCandidate(
                    memory_recall_provider_id="fixture.memory.recall",
                    memory_observe_provider_id="fixture.memory.observe",
                    memory_scope_id="fixture.memory.scope",
                ),
            )
            blocked = query_sequential_run_composition_options(
                **args,
                memory_scope_candidates=candidates,
            )
            self.assertEqual(blocked.state, SequentialRunCompositionOptionsState.READY)
            self.assertEqual(blocked.options.memory_bound_options, ())
            disable_plugin(
                home=self.home,
                storage_provider=self.provider,
                plugin_id=model_plugin,
                command_origin="local.cli",
            )
            stale = query_sequential_run_composition_options(**args)
            self.assertEqual(stale.state, SequentialRunCompositionOptionsState.UNAVAILABLE)
            self.assertFalse(call_log.exists())
        if hasattr(self, "destination"):
            self.assertFalse(database_path(self.home).exists())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT"), "standalone source not supplied"
)
class SQLiteSelectedSequentialOptionsTests(SelectedSequentialOptionsContract, unittest.TestCase):
    setUp = _runtime_base.SQLiteRuntimeStorageTests.setUp
    reopen = _runtime_base.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL/source not supplied",
)
class PostgreSQLSelectedSequentialOptionsTests(
    SelectedSequentialOptionsContract, unittest.TestCase
):
    setUp = _storage_base.PostgreSQLConversationStorageTests.setUp
    reopen = _storage_base.PostgreSQLConversationStorageTests.reopen
