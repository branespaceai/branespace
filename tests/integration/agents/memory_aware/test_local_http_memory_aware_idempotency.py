from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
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
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
)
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
from tests.support.agents.memory_aware.local_http_idempotency_support import (
    AGENT_PROVIDER_ID,
    COMMANDS_MODULE,
    IDEMPOTENCY_KEY,
    MODEL_ID,
    MODEL_PROVIDER_ID,
    PRIVATE_EXCEPTION,
    PRIVATE_INVOKE,
    PRIVATE_PROMPT_A,
    PRIVATE_PROMPT_B,
    assert_no_private_content,
    command_idempotency_rows,
    failed_facts_without_durable_child,
    initialized_host,
    invocation_result,
    invoke_fixture,
    request_payload,
)


class LocalHttpMemoryAwareAgentRunTests(unittest.TestCase):
    @contextmanager
    def _host(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source_root, mounted_runtime = initialized_host(Path(tmpdir))
            try:
                authority_scope = f"app_home:{app_home}"
                submit = partial(
                    invoke_fixture,
                    app_home,
                    source_root,
                    mounted_runtime,
                    authority_scope=authority_scope,
                )
                yield app_home, submit, mounted_runtime, authority_scope
            finally:
                asyncio.run(mounted_runtime.stop())

    @staticmethod
    def _succeed_for(app_home: Path):
        def succeed(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
            return invocation_result(
                app_home=app_home,
                invocation_id=kwargs["agent_run_invocation_id"],
                agent_provider_id=kwargs["agent_provider_id"],
                model_provider_id=kwargs["model_provider_id"],
                model_id=kwargs["model_id"],
            )

        return succeed

    @staticmethod
    def _invoke_pair(submit, **kwargs: Any):
        first = submit(prompt=PRIVATE_PROMPT_A, **kwargs)
        duplicate = submit(prompt=PRIVATE_PROMPT_B, **kwargs)
        return first, duplicate

    def _assert_in_progress_suppression(
        self,
        app_home: Path,
        first: Any,
        duplicate: Any,
        *,
        invocation_state: str = "outcome_unknown",
    ) -> tuple[dict[str, object], ...]:
        self.assertEqual(first.result_state, "outcome_unknown", first)
        self.assertEqual(first.invocation_state, invocation_state)
        self.assertEqual(first.idempotency_record_state, "in_progress")
        self.assertIsNone(first.response_payload)
        self.assertEqual(duplicate.result_state, "duplicate_in_progress", duplicate)
        self.assertEqual(duplicate.agent_run_invocation_id, first.agent_run_invocation_id)
        rows = command_idempotency_rows(app_home)
        self.assertEqual(rows[0]["state"], "in_progress")
        assert_no_private_content(self, rows)
        return rows

    def test_profile_namespace_isolates_memory_aware_key_from_legacy_scope(self) -> None:
        with self._host() as (app_home, submit, _, authority_scope):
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
            with patch(PRIVATE_INVOKE, side_effect=self._succeed_for(app_home)) as invoke:
                result = submit(prompt=PRIVATE_PROMPT_A)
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
        with self._host() as (app_home, submit, _, _):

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
                first, duplicate = self._invoke_pair(submit)
            self.assertEqual(invoke.call_count, 1)
            self._assert_in_progress_suppression(app_home, first, duplicate)

    def test_unexpected_invocation_exception_stays_in_progress_and_is_sanitized(self) -> None:
        with self._host() as (app_home, submit, _, _):
            with patch(PRIVATE_INVOKE, side_effect=RuntimeError(PRIVATE_EXCEPTION)) as invoke:
                first, duplicate = self._invoke_pair(submit)
            self.assertEqual(invoke.call_count, 1)
            rows = self._assert_in_progress_suppression(app_home, first, duplicate)
            assert first.agent_run_invocation_id is not None
            uuid.UUID(first.agent_run_invocation_id)
            self.assertNotIn(PRIVATE_EXCEPTION, repr(first))
            self.assertEqual(rows[0]["invocation_id"], first.agent_run_invocation_id)

    def test_finalization_uncertainty_stays_in_progress_and_suppresses_retry(self) -> None:
        with self._host() as (app_home, submit, _, _):
            with (
                patch(PRIVATE_INVOKE, side_effect=self._succeed_for(app_home)) as invoke,
                patch(
                    f"{COMMANDS_MODULE}.complete_command_idempotency",
                    side_effect=RuntimeError(PRIVATE_EXCEPTION),
                ) as complete,
            ):
                first, duplicate = self._invoke_pair(submit)
            invoke.assert_called_once()
            complete.assert_called_once()
            self.assertNotIn(PRIVATE_EXCEPTION, repr(first))
            self._assert_in_progress_suppression(
                app_home, first, duplicate, invocation_state="succeeded"
            )

    def test_reserved_uuid_is_retained_when_prebinding_fails(self) -> None:
        with self._host() as (app_home, submit, _, _):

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
                first, duplicate = self._invoke_pair(submit)
            invoke.assert_called_once()
            self.assertEqual(first.result_state, "failed", first)
            self.assertEqual(first.invocation_state, "admission_denied")
            self.assertEqual(first.idempotency_record_state, "failed")
            self.assertEqual(first.idempotency_failure_reason, "admission_denied")
            assert first.agent_run_invocation_id is not None
            uuid.UUID(first.agent_run_invocation_id)
            self.assertEqual(duplicate.result_state, "duplicate_failed", duplicate)
            self.assertEqual(duplicate.agent_run_invocation_id, first.agent_run_invocation_id)
            rows = command_idempotency_rows(app_home)
            self.assertEqual(rows[0]["invocation_id"], first.agent_run_invocation_id)
            self.assertEqual(rows[0]["failure_reason"], "admission_denied")
            assert_no_private_content(self, rows)

    def test_transient_failure_child_is_omitted_without_losing_terminal_failure(self) -> None:
        with self._host() as (app_home, submit, _, _):

            def fail(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return replace(
                    self._succeed_for(app_home)(**kwargs),
                    invocation_state="failed",
                    invocation_reason="agent_provider_failed",
                    response_envelope=None,
                )

            with patch(PRIVATE_INVOKE, side_effect=fail) as invoke:
                result, duplicate = self._invoke_pair(
                    submit, fact_reader=failed_facts_without_durable_child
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

    def _assert_inconsistent_result(self, fact_reader, **changes: Any) -> None:
        with self._host() as (app_home, submit, _, _):

            def inconsistent(**kwargs: Any) -> MemoryAwareAgentRunInvocationResult:
                return replace(self._succeed_for(app_home)(**kwargs), **changes)

            with patch(PRIVATE_INVOKE, side_effect=inconsistent) as invoke:
                result = submit(prompt=PRIVATE_PROMPT_A, fact_reader=fact_reader)
            invoke.assert_called_once()
            self.assertEqual(result.result_state, "outcome_unknown", result)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.idempotency_record_state, "in_progress")
            self.assertEqual(command_idempotency_rows(app_home)[0]["state"], "in_progress")

    def test_terminal_failure_cannot_omit_a_durable_outer_trace(self) -> None:
        self._assert_inconsistent_result(
            failed_facts_without_durable_child,
            invocation_state="failed",
            invocation_reason="agent_provider_failed",
            response_envelope=None,
            trace_event_id=None,
            trace_event_sequence=None,
        )
