from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.agent_runs import (
    AgentRunInvocationResult,
    MemoryAwareAgentRunInvocationResult,
    MemoryAwareAgentRunLaneResult,
)
from branespace.app.services.agent_runs.memory_aware_dtos import (
    AgentRunMemoryObserveSelection,
    AgentRunMemoryRecallSelection,
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.command_idempotency import reserve_command_idempotency
from branespace.app.services.local_http_memory_aware_agent_runs import (
    invoke_memory_aware_agent_run_from_local_http,
)
from branespace.app.services.local_http_memory_aware_agent_runs.commands import (
    idempotency_selector_payload,
)
from branespace.app.services.memory_operations.bindings import _profile_digest
from branespace.app.services.memory_operations.dtos import MEMORY_SCOPE_PROFILE_SCHEMA_ID
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
    AgentRunResponse,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
    MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_RECALL_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.runtime import Job, JobState, Move, MoveState, Run, RunState
from branespace.kernel.services.agent_runs import (
    AGENT_RUN_COMPLETED_REASON,
    AgentRunFactValidationResult,
)

NOW = datetime(2026, 7, 22, 10, 0, 0, tzinfo=UTC)
IDEMPOTENCY_KEY = "memory-aware-agent-request-1"
AGENT_PROVIDER_ID = "agent.provider.primary"
MODEL_PROVIDER_ID = "model.provider.primary"
MODEL_ID = "model.primary"
PRIVATE_PROMPT_A = "PRIVATE_MEMORY_AWARE_PROMPT_A"
PRIVATE_PROMPT_B = "PRIVATE_MEMORY_AWARE_PROMPT_B"
PRIVATE_OUTPUT = "PRIVATE_MEMORY_AWARE_OUTPUT"
PRIVATE_EXCEPTION = "PRIVATE_MEMORY_AWARE_EXCEPTION_DETAIL"
JOB_ID = "123e4567-e89b-42d3-a456-426614174010"
RUN_ID = "123e4567-e89b-42d3-a456-426614174011"
MOVE_ID = "123e4567-e89b-42d3-a456-426614174012"
CHILD_INVOCATION_ID = "123e4567-e89b-42d3-a456-426614174013"
TRACE_EVENT_ID = "123e4567-e89b-42d3-a456-426614174014"
FOREIGN_JOB_ID = "123e4567-e89b-42d3-a456-426614174020"
FOREIGN_TRACE_EVENT_ID = "123e4567-e89b-42d3-a456-426614174024"

COMMANDS_MODULE = "branespace.app.services.local_http_memory_aware_agent_runs.commands"
PRIVATE_INVOKE = f"{COMMANDS_MODULE}._invoke_memory_aware_agent_run_from_local_http_with_id"


def fixed_clock() -> datetime:
    return NOW


class LocalHttpMemoryAwareAgentRunTests(unittest.TestCase):
    def test_changed_prompt_duplicates_without_reinvocation_or_output_replay(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"
            plan = profile_plan()

            def succeed(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                self.assertIs(kwargs["mounted_runtime"], mounted_runtime)
                return invocation_result(
                    app_home=app_home,
                    invocation_id=kwargs["agent_run_invocation_id"],
                    agent_provider_id=kwargs["agent_provider_id"],
                    model_provider_id=kwargs["model_provider_id"],
                    model_id=kwargs["model_id"],
                )

            with patch(PRIVATE_INVOKE, side_effect=succeed) as invoke:
                first = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                    plan=plan,
                )
                duplicate = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_B,
                    plan=plan,
                )

            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(first.result_state, "completed", first)
            self.assertEqual(first.invocation_state, "succeeded")
            self.assertEqual(first.invocation_reason, "agent run completed.")
            self.assertNotEqual(first.invocation_reason, AGENT_RUN_COMPLETED_REASON)
            self.assertEqual(first.idempotency_record_state, "completed")
            self.assertIsNotNone(first.response_payload)
            assert first.response_payload is not None
            self.assertEqual(first.response_payload["output"][0]["text"], PRIVATE_OUTPUT)
            self.assertEqual(duplicate.result_state, "duplicate_completed", duplicate)
            self.assertEqual(duplicate.agent_run_invocation_id, first.agent_run_invocation_id)
            self.assertIsNone(duplicate.invocation_state)
            self.assertIsNone(duplicate.response_payload)

            rows = command_idempotency_rows(app_home)
            self.assertEqual(len(rows), 1)
            scope = CommandIdempotencyScope(
                command_name=AGENT_RUN_INVOKE_COMMAND,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=authority_scope,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                requested_provider_id=None,
                profile_namespace=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            )
            expected_digest = command_idempotency_request_digest(
                scope=scope,
                payload=idempotency_selector_payload(
                    profile_plan=plan,
                    agent_provider_id=AGENT_PROVIDER_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    model_id=MODEL_ID,
                ),
            )
            self.assertEqual(rows[0]["request_digest"], expected_digest)
            self.assertEqual(
                rows[0]["profile_namespace"],
                AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
            )
            assert_no_private_content(self, rows)

    def test_every_selector_change_conflicts_without_reinvocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"
            base_plan = profile_plan()

            def succeed(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return invocation_result(
                    app_home=app_home,
                    invocation_id=kwargs["agent_run_invocation_id"],
                    agent_provider_id=kwargs["agent_provider_id"],
                    model_provider_id=kwargs["model_provider_id"],
                    model_id=kwargs["model_id"],
                )

            recall = base_plan.recall
            observe = base_plan.observe
            selector_variants: tuple[tuple[str, dict[str, Any]], ...] = (
                ("agent provider", {"agent_provider_id": "agent.provider.changed"}),
                ("model provider", {"model_provider_id": "model.provider.changed"}),
                ("model id", {"model_id": "model.changed"}),
                (
                    "recall provider",
                    {
                        "plan": replace(
                            base_plan,
                            recall=(
                                replace(recall[0], provider_id="memory.recall.changed"),
                                recall[1],
                            ),
                        )
                    },
                ),
                (
                    "recall scope",
                    {
                        "plan": replace(
                            base_plan,
                            recall=(
                                replace(recall[0], memory_scope_id="memory.scope.changed"),
                                recall[1],
                            ),
                        )
                    },
                ),
                (
                    "recall required",
                    {
                        "plan": replace(
                            base_plan,
                            recall=(replace(recall[0], required=False), recall[1]),
                        )
                    },
                ),
                ("recall order", {"plan": replace(base_plan, recall=recall[::-1])}),
                (
                    "observe provider",
                    {
                        "plan": replace(
                            base_plan,
                            observe=(
                                replace(observe[0], provider_id="memory.observe.changed"),
                                observe[1],
                            ),
                        )
                    },
                ),
                (
                    "observe scope",
                    {
                        "plan": replace(
                            base_plan,
                            observe=(
                                replace(observe[0], memory_scope_id="memory.scope.changed"),
                                observe[1],
                            ),
                        )
                    },
                ),
                (
                    "observe required",
                    {
                        "plan": replace(
                            base_plan,
                            observe=(replace(observe[0], required=False), observe[1]),
                        )
                    },
                ),
                ("observe order", {"plan": replace(base_plan, observe=observe[::-1])}),
            )

            with patch(PRIVATE_INVOKE, side_effect=succeed) as invoke:
                first = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                    plan=base_plan,
                )
                self.assertEqual(first.result_state, "completed", first)
                for name, overrides in selector_variants:
                    with self.subTest(selector=name):
                        conflict = invoke_fixture(
                            app_home,
                            source_root,
                            mounted_runtime,
                            authority_scope=authority_scope,
                            prompt=PRIVATE_PROMPT_B,
                            plan=overrides.get("plan", base_plan),
                            agent_provider_id=overrides.get("agent_provider_id", AGENT_PROVIDER_ID),
                            model_provider_id=overrides.get("model_provider_id", MODEL_PROVIDER_ID),
                            model_id=overrides.get("model_id", MODEL_ID),
                        )
                        self.assertEqual(
                            conflict.result_state,
                            "idempotency_conflict",
                            conflict,
                        )
                        self.assertEqual(conflict.idempotency_state, "conflict")
                        self.assertIsNone(conflict.response_payload)
                        self.assertIsNone(conflict.agent_run_invocation_id)
                        self.assertIsNone(conflict.trace_event_id)
                        self.assertIsNone(conflict.trace_event_sequence)

            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(len(command_idempotency_rows(app_home)), 1)

    def test_profile_namespace_isolates_memory_aware_key_from_legacy_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"
            legacy_scope = CommandIdempotencyScope(
                command_name=AGENT_RUN_INVOKE_COMMAND,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=authority_scope,
                capability_name=AGENT_RUN_CAPABILITY_NAME,
                requested_provider_id=None,
            )
            legacy_reservation = reserve_command_idempotency(
                home=app_home,
                scope=legacy_scope,
                idempotency_key=IDEMPOTENCY_KEY,
                request_digest=command_idempotency_request_digest(
                    scope=legacy_scope,
                    payload={
                        "agent_provider_id": AGENT_PROVIDER_ID,
                        "model_provider_id": MODEL_PROVIDER_ID,
                        "model_id": MODEL_ID,
                        "request": request_payload(PRIVATE_PROMPT_A),
                    },
                ),
                selected_provider_id=None,
                invocation_id="legacy-model-only-invocation",
                now="2026-07-22T10:00:00Z",
                expires_at="2026-07-23T10:00:00Z",
            )
            self.assertEqual(legacy_reservation.state.value, "reserved")

            def succeed(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return invocation_result(
                    app_home=app_home,
                    invocation_id=kwargs["agent_run_invocation_id"],
                    agent_provider_id=kwargs["agent_provider_id"],
                    model_provider_id=kwargs["model_provider_id"],
                    model_id=kwargs["model_id"],
                )

            with patch(PRIVATE_INVOKE, side_effect=succeed) as invoke:
                result = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                )

            self.assertEqual(result.result_state, "completed", result)
            invoke.assert_called_once()
            rows = command_idempotency_rows(app_home)
            self.assertEqual(len(rows), 2)
            self.assertEqual(
                {(row["profile_namespace"], row["state"]) for row in rows},
                {
                    ("", "in_progress"),
                    (AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE, "completed"),
                },
            )

    def test_returned_outcome_unknown_stays_in_progress_and_suppresses_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def unknown(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return invocation_result(
                    app_home=app_home,
                    invocation_id=kwargs["agent_run_invocation_id"],
                    agent_provider_id=kwargs["agent_provider_id"],
                    model_provider_id=kwargs["model_provider_id"],
                    model_id=kwargs["model_id"],
                    invocation_state="outcome_unknown",
                    invocation_reason="agent run durable outcome is unknown.",
                )

            with patch(PRIVATE_INVOKE, side_effect=unknown) as invoke:
                first = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                )
                duplicate = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_B,
                )

            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(first.result_state, "outcome_unknown", first)
            self.assertEqual(first.invocation_state, "outcome_unknown")
            self.assertEqual(first.idempotency_record_state, "in_progress")
            self.assertIsNone(first.response_payload)
            self.assertEqual(duplicate.result_state, "duplicate_in_progress", duplicate)
            self.assertEqual(
                duplicate.agent_run_invocation_id,
                first.agent_run_invocation_id,
            )
            rows = command_idempotency_rows(app_home)
            self.assertEqual(rows[0]["state"], "in_progress")
            assert_no_private_content(self, rows)

    def test_unexpected_invocation_exception_stays_in_progress_and_is_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            with patch(
                PRIVATE_INVOKE,
                side_effect=RuntimeError(PRIVATE_EXCEPTION),
            ) as invoke:
                first = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                )
                duplicate = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_B,
                )

            self.assertEqual(invoke.call_count, 1)
            self.assertEqual(first.result_state, "outcome_unknown", first)
            self.assertEqual(first.invocation_state, "outcome_unknown")
            self.assertEqual(first.idempotency_record_state, "in_progress")
            self.assertIsNotNone(first.agent_run_invocation_id)
            assert first.agent_run_invocation_id is not None
            uuid.UUID(first.agent_run_invocation_id)
            self.assertNotIn(PRIVATE_EXCEPTION, repr(first))
            self.assertEqual(duplicate.result_state, "duplicate_in_progress", duplicate)
            rows = command_idempotency_rows(app_home)
            self.assertEqual(rows[0]["state"], "in_progress")
            self.assertEqual(rows[0]["invocation_id"], first.agent_run_invocation_id)
            assert_no_private_content(self, rows)

    def test_finalization_uncertainty_stays_in_progress_and_suppresses_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def succeed(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return invocation_result(
                    app_home=app_home,
                    invocation_id=kwargs["agent_run_invocation_id"],
                    agent_provider_id=kwargs["agent_provider_id"],
                    model_provider_id=kwargs["model_provider_id"],
                    model_id=kwargs["model_id"],
                )

            with (
                patch(PRIVATE_INVOKE, side_effect=succeed) as invoke,
                patch(
                    f"{COMMANDS_MODULE}.complete_command_idempotency",
                    side_effect=RuntimeError(PRIVATE_EXCEPTION),
                ) as complete,
            ):
                first = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                )
                duplicate = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_B,
                )

            invoke.assert_called_once()
            complete.assert_called_once()
            self.assertEqual(first.result_state, "outcome_unknown", first)
            self.assertEqual(first.invocation_state, "succeeded")
            self.assertEqual(first.idempotency_record_state, "in_progress")
            self.assertIsNone(first.response_payload)
            self.assertNotIn(PRIVATE_EXCEPTION, repr(first))
            self.assertEqual(duplicate.result_state, "duplicate_in_progress", duplicate)
            rows = command_idempotency_rows(app_home)
            self.assertEqual(rows[0]["state"], "in_progress")
            assert_no_private_content(self, rows)

    def test_reserved_uuid_is_retained_when_prebinding_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def deny(**kwargs: Any) -> AgentRunInvocationResult:
                return AgentRunInvocationResult(
                    app_home=app_home,
                    command_name=AGENT_RUN_INVOKE_COMMAND,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    command_allowed=True,
                    command_reason="direct local HTTP command admitted.",
                    initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
                    initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
                    caller_plugin_id=None,
                    requested_agent_provider_id=kwargs["agent_provider_id"],
                    requested_model_provider_id=kwargs["model_provider_id"],
                    selected_model_id=kwargs["model_id"],
                    invocation_state="admission_denied",
                    invocation_reason="exact agent run authority is required.",
                )

            with patch(PRIVATE_INVOKE, side_effect=deny) as invoke:
                first = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                )
                duplicate = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_B,
                )

            invoke.assert_called_once()
            self.assertEqual(first.result_state, "failed", first)
            self.assertEqual(first.invocation_state, "admission_denied")
            self.assertEqual(first.idempotency_record_state, "failed")
            self.assertEqual(first.idempotency_failure_reason, "admission_denied")
            self.assertIsNotNone(first.agent_run_invocation_id)
            assert first.agent_run_invocation_id is not None
            uuid.UUID(first.agent_run_invocation_id)
            self.assertEqual(duplicate.result_state, "duplicate_failed", duplicate)
            self.assertEqual(
                duplicate.agent_run_invocation_id,
                first.agent_run_invocation_id,
            )
            rows = command_idempotency_rows(app_home)
            self.assertEqual(rows[0]["invocation_id"], first.agent_run_invocation_id)
            self.assertEqual(rows[0]["failure_reason"], "admission_denied")
            assert_no_private_content(self, rows)

    def test_transient_failure_child_is_omitted_without_losing_terminal_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def fail(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return replace(
                    invocation_result(
                        app_home=app_home,
                        invocation_id=kwargs["agent_run_invocation_id"],
                        agent_provider_id=kwargs["agent_provider_id"],
                        model_provider_id=kwargs["model_provider_id"],
                        model_id=kwargs["model_id"],
                    ),
                    invocation_state="failed",
                    invocation_reason="agent_provider_failed",
                    response_envelope=None,
                )

            with patch(PRIVATE_INVOKE, side_effect=fail) as invoke:
                result = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                    fact_reader=failed_facts_without_durable_child,
                )
                duplicate = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_B,
                    fact_reader=failed_facts_without_durable_child,
                )

            invoke.assert_called_once()
            self.assertEqual(result.result_state, "failed", result)
            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.idempotency_record_state, "failed")
            self.assertIsNone(result.child_model_invocation_id)
            self.assertEqual(duplicate.result_state, "duplicate_failed")
            self.assertEqual(duplicate.trace_event_id, result.trace_event_id)
            self.assertEqual(duplicate.trace_event_sequence, result.trace_event_sequence)
            self.assertIsNone(duplicate.child_model_invocation_id)
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "failed")

    def test_failure_reason_must_match_durable_terminal_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def fail(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return replace(
                    invocation_result(
                        app_home=app_home,
                        invocation_id=kwargs["agent_run_invocation_id"],
                        agent_provider_id=kwargs["agent_provider_id"],
                        model_provider_id=kwargs["model_provider_id"],
                        model_id=kwargs["model_id"],
                    ),
                    invocation_state="failed",
                    invocation_reason="memory_recall_failed",
                    response_envelope=None,
                )

            with patch(PRIVATE_INVOKE, side_effect=fail) as invoke:
                result = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                    fact_reader=failed_facts_without_durable_child,
                )

            invoke.assert_called_once()
            self.assertEqual(result.result_state, "outcome_unknown", result)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.idempotency_record_state, "in_progress")
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_success_requires_canonical_durable_completion_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def succeed(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return invocation_result(
                    app_home=app_home,
                    invocation_id=kwargs["agent_run_invocation_id"],
                    agent_provider_id=kwargs["agent_provider_id"],
                    model_provider_id=kwargs["model_provider_id"],
                    model_id=kwargs["model_id"],
                )

            def facts_with_public_reason(
                *, app_home: Path, job_id: str
            ) -> AgentRunFactValidationResult:
                return replace(
                    durable_agent_facts(app_home=app_home, job_id=job_id),
                    reason_code="agent run completed.",
                )

            with patch(PRIVATE_INVOKE, side_effect=succeed) as invoke:
                result = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                    fact_reader=facts_with_public_reason,
                )

            invoke.assert_called_once()
            self.assertEqual(result.result_state, "outcome_unknown", result)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.idempotency_record_state, "in_progress")
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_terminal_failure_cannot_omit_a_durable_outer_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            authority_scope = f"app_home:{app_home}"

            def fail(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return replace(
                    invocation_result(
                        app_home=app_home,
                        invocation_id=kwargs["agent_run_invocation_id"],
                        agent_provider_id=kwargs["agent_provider_id"],
                        model_provider_id=kwargs["model_provider_id"],
                        model_id=kwargs["model_id"],
                    ),
                    invocation_state="failed",
                    invocation_reason="agent_provider_failed",
                    response_envelope=None,
                    trace_event_id=None,
                    trace_event_sequence=None,
                )

            with patch(PRIVATE_INVOKE, side_effect=fail) as invoke:
                result = invoke_fixture(
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                    prompt=PRIVATE_PROMPT_A,
                    fact_reader=failed_facts_without_durable_child,
                )

            invoke.assert_called_once()
            self.assertEqual(result.result_state, "outcome_unknown", result)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.idempotency_record_state, "in_progress")

    def test_malformed_success_stays_in_progress_and_suppresses_retry(self) -> None:
        mutations = {
            "wrong model selector": lambda result: replace(
                result,
                requested_model_provider_id="model.provider.substituted",
            ),
            "missing response": lambda result: replace(result, response_envelope=None),
            "wrong admitted lanes": lambda result: replace(result, memory_recall_lanes=()),
            "coherent private lifecycle id": lambda result: replace(
                result,
                job_id="PRIVATE_JOB",
                response_envelope=AgentRunResponse.from_payload(
                    {
                        **result.response_envelope.payload,
                        "job_id": "PRIVATE_JOB",
                    }
                ),
            ),
            "canonical foreign lifecycle id": lambda result: replace(
                result,
                job_id=FOREIGN_JOB_ID,
                response_envelope=AgentRunResponse.from_payload(
                    {
                        **result.response_envelope.payload,
                        "job_id": FOREIGN_JOB_ID,
                    }
                ),
            ),
            "canonical foreign trace id": lambda result: replace(
                result,
                trace_event_id=FOREIGN_TRACE_EVENT_ID,
            ),
            "success with failure reason": lambda result: replace(
                result,
                invocation_reason="memory_recall_failed",
            ),
            "success with durable reason code": lambda result: replace(
                result,
                invocation_reason=AGENT_RUN_COMPLETED_REASON,
            ),
            "foreign durable binding digest": lambda result: replace(
                result,
                binding_digest="sha256:" + "e" * 64,
            ),
            "foreign durable agent plugin": lambda result: replace(
                result,
                agent_provider_plugin_id="plugin.agent.foreign",
            ),
            "foreign durable recall lane plugin": lambda result: replace(
                result,
                memory_recall_lanes=(
                    replace(
                        result.memory_recall_lanes[0],
                        provider_plugin_id="plugin.memory.foreign",
                    ),
                    *result.memory_recall_lanes[1:],
                ),
            ),
            "private failure trace": lambda result: replace(
                result,
                invocation_state="failed",
                invocation_reason="agent run failed.",
                response_envelope=None,
                trace_event_id="PRIVATE_TRACE_CONTENT",
            ),
            "partial failure lifecycle": lambda result: replace(
                result,
                invocation_state="failed",
                invocation_reason="agent run failed.",
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                response_envelope=None,
            ),
            "missing bound invocation id": lambda result: replace(
                result,
                invocation_state="failed",
                invocation_reason="agent run failed.",
                agent_run_invocation_id=None,
                job_id=None,
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                response_envelope=None,
                trace_event_id=None,
                trace_event_sequence=None,
            ),
            "all-none terminal failure": lambda result: replace(
                result,
                invocation_state="failed",
                invocation_reason="agent_provider_failed",
                job_id=None,
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                response_envelope=None,
                trace_event_id=None,
                trace_event_sequence=None,
            ),
            "nonterminal state with lifecycle": lambda result: replace(
                result,
                invocation_state="unavailable",
                invocation_reason="agent run is unavailable.",
                response_envelope=None,
            ),
            "reserved command denial": lambda result: replace(
                result,
                invocation_state="command_denied",
                invocation_reason="agent run command denied.",
                job_id=None,
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                response_envelope=None,
                trace_event_id=None,
                trace_event_sequence=None,
            ),
            "reserved payload invalid": lambda result: replace(
                result,
                invocation_state="payload_invalid",
                invocation_reason="agent run request payload is invalid.",
                job_id=None,
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                response_envelope=None,
                trace_event_id=None,
                trace_event_sequence=None,
            ),
        }
        for name, mutate in mutations.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmpdir:
                app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
                authority_scope = f"app_home:{app_home}"

                def malformed(
                    _app_home: Path = app_home,
                    _mutate=mutate,
                    **kwargs: Any,
                ) -> MemoryAwareAgentRunInvocationResult:
                    valid = invocation_result(
                        app_home=_app_home,
                        invocation_id=kwargs["agent_run_invocation_id"],
                        agent_provider_id=kwargs["agent_provider_id"],
                        model_provider_id=kwargs["model_provider_id"],
                        model_id=kwargs["model_id"],
                    )
                    return _mutate(valid)

                with patch(PRIVATE_INVOKE, side_effect=malformed) as invoke:
                    first = invoke_fixture(
                        app_home,
                        source_root,
                        mounted_runtime,
                        authority_scope=authority_scope,
                        prompt=PRIVATE_PROMPT_A,
                    )
                    duplicate = invoke_fixture(
                        app_home,
                        source_root,
                        mounted_runtime,
                        authority_scope=authority_scope,
                        prompt=PRIVATE_PROMPT_B,
                    )

                invoke.assert_called_once()
                self.assertEqual(first.result_state, "outcome_unknown", first)
                self.assertEqual(first.invocation_state, "outcome_unknown")
                self.assertIsNone(first.response_payload)
                self.assertEqual(duplicate.result_state, "duplicate_in_progress")
                rows = command_idempotency_rows(app_home)
                self.assertEqual(rows[0]["state"], "in_progress")
                assert_no_private_content(self, rows)


def initialized_host(root: Path):
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    source_root = root / "plugins"
    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=PluginRuntimeLoadingResult.empty(),
        source_roots=(source_root,),
    )
    return app_home, source_root, mounted_runtime


def profile_plan() -> MemoryAwareAgentRunProfilePlan:
    return MemoryAwareAgentRunProfilePlan(
        recall=(
            AgentRunMemoryRecallSelection(
                provider_id="memory.recall.primary",
                memory_scope_id="memory.scope.personal",
                required=True,
            ),
            AgentRunMemoryRecallSelection(
                provider_id="memory.recall.secondary",
                memory_scope_id="memory.scope.projects",
                required=False,
            ),
        ),
        observe=(
            AgentRunMemoryObserveSelection(
                provider_id="memory.observe.primary",
                memory_scope_id="memory.scope.personal",
                required=True,
            ),
            AgentRunMemoryObserveSelection(
                provider_id="memory.observe.secondary",
                memory_scope_id="memory.scope.archive",
                required=False,
            ),
        ),
    )


def request_payload(prompt: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": prompt}],
        "metadata": {},
    }


def invoke_fixture(
    app_home: Path,
    source_root: Path,
    mounted_runtime,
    *,
    authority_scope: str,
    prompt: str,
    plan: MemoryAwareAgentRunProfilePlan | None = None,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    model_provider_id: str = MODEL_PROVIDER_ID,
    model_id: str = MODEL_ID,
    fact_reader: Any = None,
):
    with patch(
        f"{COMMANDS_MODULE}.read_agent_run_facts",
        side_effect=durable_agent_facts if fact_reader is None else fact_reader,
    ):
        return invoke_memory_aware_agent_run_from_local_http(
            home=app_home,
            authority_scope=authority_scope,
            idempotency_key=IDEMPOTENCY_KEY,
            request_payload=request_payload(prompt),
            profile_plan=plan or profile_plan(),
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=(source_root,),
            clock=fixed_clock,
        )


def durable_agent_facts(*, app_home: Path, job_id: str) -> AgentRunFactValidationResult:
    rows = tuple(
        row
        for row in command_idempotency_rows(app_home)
        if row["profile_namespace"] == AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE
    )
    if len(rows) != 1:
        raise AssertionError("expected one Memory-aware idempotency reservation")
    timestamp = "2026-07-22T10:00:00Z"
    result = invocation_result(
        app_home=app_home,
        invocation_id=rows[0]["invocation_id"],
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
    )
    return AgentRunFactValidationResult(
        validation_state="completed",
        reason_code=AGENT_RUN_COMPLETED_REASON,
        errors=(),
        job=Job(
            id=JOB_ID,
            job_type="agent.run",
            state=JobState.COMPLETED,
            payload={
                "agent_provider_id": result.requested_agent_provider_id,
                "agent_provider_plugin_id": result.agent_provider_plugin_id,
                "execution_profile": result.execution_profile,
                "binding_digest": result.binding_digest,
                "agent_authority_scope_schema_id": result.authority_scope_schema_id,
                "agent_authority_scope_digest": result.authority_scope_digest,
                "memory_recall_providers": durable_lane_slots(result.memory_recall_lanes),
                "memory_observe_providers": durable_lane_slots(result.memory_observe_lanes),
            },
            created_at=timestamp,
            updated_at=timestamp,
        ),
        run=Run(
            id=RUN_ID,
            job_id=JOB_ID,
            state=RunState.COMPLETED,
            created_at=timestamp,
            updated_at=timestamp,
        ),
        move=Move(
            id=MOVE_ID,
            run_id=RUN_ID,
            sequence=1,
            move_type="model.infer",
            state=MoveState.COMPLETED,
            payload={
                "agent_provider_id": result.requested_agent_provider_id,
                "agent_provider_plugin_id": result.agent_provider_plugin_id,
                "model_provider_id": result.requested_model_provider_id,
                "model_provider_plugin_id": result.model_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "execution_profile": result.execution_profile,
                "binding_digest": result.binding_digest,
                "model_authority_scope_schema_id": (result.model_authority_scope_schema_id),
                "model_authority_scope_digest": result.model_authority_scope_digest,
            },
            created_at=timestamp,
            updated_at=timestamp,
        ),
        agent_run_invocation_id=rows[0]["invocation_id"],
        child_model_invocation_id=CHILD_INVOCATION_ID,
        outer_trace_event=Event(
            sequence=41,
            id=TRACE_EVENT_ID,
            event_type="test.agent.trace",
            actor_id=None,
            source="test",
            payload={},
            created_at=timestamp,
        ),
    )


def failed_facts_without_durable_child(
    *,
    app_home: Path,
    job_id: str,
) -> AgentRunFactValidationResult:
    return replace(
        durable_agent_facts(app_home=app_home, job_id=job_id),
        validation_state="failed",
        reason_code="agent_provider_failed",
        child_model_invocation_id=None,
    )


def invocation_result(
    *,
    app_home: Path,
    invocation_id: str | None,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    invocation_state: str = "succeeded",
    invocation_reason: str = "agent run completed.",
) -> MemoryAwareAgentRunInvocationResult:
    plan = profile_plan()
    succeeded = invocation_state == "succeeded"
    job_id = JOB_ID if succeeded else None
    run_id = RUN_ID if succeeded else None
    move_id = MOVE_ID if succeeded else None
    response = (
        AgentRunResponse.from_payload(
            {
                "schema_version": 1,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
                "output": [{"type": "text", "text": PRIVATE_OUTPUT}],
            }
        )
        if succeeded
        else None
    )
    return MemoryAwareAgentRunInvocationResult(
        app_home=app_home,
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="direct local HTTP command admitted.",
        initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        caller_plugin_id=None,
        requested_agent_provider_id=agent_provider_id,
        requested_model_provider_id=model_provider_id,
        selected_model_id=model_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
        agent_run_invocation_id=invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        child_model_invocation_id=(CHILD_INVOCATION_ID if succeeded else None),
        response_envelope=response,
        trace_event_id=(TRACE_EVENT_ID if succeeded else None),
        trace_event_sequence=(41 if succeeded else None),
        execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
        agent_provider_plugin_id="plugin.agent.primary",
        model_provider_plugin_id="plugin.model.primary",
        binding_schema_id="agent.run.memory_aware.binding.v1",
        binding_digest="sha256:" + "a" * 64,
        authority_scope_schema_id="agent.run.memory_aware.authority_scope.v1",
        authority_scope_digest="sha256:" + "b" * 64,
        model_authority_scope_schema_id="model.infer.authority_scope.v1",
        model_authority_scope_digest="sha256:" + "c" * 64,
        runtime_requirement_digest="sha256:" + "d" * 64,
        memory_recall_lanes=memory_lane_results(
            plan.recall,
            role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            binding_schema_id=MEMORY_RECALL_BINDING_SCHEMA_ID,
            authority_scope_schema_id=MEMORY_RECALL_AUTHORITY_SCOPE_SCHEMA_ID,
        ),
        memory_observe_lanes=memory_lane_results(
            plan.observe,
            role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            binding_schema_id=MEMORY_OBSERVE_BINDING_SCHEMA_ID,
            authority_scope_schema_id=MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
        ),
    )


def memory_lane_results(
    selections: tuple[object, ...],
    *,
    role: str,
    capability_name: str,
    binding_schema_id: str,
    authority_scope_schema_id: str,
) -> tuple[MemoryAwareAgentRunLaneResult, ...]:
    return tuple(
        MemoryAwareAgentRunLaneResult(
            role=role,
            capability_name=capability_name,
            provider_id=selection.provider_id,
            provider_plugin_id=f"plugin.{selection.provider_id}",
            participant_ordinal=ordinal,
            participant_required=selection.required,
            memory_scope_digest=_profile_digest(
                schema_id=MEMORY_SCOPE_PROFILE_SCHEMA_ID,
                identity_field="memory_scope_id",
                identity=selection.memory_scope_id,
            ),
            binding_schema_id=binding_schema_id,
            binding_digest="sha256:" + f"{ordinal + 1:x}" * 64,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest="sha256:" + f"{ordinal + 3:x}" * 64,
        )
        for ordinal, selection in enumerate(selections)
    )


def durable_lane_slots(
    lanes: tuple[MemoryAwareAgentRunLaneResult, ...],
) -> list[dict[str, object]]:
    return [
        {
            "provider_id": lane.provider_id,
            "provider_plugin_id": lane.provider_plugin_id,
            "participant_ordinal": lane.participant_ordinal,
            "participant_required": lane.participant_required,
            "binding_digest": lane.binding_digest,
            "authority_scope_schema_id": lane.authority_scope_schema_id,
            "authority_scope_digest": lane.authority_scope_digest,
        }
        for lane in lanes
    ]


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM command_idempotency
            ORDER BY profile_namespace, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


def assert_no_private_content(
    test: unittest.TestCase,
    rows: tuple[dict[str, object], ...],
) -> None:
    durable = repr(rows)
    for private_value in (
        PRIVATE_PROMPT_A,
        PRIVATE_PROMPT_B,
        PRIVATE_OUTPUT,
        PRIVATE_EXCEPTION,
    ):
        test.assertNotIn(private_value, durable)


if __name__ == "__main__":
    unittest.main()
