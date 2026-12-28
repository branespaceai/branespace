from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.runs.memory_aware.authority_commands as memory_aware_authority_commands
import branespace.app.services.agents.runs.memory_aware.commands as memory_aware_commands
import branespace.app.services.agents.runs.memory_aware.profile_preparation as memory_aware_profile_preparation
from branespace.app.runtime.storage.selection import select_core_storage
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
from branespace.app.services.memory.operation_authority.authority_commands import (
    MemoryOperationAuthorityCommandError,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.extensions.runtime.store import read_jobs
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.substrate.events.token_usage import token_usage_summary
from tests.support.agents.memory_aware.coordination import (
    _MODEL_OUTPUT_SENTINEL,
    _build_profile_fixture_with_model,
)
from tests.support.agents.memory_aware.execution import (
    _agent_runtime_source,
    _grant_final_model_authority,
    _request,
)
from tests.support.memory.profiles.profile_coordination import _JoinFixture


class MemoryAwareAgentRunCommandTests(unittest.TestCase):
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

    def test_known_authority_denial_is_distinct_from_unavailable_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            with _uninvoked_profile(root) as joined:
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

            self.assertEqual(denied.invocation_state, "admission_denied")
            self.assertEqual(unavailable.invocation_state, "not_routed")

    def test_zero_memory_lane_local_operator_run_uses_public_composer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            with (
                self._reporting_fixture(root) as joined,
                select_core_storage(joined.fixture.memory.app_home) as selected,
            ):
                repository = selected.native_statistics_repository()
                result = _invoke_zero_memory(joined, native_stats_repository=repository)

                self.assertEqual(result.invocation_state, "succeeded", result)
                self.assertIs(type(result), MemoryAwareAgentRunInvocationResult)
                self.assertEqual(result.response_envelope.text_outputs, (_MODEL_OUTPUT_SENTINEL,))
                self.assertEqual(result.execution_profile, "agent.run.single_move.memory_aware.v1")
                self.assertEqual(result.memory_recall_lanes, ())
                self.assertEqual(result.memory_observe_lanes, ())
                self.assertIsNotNone(result.job_id)
                self.assertIsNotNone(result.trace_event_id)
                summary = token_usage_summary(repository, days=30, today=datetime.now(UTC).date())
                self.assertEqual(summary.total_tokens, 5)
                self.assertEqual(summary.reported_calls, 1)
                self.assertEqual(len((root / "model-calls.log").read_text().splitlines()), 1)

    def test_result_metadata_is_fully_validated_before_durable_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_calls = root / "model-calls.log"
            with _uninvoked_profile(root) as joined:
                _grant_final_model_authority(joined)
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

            self.assertEqual(result.invocation_state, "not_routed")
            coordinate.assert_not_called()
            self.assertFalse(model_calls.exists())
            self.assertEqual(read_jobs(database_path(joined.fixture.memory.app_home), limit=20), ())

    def test_late_pre_lifecycle_revocation_remains_admission_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_calls = root / "model-calls.log"
            with _uninvoked_profile(root) as joined:
                _grant_final_model_authority(joined)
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
            try:
                profile_plan = _profile_plan(joined)
                common = _profile_authority_arguments(joined, profile_plan)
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

    def test_cli_memory_child_statistics_use_startup_composition(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from branespace.app.cli.main import main

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self._reporting_fixture(root) as joined:
                home = joined.fixture.memory.app_home
                binding = joined.binding.payload
                output, error = io.StringIO(), io.StringIO()
                with (
                    redirect_stdout(output),
                    redirect_stderr(error),
                    patch("sys.stdin", io.StringIO("fixture input")),
                ):
                    code = main(
                        [
                            "agent-runs",
                            "memory-aware-invoke",
                            "--home",
                            str(home),
                            "--plugin-source-root",
                            str(joined.fixture.memory.source_root),
                            "--agent-provider-id",
                            binding["agent_provider"]["provider_id"],
                            "--model-provider-id",
                            binding["model_provider"]["provider_id"],
                            "--model-id",
                            binding["selected_model_id"],
                        ]
                    )
                self.assertEqual(code, 0, output.getvalue() + error.getvalue())
                self.assertEqual(error.getvalue(), "")
                with select_core_storage(home) as selected:
                    repository = selected.native_statistics_repository()
                    summary = token_usage_summary(
                        repository, days=30, today=datetime.now(UTC).date()
                    )
                self.assertEqual((summary.total_tokens, summary.reported_calls), (5, 1))
                self.assertEqual(len((root / "model-calls.log").read_text().splitlines()), 1)

    def test_http_memory_child_statistics_preserve_success_when_reporting_fails(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.agents.agent_runs.composition import (
            AppMemoryAwareAgentRunCommand,
        )
        from branespace.kernel.domain.substrate.json_values import to_json_compatible
        from branespace.kernel.domain.substrate.status import KernelStatus
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices
        from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

        class FailedStatistics:
            calls = 0

            def __bool__(self):
                return False

            def record(self, observation):
                self.calls += 1
                raise RuntimeError("private reporting failure")

        for report_fails in (False, True):
            with (
                self.subTest(report_fails=report_fails),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                with (
                    self._reporting_fixture(root) as joined,
                    select_core_storage(joined.fixture.memory.app_home) as selected,
                ):
                    home = joined.fixture.memory.app_home
                    repository = selected.native_statistics_repository()
                    failed = FailedStatistics()
                    binding = joined.binding.payload
                    services = HttpServices(
                        status_service=StaticStatusService(KernelStatus(checks=())),
                        local_http_command_authority_verifier=FakeAuthorityVerifier(),
                        memory_aware_agent_run_command=AppMemoryAwareAgentRunCommand(
                            app_home=home,
                            storage_provider=selected.conversation_storage(),
                            native_stats_repository=failed if report_fails else repository,
                            plugin_source_roots=(joined.fixture.memory.source_root,),
                            mounted_runtime=joined.fixture.mounted_runtime,
                        ),
                    )
                    with closing(TestClient(create_asgi_app(services=services))) as client, client:
                        response = client.post(
                            "/api/v1/agent-runs/memory-aware",
                            headers={
                                "Authorization": "Bearer fixture",
                                "Idempotency-Key": "memory-reporting",
                            },
                            json={
                                "agent_provider_id": binding["agent_provider"]["provider_id"],
                                "model_provider_id": binding["model_provider"]["provider_id"],
                                "model_id": binding["selected_model_id"],
                                "memory_recall": [],
                                "memory_observe": [],
                                "request": to_json_compatible(_request().payload),
                            },
                        )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertNotIn("private reporting failure", response.text)
                    self.assertEqual(response.json()["invocation_state"], "succeeded")
                    summary = token_usage_summary(
                        repository, days=30, today=datetime.now(UTC).date()
                    )
                    self.assertEqual(
                        (summary.total_tokens, summary.reported_calls),
                        (0, 0) if report_fails else (5, 1),
                    )
                    self.assertEqual(summary.unreported_calls, 1 if report_fails else 0)
                    self.assertEqual(failed.calls, 1 if report_fails else 0)
                    self.assertEqual(len((root / "model-calls.log").read_text().splitlines()), 1)

    @contextmanager
    def _reporting_fixture(self, root):
        joined = _build_profile_fixture_with_model(
            root,
            model_calls=root / "model-calls.log",
            report_native_statistics=True,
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
        try:
            _grant_final_model_authority(joined)
            yield joined
        finally:
            asyncio.run(joined.fixture.mounted_runtime.stop())


@contextmanager
def _uninvoked_profile(root: Path):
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
        yield joined
    finally:
        asyncio.run(joined.fixture.mounted_runtime.stop())


def _invoke_zero_memory(
    joined: _JoinFixture, *, native_stats_repository: NativeStatsRepository | None = None
) -> object:
    fixture = joined.fixture.memory
    binding = joined.binding
    return invoke_memory_aware_agent_run_from_local_operator(
        native_stats_repository=native_stats_repository,
        home=fixture.app_home,
        request_payload=_request().payload,
        profile_plan=MemoryAwareAgentRunProfilePlan(),
        agent_provider_id=binding.payload["agent_provider"]["provider_id"],
        model_provider_id=binding.payload["model_provider"]["provider_id"],
        model_id=binding.payload["selected_model_id"],
        mounted_runtime=joined.fixture.mounted_runtime,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _profile_plan(joined: _JoinFixture) -> MemoryAwareAgentRunProfilePlan:
    return MemoryAwareAgentRunProfilePlan(
        recall=tuple(
            AgentRunMemoryRecallSelection(
                provider_id=participant.selection.provider_id,
                memory_scope_id=participant.selection.memory_scope.memory_scope_id,
                required=participant.selection.participant_required,
            )
            for participant in joined.recall_admitted.plan.participants
        ),
        observe=tuple(
            AgentRunMemoryObserveSelection(
                provider_id=participant.selection.provider_id,
                memory_scope_id=participant.selection.memory_scope.memory_scope_id,
                required=participant.selection.participant_required,
            )
            for participant in joined.observe_admitted.plan.participants
        ),
    )


def _profile_authority_arguments(
    joined: _JoinFixture,
    profile_plan: MemoryAwareAgentRunProfilePlan,
) -> dict[str, object]:
    return {
        "home": joined.fixture.memory.app_home,
        "storage_provider": joined.fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
        "profile_plan": profile_plan,
        "agent_provider_id": joined.binding.payload["agent_provider"]["provider_id"],
        "model_provider_id": joined.binding.payload["model_provider"]["provider_id"],
        "model_id": joined.binding.payload["selected_model_id"],
        "mounted_runtime": joined.fixture.mounted_runtime,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (joined.fixture.memory.source_root,),
    }


if __name__ == "__main__":
    unittest.main()
