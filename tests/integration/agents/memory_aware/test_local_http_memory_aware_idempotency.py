from __future__ import annotations

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core import AgentRunInvocationResult
from branespace.app.services.agents.runs.memory_aware import (
    MemoryAwareAgentRunInvocationResult,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    reserve_command_idempotency,
)
from branespace.app.services.governance.local_access.http_memory_aware_agent_runs.commands import (
    idempotency_selector_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.services.agent_runs import (
    AGENT_RUN_COMPLETED_REASON,
    AgentRunFactValidationResult,
)
from tests.support.agents.memory_aware.local_http_idempotency_support import (
    AGENT_PROVIDER_ID,
    COMMANDS_MODULE,
    FOREIGN_JOB_ID,
    FOREIGN_TRACE_EVENT_ID,
    IDEMPOTENCY_KEY,
    MODEL_ID,
    MODEL_PROVIDER_ID,
    PRIVATE_EXCEPTION,
    PRIVATE_INVOKE,
    PRIVATE_OUTPUT,
    PRIVATE_PROMPT_A,
    PRIVATE_PROMPT_B,
    assert_no_private_content,
    command_idempotency_rows,
    durable_agent_facts,
    failed_facts_without_durable_child,
    initialized_host,
    invocation_result,
    invoke_fixture,
    profile_plan,
    request_payload,
)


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
            with select_core_storage(app_home) as selected:
                legacy_reservation = reserve_command_idempotency(
                    storage_provider=selected.conversation_storage(),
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
