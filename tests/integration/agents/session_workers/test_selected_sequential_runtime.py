"""Standard conversation runner with native selected persistence.

HTTP acceptance and runner preparation are real. External execution owners are
controlled fixtures; these checks do not qualify a complete Agent deployment.
"""

import os
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import persistence
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunDisplayedPlan,
    build_sequential_run_prepare_result,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.session_workers.test_selected_sequential_intake import (
    SelectedSequentialIntakeContract,
)
from tests.integration.agents.sessions.test_captured_run_limits import DEFAULTS
from tests.integration.agents.sessions.test_http_sequential_presenter_preflight import SHELL_ORIGIN
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.runs.session_service import CORE_PLUGIN_SOURCE_ROOT
from tests.support.computer.resources.bindings import observed_posix_resource
from tests.unit.agents.run_contracts import test_sequential_run_challenges as consent_values


class SelectedSequentialRunnerContract:
    arrange = SelectedSequentialIntakeContract.arrange
    bind = SelectedSequentialIntakeContract.bind
    submit = SelectedSequentialIntakeContract.submit
    set_policy = SelectedSequentialIntakeContract.set_policy

    def prepare_runner(self, *, lower_policy=True, response_operators=None):
        self.arrange()
        self.set_policy(4, 900)
        accepted = self.submit(run_defaults={**DEFAULTS, "response_operators": response_operators})
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.claimed = self.service.claim_next_turn(generation_id=str(uuid4()))
        self.assertIsNotNone(self.claimed)
        if lower_policy:
            self.set_policy(1, 60)
        self.history = AgentRunConversationHistorySource(messages=(), truncated=False)
        self.workspace = AgentSessionOperationWorkspace.prepare(
            home=self.home, turn_id=self.claimed.turn_id, attachments=()
        )
        self.preparation = Mock(
            return_value=SimpleNamespace(
                state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
                reason=None,
                prepare_result=None,
            )
        )
        self.presenter = Mock(return_value=SimpleNamespace())
        runtime = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            storage_provider=self.reopen(),
            expected_history=self.provider.expected_history,
        )
        self.addCleanup(runtime.close)
        self.runner = ProductionAgentSessionSequentialRunner(
            app_home=self.home,
            authority_scope=f"app_home:{self.home}",
            host_generation_id=self.claimed.claimed_generation_id,
            shell_origin=SHELL_ORIGIN,
            presenter_registry=SimpleNamespace(resolve_active_successor=self.presenter),
            runtime_snapshot=runtime,
            computer_resources=SimpleNamespace(
                inspect_ready_selection=observed_posix_resource,
                resolve_current_resource_reference_for_selection=lambda **_: (
                    "40000000-0000-4000-8000-000000000002"
                ),
            ),
            challenge_custody=SimpleNamespace(prepare_conversation=self.preparation),
            command_coordinator=None,
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
        )

    def durable_preparation(self, request, *, artifact_inputs):
        self.assertEqual(artifact_inputs, ())
        descriptor = consent_values._descriptor(
            resource_reference=request.payload["resource_reference"]
        )
        plan = consent_values._plan_payload(descriptor_digest=descriptor.descriptor_digest)
        plan.update(
            {
                key: to_json_compatible(value)
                for key, value in request.payload.items()
                if key in plan and key not in {"schema_id", "schema_version"}
            }
        )
        now = datetime.now(UTC).replace(microsecond=0)
        plan.update(
            execution_profile=self.claimed.execution_profile,
            host_generation_id=self.claimed.claimed_generation_id,
            command_origin="local.http",
            authority_scope=f"app_home:{self.home}",
            presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            agent_provider_plugin_id=self.claimed.selection.agent_provider_plugin_id,
            model_provider_plugin_id=self.claimed.selection.model_provider_plugin_id,
            memory_plugin_id=self.sequential.memory_plugin_id,
            request_schema_id=AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
            issued_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            challenge_expires_at=(now + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        packet = new_sequential_run_challenge_packet(
            challenge_id=plan["challenge_id"],
            safe_computer_resource_descriptor=descriptor,
            prepare_request=request,
        )
        prepared = build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))
        self.challenge = new_prepared_sequential_run_challenge(
            prepared, physical_resource_lock_id=consent_values._DIGEST_2
        )
        persistence.prepare_durable_sequential_run_challenge(
            app_home=self.home,
            storage_provider=self.reopen(),
            expected_history=self.runner._expected_history,
            challenge=self.challenge,
            now=plan["issued_at"],
        )
        return SimpleNamespace(
            state=SequentialRunInitialChallengePreparationState.PREPARED,
            prepare_result=prepared,
        )

    def install_durable_custody(self):
        self.preparation.side_effect = self.durable_preparation
        self.classify = Mock(
            return_value=SimpleNamespace(state=SequentialRunApprovalDecisionResultState.APPROVED)
        )
        self.runner._challenge_custody.classify_initial_approval = self.classify
        self.start = Mock(
            return_value=SimpleNamespace(
                state=AgentRunSequentialCommandResultState.UNAVAILABLE,
                reason_code="fixture_execution_unavailable",
                response=None,
                invocation_id=None,
                job_id=None,
                run_id=None,
            )
        )
        self.runner._command_coordinator = SimpleNamespace(start=self.start)

    def read_challenge(self):
        return persistence.read_durable_sequential_run_challenge(
            app_home=self.home,
            storage_provider=self.reopen(),
            expected_history=self.runner._expected_history,
            challenge_id=self.challenge.challenge_id,
        )

    def invoke(self):
        return self.runner.invoke(
            claimed=self.claimed,
            goal_text_blocks=("Hello.",),
            artifact_blocks=(),
            conversation_history=self.history,
            workspace=self.workspace,
            activity_sink=lambda *_: None,
        )

    def test_preparation_preserves_captured_policy_and_standard_profile(self):
        self.prepare_runner()
        result = self.invoke()
        self.assertEqual(result.state, "unavailable")
        self.preparation.assert_called_once()
        request = self.preparation.call_args.args[0]
        for name in ("computer_allowance", "delegation_lifetime_seconds"):
            self.assertEqual(request.payload[name], DEFAULTS[name])
        self.assertEqual(request.payload["memory_mode"], "bound")
        self.assertEqual(request.payload["agent_provider_id"], self.sequential.agent_provider_id)
        self.assertEqual(
            request.payload["presenter_session_id"], self.claimed.web_presenter_session_id
        )
        self.assertEqual(
            self.presenter.call_args.kwargs["minimum_remaining_seconds"],
            300 + DEFAULTS["delegation_lifetime_seconds"],
        )

    def test_selected_implicit_approval_reaches_coordinator_once(self):
        self.prepare_runner(lower_policy=False)
        self.install_durable_custody()
        result = self.invoke()
        self.assertEqual(result.reason_code, "fixture_execution_unavailable")
        self.assertFalse(result.outcome_unknown)
        self.start.assert_called_once()
        self.assertEqual(self.read_challenge().state.value, "approved")
        self.assertIsNone(self.read_challenge().payload["job_id"])

    def test_cancellation_between_preparation_and_approval_prevents_start(self):
        self.prepare_runner(lower_policy=False)
        self.install_durable_custody()

        def cancelled_preparation(*args, **kwargs):
            prepared = self.durable_preparation(*args, **kwargs)
            self.service.cancel_turn(
                session_id=self.session_id,
                turn_id=self.claimed.turn_id,
                command_origin="local.http",
                authority_scope=f"app_home:{self.home}",
                idempotency_key="cancel-before-approval",
            )
            return prepared

        self.preparation.side_effect = cancelled_preparation
        result = self.invoke()
        self.assertNotEqual(result.reason_code, "fixture_execution_unavailable")
        self.start.assert_not_called()
        self.assertEqual(self.read_challenge().state.value, "prepared")

    def test_rejected_response_review_invalidates_selected_challenge(self):
        self.prepare_runner(lower_policy=False, response_operators=[])
        self.install_durable_custody()
        with patch(
            "branespace.app.services.agents.sessions.runtime.sequential_runtime."
            "prepare_conversation_construction",
            side_effect=RuntimeError("fixture owner unavailable"),
        ):
            result = self.invoke()
        self.assertEqual(result.reason_code, "conversation_response_review_unavailable")
        self.start.assert_not_called()
        self.assertEqual(self.read_challenge().state.value, "invalidated")

    def test_changed_private_claim_is_rejected_before_preparation(self):
        self.prepare_runner()
        self.claimed = replace(self.claimed, claimed_generation_id=str(uuid4()))
        result = self.invoke()
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.preparation.assert_not_called()

    def test_foreign_runtime_history_is_rejected_before_preparation(self):
        self.prepare_runner()
        expected = self.runner._expected_history
        foreign_identity = replace(expected.identity, store_id=str(uuid4()))
        self.runner._expected_history = replace(expected, identity=foreign_identity)
        result = self.invoke()
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.preparation.assert_not_called()

    def test_approval_currentness_requires_the_exact_writer(self):
        self.prepare_runner()
        self.invoke()
        request = self.preparation.call_args.args[0]
        with self.provider.session() as writer, writer.transaction() as scope:
            self.runner._revalidate_turn(
                writer,
                scope=scope,
                claimed=self.claimed,
                prepare_request=request,
                conversation_history=self.history,
                workspace=self.workspace,
            )
            with self.reopen().session() as foreign, self.assertRaises(TransactionScopeError):
                self.runner._revalidate_turn(
                    foreign,
                    scope=scope,
                    claimed=self.claimed,
                    prepare_request=request,
                    conversation_history=self.history,
                    workspace=self.workspace,
                )


class SQLiteSelectedSequentialRunnerTests(SelectedSequentialRunnerContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL not supplied",
)
class PostgreSQLSelectedSequentialRunnerTests(SelectedSequentialRunnerContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen
