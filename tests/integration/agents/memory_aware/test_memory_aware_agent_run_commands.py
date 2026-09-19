from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import branespace.app.services.agents.runs.memory_aware.authority_commands as memory_aware_authority_commands
import branespace.app.services.agents.runs.memory_aware.commands as memory_aware_commands
import branespace.app.services.agents.runs.memory_aware.profile_preparation as memory_aware_profile_preparation
import branespace.app.services.memory.operation_coordination.plans.retention_dependencies as retention_dependencies
from branespace.app.services.agents.runs.core.dtos import (
    MemoryAwareAgentRunInvocationResult,
)
from branespace.app.services.agents.runs.memory_aware import (
    AgentRunMemoryObserveSelection,
    AgentRunMemoryRecallSelection,
    MemoryAwareAgentRunProfilePlan,
    MemoryAwareAgentRunProfileValidationError,
    grant_memory_aware_agent_run_observe_authority,
    grant_memory_aware_agent_run_recall_authority,
    invoke_memory_aware_agent_run_from_local_operator,
    revoke_memory_aware_agent_run_recall_authority,
)
from branespace.app.services.agents.runs.memory_aware.authority import (
    _AgentRunMemoryAwareAuthorityState,
)
from branespace.app.services.agents.runs.memory_aware.execution import (
    _AgentRunMemoryAwareExecutionAuthorityDenied,
    _AgentRunMemoryAwareExecutionUnavailable,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import (
    ProviderContractSidecarResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    MemoryOperationAuthorityCommandError,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    ModelProviderOptionInspection,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.runtime.store import read_jobs
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
)
from tests.support.agents.memory_aware.coordination import (
    _MODEL_OUTPUT_SENTINEL,
    _build_profile_fixture_with_model,
)
from tests.support.agents.memory_aware.execution import (
    _agent_runtime_source,
    _grant_final_model_authority,
    _request,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _model_infer_contract_reference,
    _write_model_provider,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    CORE_MEMORY_MANIFEST,
    PROVIDER_ONE_PLUGIN_ID,
    PROVIDER_TWO_PLUGIN_ID,
    _Fixture,
    _provider_id,
    _write_caller,
    _write_provider,
)
from tests.support.memory.providers.plugin import model_selector_schema
from tests.support.models.embedding_provider import _copy_contract_steward
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home


class MemoryAwareAgentRunCommandTests(unittest.TestCase):
    def test_profile_memory_authority_denial_precedes_home_and_runtime_inspection(
        self,
    ) -> None:
        with (
            patch.object(
                memory_aware_authority_commands,
                "_prepare_agent_run_memory_aware_profile",
                side_effect=AssertionError("profile preparation must remain unreachable"),
            ) as prepare,
            self.assertRaises(MemoryOperationAuthorityCommandError),
        ):
            grant_memory_aware_agent_run_recall_authority(
                home=Path("/unreachable"),
                profile_plan=MemoryAwareAgentRunProfilePlan(),
                memory_provider_id="memory.provider.recall",
                agent_provider_id="agent.provider",
                model_provider_id="model.provider",
                model_id="model-id",
                mounted_runtime=object(),  # type: ignore[arg-type]
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                plugin_source_roots=(),
            )

        prepare.assert_not_called()

    def test_profile_plan_rejects_role_confusion_and_duplicate_provider(self) -> None:
        recall = AgentRunMemoryRecallSelection(
            provider_id="memory.provider.one",
            memory_scope_id="memory.scope.main",
        )
        observe = AgentRunMemoryObserveSelection(
            provider_id="memory.provider.one",
            memory_scope_id="memory.scope.main",
        )

        with self.assertRaises(MemoryAwareAgentRunProfileValidationError):
            MemoryAwareAgentRunProfilePlan(recall=(observe,))  # type: ignore[arg-type]
        with self.assertRaises(MemoryAwareAgentRunProfileValidationError):
            MemoryAwareAgentRunProfilePlan(observe=(recall,))  # type: ignore[arg-type]
        with self.assertRaises(MemoryAwareAgentRunProfileValidationError):
            MemoryAwareAgentRunProfilePlan(recall=(recall, recall))

        mutated = AgentRunMemoryRecallSelection(
            provider_id="memory.provider.two",
            memory_scope_id="memory.scope.main",
        )
        object.__setattr__(mutated, "required", 1)
        with self.assertRaises(MemoryAwareAgentRunProfileValidationError):
            MemoryAwareAgentRunProfilePlan(recall=(mutated,))

        unhashable = AgentRunMemoryRecallSelection(
            provider_id="memory.provider.three",
            memory_scope_id="memory.scope.main",
        )
        plan = MemoryAwareAgentRunProfilePlan(recall=(unhashable,))
        object.__setattr__(unhashable, "provider_id", [])
        with self.assertRaises(MemoryAwareAgentRunProfileValidationError):
            plan.__post_init__()

    def test_invalid_source_root_type_is_a_closed_payload_failure(self) -> None:
        result = invoke_memory_aware_agent_run_from_local_operator(
            home=Path("/unreachable"),
            request_payload=_request().payload,
            profile_plan=MemoryAwareAgentRunProfilePlan(),
            agent_provider_id="agent.provider",
            model_provider_id="model.provider",
            model_id="model-id",
            mounted_runtime=object(),  # type: ignore[arg-type]
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(None,),  # type: ignore[arg-type]
        )

        self.assertEqual(result.invocation_state, "payload_invalid")
        self.assertIsNone(result.app_home)

    def test_planning_cancellation_revokes_each_owner_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "model-calls.log",
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    raise RuntimeError("must not be invoked")"""
                ),
            )
            try:
                outer = _CancellationOwner()
                recall_claim = _RevocableOwner()
                with (
                    patch.object(
                        memory_aware_profile_preparation,
                        "_prepare_agent_run_memory_aware_outer_prebinding",
                        return_value=outer,
                    ),
                    patch.object(
                        memory_aware_profile_preparation,
                        "_begin_memory_recall_profile_caller_construction",
                        return_value=recall_claim,
                    ),
                    patch.object(
                        memory_aware_profile_preparation,
                        "_begin_memory_observe_profile_caller_construction",
                        side_effect=KeyboardInterrupt,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    _invoke_zero_memory(joined)

                self.assertTrue(recall_claim.revoked)
                self.assertTrue(outer.revoked)

                outer = _CancellationOwner()
                recall_claim = _RevocableOwner()
                observe_claim = _RevocableOwner()
                recall_admitted = _RevocableOwner()
                with (
                    patch.object(
                        memory_aware_profile_preparation,
                        "_prepare_agent_run_memory_aware_outer_prebinding",
                        return_value=outer,
                    ),
                    patch.object(
                        memory_aware_profile_preparation,
                        "_begin_memory_recall_profile_caller_construction",
                        return_value=recall_claim,
                    ),
                    patch.object(
                        memory_aware_profile_preparation,
                        "_begin_memory_observe_profile_caller_construction",
                        return_value=observe_claim,
                    ),
                    patch.object(
                        memory_aware_profile_preparation,
                        "_admit_memory_recall_profile_plan",
                        return_value=recall_admitted,
                    ),
                    patch.object(
                        memory_aware_profile_preparation,
                        "_admit_memory_observe_profile_plan",
                        side_effect=KeyboardInterrupt,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    _invoke_zero_memory(joined)
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

            self.assertTrue(recall_admitted.revoked)
            self.assertTrue(observe_claim.revoked)
            self.assertTrue(recall_claim.revoked)
            self.assertTrue(outer.revoked)

    def test_retention_dependency_comes_from_exact_memory_settings_without_model_call(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _retention_fixture(Path(tmpdir))

            dependency = retention_dependencies._resolve_memory_retention_dependency_from_settings(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                memory_observe_provider_id=_provider_id(1, "observe"),
            )

            self.assertIsNotNone(dependency)
            assert dependency is not None
            self.assertEqual(dependency.provider.provider_id, MODEL_INFER_PROVIDER_ID)
            self.assertEqual(
                dependency.authority_scope.payload["model"]["model_id"],
                RETENTION_MODEL_ID,
            )
            self.assertFalse(model_call_log.exists())

    def test_retention_dependency_selects_v1_when_provider_has_contextual_sidecar(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _retention_fixture(Path(tmpdir))
            baseline = next(
                sidecar
                for sidecar in fixture.runtime.provider_contract_sidecars
                if sidecar.provider_id == MODEL_INFER_PROVIDER_ID
            )
            contextual = ProviderContractSidecarResult(
                provider_id=baseline.provider_id,
                provider_plugin_id=baseline.provider_plugin_id,
                capability_name=baseline.capability_name,
                activated_manifest_digest=baseline.activated_manifest_digest,
                runtime_artifact_revision=baseline.runtime_artifact_revision,
                steward_plugin_id=baseline.steward_plugin_id,
                contract_id=MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
                contract_digest=MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
            )
            runtime = replace(
                fixture.runtime,
                provider_contract_sidecars=(
                    *fixture.runtime.provider_contract_sidecars,
                    contextual,
                ),
            )

            dependency = retention_dependencies._resolve_memory_retention_dependency_from_settings(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=runtime,
                memory_observe_provider_id=_provider_id(1, "observe"),
            )

            self.assertIsNotNone(dependency)
            assert dependency is not None
            self.assertEqual(dependency.provider_contract, baseline)
            self.assertFalse(model_call_log.exists())

    def test_trusted_retention_option_rejection_fails_before_model_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, model_call_log = _retention_fixture(Path(tmpdir))

            with (
                patch.object(
                    retention_dependencies,
                    "inspect_model_provider_option",
                    return_value=ModelProviderOptionInspection(
                        state=MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
                        option=None,
                    ),
                ),
                self.assertRaisesRegex(
                    RuntimeError,
                    "^Memory retention dependency unavailable\\.$",
                ),
            ):
                retention_dependencies._resolve_memory_retention_dependency_from_settings(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    memory_observe_provider_id=_provider_id(1, "observe"),
                )

            self.assertFalse(model_call_log.exists())

    def test_known_authority_denial_is_distinct_from_unavailable_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "model-calls.log",
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    raise RuntimeError("must not be invoked")"""
                ),
            )
            try:
                with patch.object(
                    memory_aware_commands,
                    "_prepare_agent_run_memory_aware_execution",
                    side_effect=_AgentRunMemoryAwareExecutionAuthorityDenied(
                        "Memory-aware agent execution unavailable."
                    ),
                ):
                    denied = _invoke_zero_memory(joined)
                with patch.object(
                    memory_aware_commands,
                    "_prepare_agent_run_memory_aware_execution",
                    side_effect=_AgentRunMemoryAwareExecutionUnavailable(
                        "Memory-aware agent execution unavailable."
                    ),
                ):
                    unavailable = _invoke_zero_memory(joined)
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

            self.assertEqual(denied.invocation_state, "admission_denied")
            self.assertEqual(unavailable.invocation_state, "not_routed")

    def test_zero_memory_lane_local_operator_run_uses_public_composer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "model-calls.log",
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    base = context.seal_base_blocks(tuple(request.payload["goal"]))
    context.recall_bound_memory()
    delegated = context.invoke_bound_model_inference(layout=base, generation={})
    if delegated.invocation_state != "succeeded":
        raise RuntimeError("bound model unavailable")
    return {
        "schema_version": 1,
        "output": delegated.response_envelope.data["output"],
    }"""
                ),
            )
            _grant_final_model_authority(joined)
            try:
                result = invoke_memory_aware_agent_run_from_local_operator(
                    home=joined.fixture.memory.app_home,
                    request_payload=_request().payload,
                    profile_plan=MemoryAwareAgentRunProfilePlan(),
                    agent_provider_id=(joined.binding.payload["agent_provider"]["provider_id"]),
                    model_provider_id=(joined.binding.payload["model_provider"]["provider_id"]),
                    model_id=joined.binding.payload["selected_model_id"],
                    mounted_runtime=joined.fixture.mounted_runtime,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(joined.fixture.memory.source_root,),
                )
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertIs(type(result), MemoryAwareAgentRunInvocationResult)
            self.assertEqual(result.response_envelope.text_outputs, (_MODEL_OUTPUT_SENTINEL,))
            self.assertEqual(result.execution_profile, "agent.run.single_move.memory_aware.v1")
            self.assertEqual(result.memory_recall_lanes, ())
            self.assertEqual(result.memory_observe_lanes, ())
            self.assertIsNotNone(result.job_id)
            self.assertIsNotNone(result.trace_event_id)

    def test_result_metadata_is_fully_validated_before_durable_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_calls = root / "model-calls.log"
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=model_calls,
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    raise RuntimeError("must not be invoked")"""
                ),
            )
            _grant_final_model_authority(joined)
            try:
                with (
                    patch.object(
                        memory_aware_commands,
                        "_memory_lane_results",
                        side_effect=ValueError,
                    ),
                    patch.object(
                        memory_aware_commands,
                        "_coordinate_agent_run_memory_aware_execution",
                    ) as coordinate,
                ):
                    result = _invoke_zero_memory(joined)
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

            self.assertEqual(result.invocation_state, "not_routed")
            coordinate.assert_not_called()
            self.assertFalse(model_calls.exists())
            self.assertEqual(read_jobs(database_path(joined.fixture.memory.app_home), limit=20), ())

    def test_late_pre_lifecycle_revocation_remains_admission_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_calls = root / "model-calls.log"
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=model_calls,
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    raise RuntimeError("must not be invoked")"""
                ),
            )
            _grant_final_model_authority(joined)
            try:
                with patch(
                    "branespace.app.services.agents.runs.memory_aware.execution."
                    "_inspect_agent_run_memory_aware_outer_authority",
                    side_effect=(
                        _AgentRunMemoryAwareAuthorityState.READY,
                        _AgentRunMemoryAwareAuthorityState.READY,
                        _AgentRunMemoryAwareAuthorityState.DENIED,
                    ),
                ) as inspect_authority:
                    result = _invoke_zero_memory(joined)
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

            self.assertEqual(
                result.invocation_state,
                "admission_denied",
                f"authority inspections: {inspect_authority.call_count}",
            )
            self.assertIsNone(result.job_id)
            self.assertFalse(model_calls.exists())
            self.assertEqual(read_jobs(database_path(joined.fixture.memory.app_home), limit=20), ())

    def test_one_recall_and_observe_lane_use_profile_derived_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "model-calls.log",
                recall_count=1,
                observe_count=1,
                agent_runtime_source=_agent_runtime_source(
                    """    base = context.seal_base_blocks(tuple(request.payload["goal"]))
    recalled = context.recall_bound_memory()
    delegated = context.invoke_bound_model_inference(
        layout=tuple(item.handle for item in recalled.items) + base,
        generation={},
    )
    if delegated.invocation_state != "succeeded":
        raise RuntimeError("bound model unavailable")
    return {
        "schema_version": 1,
        "output": delegated.response_envelope.data["output"],
    }"""
                ),
            )
            profile_plan = _profile_plan(joined)
            common = _profile_authority_arguments(joined, profile_plan)
            try:
                with (
                    patch.object(
                        memory_aware_profile_preparation._AdmittedMemoryRecallProfilePlan,
                        "_revalidate_for_profile_authority",
                        side_effect=RuntimeError,
                    ),
                    patch.object(
                        memory_aware_authority_commands,
                        "_grant_prepared_memory_operation_authority",
                    ) as stale_writer,
                    self.assertRaises(MemoryOperationAuthorityCommandError),
                ):
                    grant_memory_aware_agent_run_recall_authority(
                        **common,
                        memory_provider_id=profile_plan.recall[0].provider_id,
                    )
                stale_writer.assert_not_called()
                recall_grant = grant_memory_aware_agent_run_recall_authority(
                    **common,
                    memory_provider_id=profile_plan.recall[0].provider_id,
                )
                duplicate_recall_grant = grant_memory_aware_agent_run_recall_authority(
                    **common,
                    memory_provider_id=profile_plan.recall[0].provider_id,
                )
                recall_revoke = revoke_memory_aware_agent_run_recall_authority(
                    **common,
                    memory_provider_id=profile_plan.recall[0].provider_id,
                )
                reactivated_recall_grant = grant_memory_aware_agent_run_recall_authority(
                    **common,
                    memory_provider_id=profile_plan.recall[0].provider_id,
                )
                observe_grant = grant_memory_aware_agent_run_observe_authority(
                    **common,
                    memory_provider_id=profile_plan.observe[0].provider_id,
                )
                self.assertEqual(
                    sum(
                        len(path.read_text(encoding="utf-8").splitlines())
                        for path in joined.fixture.memory.call_logs
                        if path.exists()
                    ),
                    0,
                )
                _grant_final_model_authority(joined)
                result = invoke_memory_aware_agent_run_from_local_operator(
                    home=joined.fixture.memory.app_home,
                    request_payload=_request().payload,
                    profile_plan=profile_plan,
                    agent_provider_id=(joined.binding.payload["agent_provider"]["provider_id"]),
                    model_provider_id=(joined.binding.payload["model_provider"]["provider_id"]),
                    model_id=joined.binding.payload["selected_model_id"],
                    mounted_runtime=joined.fixture.mounted_runtime,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(joined.fixture.memory.source_root,),
                )
            finally:
                asyncio.run(joined.fixture.mounted_runtime.stop())

            self.assertEqual(recall_grant.capability_name, "memory.recall")
            self.assertEqual(observe_grant.capability_name, "memory.observe")
            self.assertTrue(duplicate_recall_grant.already_granted)
            self.assertEqual(recall_revoke.status, "revoked")
            self.assertTrue(reactivated_recall_grant.reactivated)
            self.assertEqual(
                {
                    recall_grant.binding_digest,
                    duplicate_recall_grant.binding_digest,
                    recall_revoke.binding_digest,
                    reactivated_recall_grant.binding_digest,
                },
                {recall_grant.binding_digest},
            )
            self.assertEqual(
                recall_grant.caller_plugin_id, joined.fixture.agent_activation.plugin_id
            )
            self.assertEqual(
                observe_grant.caller_plugin_id,
                joined.fixture.agent_activation.plugin_id,
            )
            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertIs(type(result), MemoryAwareAgentRunInvocationResult)
            self.assertEqual(result.response_envelope.text_outputs, (_MODEL_OUTPUT_SENTINEL,))
            self.assertEqual(
                tuple(lane.provider_id for lane in result.memory_recall_lanes),
                (profile_plan.recall[0].provider_id,),
            )
            self.assertEqual(
                tuple(lane.provider_id for lane in result.memory_observe_lanes),
                (profile_plan.observe[0].provider_id,),
            )
            self.assertEqual(
                sum(
                    len(path.read_text(encoding="utf-8").splitlines())
                    for path in joined.fixture.memory.call_logs
                    if path.exists()
                ),
                2,
            )


class _CancellationOwner:
    def __init__(self) -> None:
        self.revoked = False

    def _caller_activation_for_exact_mounted_runtime(self, **_: object) -> object:
        return SimpleNamespace(plugin_id=CALLER_PLUGIN_ID)

    def _revoke(self) -> None:
        self.revoked = True


class _RevocableOwner:
    def __init__(self) -> None:
        self.revoked = False

    def _begin_plan_admission(self, **_: object) -> object:
        return object()

    def _revoke(self) -> None:
        self.revoked = True


def _invoke_zero_memory(joined: object) -> object:
    fixture = joined.fixture.memory  # type: ignore[attr-defined]
    binding = joined.binding  # type: ignore[attr-defined]
    return invoke_memory_aware_agent_run_from_local_operator(
        home=fixture.app_home,
        request_payload=_request().payload,
        profile_plan=MemoryAwareAgentRunProfilePlan(),
        agent_provider_id=binding.payload["agent_provider"]["provider_id"],
        model_provider_id=binding.payload["model_provider"]["provider_id"],
        model_id=binding.payload["selected_model_id"],
        mounted_runtime=joined.fixture.mounted_runtime,  # type: ignore[attr-defined]
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _profile_plan(joined: object) -> MemoryAwareAgentRunProfilePlan:
    return MemoryAwareAgentRunProfilePlan(
        recall=tuple(
            AgentRunMemoryRecallSelection(
                provider_id=participant.selection.provider_id,
                memory_scope_id=participant.selection.memory_scope.memory_scope_id,
                required=participant.selection.participant_required,
            )
            for participant in joined.recall_admitted.plan.participants  # type: ignore[attr-defined]
        ),
        observe=tuple(
            AgentRunMemoryObserveSelection(
                provider_id=participant.selection.provider_id,
                memory_scope_id=participant.selection.memory_scope.memory_scope_id,
                required=participant.selection.participant_required,
            )
            for participant in joined.observe_admitted.plan.participants  # type: ignore[attr-defined]
        ),
    )


def _profile_authority_arguments(
    joined: object,
    profile_plan: MemoryAwareAgentRunProfilePlan,
) -> dict[str, object]:
    return {
        "home": joined.fixture.memory.app_home,  # type: ignore[attr-defined]
        "profile_plan": profile_plan,
        "agent_provider_id": joined.binding.payload["agent_provider"][  # type: ignore[attr-defined]
            "provider_id"
        ],
        "model_provider_id": joined.binding.payload["model_provider"][  # type: ignore[attr-defined]
            "provider_id"
        ],
        "model_id": joined.binding.payload["selected_model_id"],  # type: ignore[attr-defined]
        "mounted_runtime": joined.fixture.mounted_runtime,  # type: ignore[attr-defined]
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (joined.fixture.memory.source_root,),  # type: ignore[attr-defined]
    }


def _retention_fixture(root: Path):
    app_home = initialized_home(root)
    source_root = root / "plugins"
    steward_dir = source_root / "core.memory"
    steward_dir.mkdir(parents=True)
    shutil.copy2(CORE_MEMORY_MANIFEST, steward_dir / "plugin.json")
    _copy_contract_steward(source_root)
    _write_caller(source_root)
    logs = (
        _write_provider(source_root, provider_number=1),
        _write_provider(source_root, provider_number=2),
    )
    manifest_path = source_root / "memory_plan_provider_1" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["capabilities"]["requires"] = ["model.infer"]
    manifest["capabilities"]["contract_requirements"] = [
        {
            "name": "model.infer",
            "accepts": [_model_infer_contract_reference()],
        }
    ]
    manifest["settings_schema"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "retention_target": model_selector_schema("model.infer"),
        },
        "required": ["retention_target"],
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    model_call_log = root / "retention-model-calls.log"
    _write_model_provider(source_root, model_call_log=model_call_log)
    for plugin_id in (
        "ai.branespace.core.models",
        MODEL_PROVIDER_PLUGIN_ID,
        PROVIDER_ONE_PLUGIN_ID,
        PROVIDER_TWO_PLUGIN_ID,
        CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(
            app_home,
            plugin_id,
            source_root,
        )
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    replace_plugin_settings(
        home=app_home,
        plugin_source_roots=(source_root,),
        plugin_id=PROVIDER_ONE_PLUGIN_ID,
        settings={
            "retention_target": {
                "provider_id": MODEL_INFER_PROVIDER_ID,
                "model_id": RETENTION_MODEL_ID,
            }
        },
        expected_revision=None,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        runtime_snapshot=runtime,
    )
    return _Fixture(app_home, source_root, runtime, logs), model_call_log


if __name__ == "__main__":
    unittest.main()
