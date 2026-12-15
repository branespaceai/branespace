from __future__ import annotations

import threading
import unittest
from collections.abc import Callable, Mapping
from types import MappingProxyType

from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
    AgentRunContextUnavailable,
    AgentRunConversationHistoryAuthorityDenied,
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
    AgentRunOperationBindingContext,
    AgentRunProviderInvocationContext,
    BoundModelAttemptController,
)
from branespace.app.services.models.inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.agents.runs.agent_run_outcomes import (
    classify_agent_run_handler_outcome,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)

BINDING_DIGEST = "sha256:" + ("1" * 64)
CURRENT_GOAL_BLOCK: Mapping[str, str] = MappingProxyType(
    {"type": "text", "text": "Current question"}
)
CURRENT_ATTACHMENT_BLOCK: Mapping[str, object] = MappingProxyType(
    {
        "type": "artifact",
        "artifact_id": "00000000-0000-4000-8000-000000000001",
        "artifact_version_id": "00000000-0000-4000-8000-000000000002",
        "content_object_id": ("97b0560280ed60a5a1eaa1bc45492543c8a986ad5a25b468c427eb83c3e88191"),
        "display_name": "current.txt",
        "media_type": "text/plain",
        "size_bytes": 7,
        "encoding": "base64",
        "data": "Y3VycmVudA==",
    }
)


def successful_provider_result() -> BoundModelInferenceInvocationResult:
    return BoundModelInferenceInvocationResult(
        invocation_state="succeeded",
        invocation_reason="model response valid",
        response_envelope={"data": "transient"},
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        trace_state="recorded",
        trace_reason="trace event recorded.",
        trace_event_id="trace-1",
        trace_event_sequence=1,
    )


def successful_attempt() -> AgentRunBoundModelAttemptResult:
    return AgentRunBoundModelAttemptResult(
        attempt_state="succeeded",
        provider_result=successful_provider_result(),
        child_model_invocation_id="child-1",
    )


def binding_context(
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
) -> AgentRunOperationBindingContext:
    return AgentRunOperationBindingContext(
        schema_version=1,
        execution_profile=execution_profile,
        binding_digest=BINDING_DIGEST,
    )


def bounded_history_source(
    authority_revalidator=None,
) -> AgentRunConversationHistorySource:
    if authority_revalidator is not None:
        authority_revalidator(object())
    return AgentRunConversationHistorySource(
        messages=(
            AgentRunConversationHistorySourceMessage(
                message_id="message-user",
                role="user",
                text_blocks=("Earlier question",),
            ),
            AgentRunConversationHistorySourceMessage(
                message_id="message-assistant",
                role="assistant",
                text_blocks=("Earlier answer",),
            ),
        ),
        truncated=False,
    )


def protected_history_payload(history) -> dict[str, object]:
    return {
        "input": [
            *(block for message in history.messages for block in message.content),
            CURRENT_GOAL_BLOCK,
        ]
    }


def protected_contextual_history_payload(history) -> dict[str, object]:
    payload = protected_history_payload(history)
    payload["input"].append(CURRENT_ATTACHMENT_BLOCK)  # type: ignore[union-attr]
    return payload


class CountingHost:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _payload: object) -> AgentRunBoundModelAttemptResult:
        self.calls += 1
        return successful_attempt()


def single_move_context(
    host_attempt: Callable[[object], AgentRunBoundModelAttemptResult],
) -> AgentRunProviderInvocationContext:
    return AgentRunProviderInvocationContext(
        operation_binding_context=binding_context(),
        controller=BoundModelAttemptController(host_attempt),
    )


def history_context(
    host_attempt: Callable[[object], AgentRunBoundModelAttemptResult],
    *,
    source=bounded_history_source,
    materialization_authority=lambda _connection: None,
    custody_authority=lambda: None,
    execution_profile: str = AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    current_request_blocks: tuple[Mapping[str, object], ...] = (CURRENT_GOAL_BLOCK,),
) -> AgentRunProviderInvocationContext:
    return AgentRunProviderInvocationContext(
        operation_binding_context=binding_context(execution_profile),
        controller=BoundModelAttemptController(
            host_attempt,
            execution_profile=execution_profile,
            conversation_history_source=source,
            conversation_history_materialization_authority_revalidator=materialization_authority,
            conversation_history_authority_revalidator=custody_authority,
            conversation_history_current_request_blocks=current_request_blocks,
        ),
    )


def invoke_from_foreign_thread(context: AgentRunProviderInvocationContext) -> list[BaseException]:
    errors: list[BaseException] = []

    def invoke() -> None:
        try:
            context.invoke_bound_model_inference({})
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=invoke)
    thread.start()
    thread.join()
    return errors


class AgentRunProviderInvocationContextTests(unittest.TestCase):
    def test_context_exposes_only_binding_and_bound_model_operation(self) -> None:
        context = single_move_context(lambda _payload: successful_attempt())

        self.assertEqual(context.operation_binding_context.binding_digest, BINDING_DIGEST)
        self.assertTrue(callable(context.invoke_bound_model_inference))
        for forbidden in (
            "require_default_connection",
            "require_secret",
            "invoke_capability",
            "create_job",
            "create_run",
            "create_move",
            "append_event",
            "create_relation",
            "database",
            "transaction",
        ):
            self.assertFalse(hasattr(context, forbidden), forbidden)

    def test_one_active_scope_attempt_reaches_host_once(self) -> None:
        payloads: list[object] = []
        context = single_move_context(
            lambda payload: payloads.append(payload) or successful_attempt()
        )

        result = context.invoke_bound_model_inference({"input": "transient"})
        snapshot = context._freeze_and_revoke()

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(payloads, [{"input": "transient"}])
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertFalse(snapshot.cardinality_violated)
        self.assertEqual(snapshot.attempt, successful_attempt())

    def test_second_active_scope_attempt_poisoned_without_second_host_call(self) -> None:
        host = CountingHost()
        context = single_move_context(host)
        context.invoke_bound_model_inference({})

        with self.assertRaisesRegex(AgentRunContextUnavailable, "unavailable"):
            context.invoke_bound_model_inference({})

        snapshot = context._freeze_and_revoke()
        self.assertEqual(host.calls, 1)
        self.assertEqual(snapshot.callback_attempt_count, 1)
        self.assertTrue(snapshot.cardinality_violated)

    def test_cross_thread_active_attempt_poisoned_without_host_work(self) -> None:
        host = CountingHost()
        context = single_move_context(host)
        errors = invoke_from_foreign_thread(context)

        snapshot = context._freeze_and_revoke()
        self.assertEqual(host.calls, 0)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], AgentRunContextUnavailable)
        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertTrue(snapshot.cardinality_violated)

    def test_cross_thread_violation_prevents_later_owner_thread_host_work(self) -> None:
        host = CountingHost()
        context = single_move_context(host)
        errors = invoke_from_foreign_thread(context)

        with self.assertRaises(AgentRunContextUnavailable):
            context.invoke_bound_model_inference({})

        snapshot = context._freeze_and_revoke()
        self.assertEqual(host.calls, 0)
        self.assertEqual(len(errors), 1)
        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertTrue(snapshot.cardinality_violated)

    def test_reentrant_attempt_poisoned_without_second_host_call(self) -> None:
        controller: BoundModelAttemptController
        host_calls = 0

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal host_calls
            host_calls += 1
            with self.assertRaises(AgentRunContextUnavailable):
                controller.invoke({"reentrant": True})
            return successful_attempt()

        controller = BoundModelAttemptController(host_attempt)
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=controller,
        )

        context.invoke_bound_model_inference({})
        snapshot = context._freeze_and_revoke()

        self.assertEqual(host_calls, 1)
        self.assertTrue(snapshot.cardinality_violated)

    def test_post_revoke_attempt_is_side_effect_free_and_cannot_change_snapshot(self) -> None:
        host = CountingHost()
        context = single_move_context(host)
        context.invoke_bound_model_inference({})
        before = context._freeze_and_revoke()

        with self.assertRaises(AgentRunContextUnavailable):
            context.invoke_bound_model_inference({"retained": True})
        after = context._freeze_and_revoke()

        self.assertEqual(host.calls, 1)
        self.assertIs(before, after)
        self.assertFalse(after.cardinality_violated)

    def test_zero_call_snapshot_remains_distinct_from_cardinality_violation(self) -> None:
        context = single_move_context(lambda _payload: successful_attempt())

        snapshot = context._freeze_and_revoke()

        self.assertEqual(snapshot.callback_attempt_count, 0)
        self.assertFalse(snapshot.cardinality_violated)
        self.assertIsNone(snapshot.attempt)

    def test_agent_context_admits_public_progress_but_not_model_output_deltas(self) -> None:
        emitted: list[tuple[str, dict[str, str]]] = []
        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=BoundModelAttemptController(lambda _payload: successful_attempt()),
            activity_sink=lambda kind, payload: emitted.append((kind, dict(payload))),
        )

        context.emit_activity(
            "reasoning_summary",
            {"summary": "Prepared a concise public progress summary."},
        )
        with self.assertRaisesRegex(AgentRunContextUnavailable, "unavailable"):
            context.emit_activity("output_text_delta", {"text": "spoofed delta"})

        self.assertEqual(
            emitted,
            [
                (
                    "reasoning_summary",
                    {"summary": "Prepared a concise public progress summary."},
                )
            ],
        )

    def test_history_profile_reads_one_immutable_snapshot_and_uses_every_handle(self) -> None:
        host_payloads: list[object] = []
        source_reads = 0

        def read_source(authority_revalidator) -> AgentRunConversationHistorySource:
            nonlocal source_reads
            authority_revalidator(object())
            source_reads += 1
            return bounded_history_source()

        context = history_context(
            lambda payload: host_payloads.append(payload) or successful_attempt(),
            source=read_source,
        )

        history = context.read_bounded_conversation_history()
        self.assertEqual(source_reads, 1)
        self.assertFalse(history.truncated)
        self.assertEqual(
            [(message.role, message.content[0]["text"]) for message in history.messages],
            [
                ("user", "Earlier question"),
                ("assistant", "Earlier answer"),
            ],
        )
        with self.assertRaises(TypeError):
            history.messages[0].content[0]["text"] = "changed"  # type: ignore[index]

        handles = tuple(message.handle for message in history.messages)
        result = context.invoke_bound_model_inference(
            protected_history_payload(history),
            conversation_history_handles=handles,
        )
        frozen = context._freeze_and_revoke()

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(host_payloads, [protected_history_payload(history)])
        self.assertTrue(frozen.conversation_history_read)
        self.assertEqual(
            frozen.conversation_history_message_ids,
            ("message-user", "message-assistant"),
        )

    def test_history_profile_accepts_proved_empty_selection(self) -> None:
        host = CountingHost()
        context = history_context(
            host,
            source=lambda authority_revalidator: (
                authority_revalidator(object())
                or AgentRunConversationHistorySource(messages=(), truncated=False)
            ),
        )

        history = context.read_bounded_conversation_history()
        context.invoke_bound_model_inference(
            protected_history_payload(history),
            conversation_history_handles=(),
        )
        frozen = context._freeze_and_revoke()

        self.assertEqual(history.messages, ())
        self.assertEqual(host.calls, 1)
        self.assertTrue(frozen.conversation_history_read)
        self.assertEqual(frozen.conversation_history_message_ids, ())

    def test_history_profile_revalidates_authority_before_materialization_and_custody(
        self,
    ) -> None:
        checks: list[str] = []
        host_calls = 0

        def source(authority_revalidator) -> AgentRunConversationHistorySource:
            authority_revalidator(object())
            checks.append("materialized")
            return bounded_history_source()

        def materialization_authority(_connection: object) -> None:
            checks.append("materialization_authority")

        def custody_authority() -> None:
            checks.append("custody_authority")

        def host_attempt(_payload: object) -> AgentRunBoundModelAttemptResult:
            nonlocal host_calls
            host_calls += 1
            checks.append("host")
            return successful_attempt()

        context = history_context(
            host_attempt,
            source=source,
            materialization_authority=materialization_authority,
            custody_authority=custody_authority,
        )

        history = context.read_bounded_conversation_history()
        context.invoke_bound_model_inference(
            protected_history_payload(history),
            conversation_history_handles=tuple(message.handle for message in history.messages),
        )

        self.assertEqual(
            checks,
            [
                "materialization_authority",
                "materialized",
                "custody_authority",
                "custody_authority",
                "host",
            ],
        )
        self.assertEqual(host_calls, 1)

    def test_history_profile_revalidates_before_returning_snapshot_custody(self) -> None:
        revoked = False
        host = CountingHost()

        def source(authority_revalidator) -> AgentRunConversationHistorySource:
            nonlocal revoked
            authority_revalidator(object())
            materialized = bounded_history_source()
            revoked = True
            return materialized

        def custody_authority() -> None:
            if revoked:
                raise RuntimeError("revoked after materialization")

        context = history_context(host, source=source, custody_authority=custody_authority)

        with self.assertRaises(AgentRunContextUnavailable):
            context.read_bounded_conversation_history()
        frozen = context._freeze_and_revoke()

        self.assertEqual(host.calls, 0)
        self.assertFalse(frozen.cardinality_violated)
        self.assertEqual(frozen.conversation_history_failure_state, "unavailable")
        self.assertTrue(frozen.conversation_history_read)
        self.assertEqual(frozen.conversation_history_message_ids, ())

    def test_failed_history_cannot_be_retried_or_bypassed_with_a_fake_success(self) -> None:
        for failure, expected in (
            (RuntimeError("source unavailable"), "unavailable"),
            (AgentRunContextUnavailable("source unavailable"), "unavailable"),
            (AgentRunConversationHistoryAuthorityDenied(), "authority_denied"),
        ):
            with self.subTest(failure=type(failure).__name__):
                host = CountingHost()
                source_calls = 0

                def source(_authority_revalidator, error=failure):
                    nonlocal source_calls
                    source_calls += 1
                    raise error

                controller = BoundModelAttemptController(
                    host,
                    execution_profile=(
                        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
                    ),
                    conversation_history_source=source,
                    conversation_history_materialization_authority_revalidator=lambda _: None,
                    conversation_history_authority_revalidator=lambda: None,
                    conversation_history_current_request_blocks=(CURRENT_GOAL_BLOCK,),
                )
                for _ in range(2):
                    with self.assertRaises(AgentRunContextUnavailable):
                        controller.read_bounded_conversation_history()
                with self.assertRaises(AgentRunContextUnavailable):
                    controller.invoke({"input": [CURRENT_GOAL_BLOCK]})
                snapshot = controller.freeze_and_revoke()
                outcome = classify_agent_run_handler_outcome(
                    cardinality_violated=snapshot.cardinality_violated,
                    attempt_state=snapshot.conversation_history_failure_state,
                    provider_failed=False,
                    provider_result_valid=True,
                )
                self.assertEqual(source_calls, 1)
                self.assertEqual(host.calls, 0)
                self.assertEqual(snapshot.callback_attempt_count, 0)
                self.assertIsNone(snapshot.attempt)
                self.assertFalse(snapshot.cardinality_violated)
                self.assertEqual(outcome.state, "failed")
                self.assertEqual(outcome.failure_reason, f"bound_model_{expected}")

    def test_history_profile_fails_closed_when_custody_authority_changes(self) -> None:
        host = CountingHost()
        custody_checks = 0

        def deny_custody() -> None:
            nonlocal custody_checks
            custody_checks += 1
            if custody_checks > 1:
                raise RuntimeError("revoked")

        context = history_context(host, custody_authority=deny_custody)

        history = context.read_bounded_conversation_history()
        result = context.invoke_bound_model_inference(
            protected_history_payload(history),
            conversation_history_handles=tuple(message.handle for message in history.messages),
        )

        self.assertEqual(result.invocation_state, "unavailable")
        self.assertEqual(host.calls, 0)

    def test_history_profile_rejects_any_non_exact_handle_tuple_before_host_work(self) -> None:
        for variant in ("missing", "reordered", "duplicated"):
            with self.subTest(variant=variant):
                host = CountingHost()
                context = history_context(host)
                history = context.read_bounded_conversation_history()
                exact = tuple(message.handle for message in history.messages)
                supplied = {
                    "missing": exact[:1],
                    "reordered": tuple(reversed(exact)),
                    "duplicated": (exact[0], exact[0]),
                }[variant]

                with self.assertRaises(AgentRunContextUnavailable):
                    context.invoke_bound_model_inference(
                        protected_history_payload(history),
                        conversation_history_handles=supplied,
                    )
                frozen = context._freeze_and_revoke()

                self.assertEqual(host.calls, 0)
                self.assertTrue(frozen.cardinality_violated)
                self.assertIsNone(frozen.attempt)
                self.assertEqual(frozen.conversation_history_message_ids, ())

    def test_history_profile_binds_exact_protected_blocks_before_host_work(self) -> None:
        for variant in (
            "history_omitted",
            "history_substituted",
            "history_reordered",
            "goal_omitted",
            "goal_duplicated",
            "attachment_omitted",
            "attachment_duplicated",
        ):
            with self.subTest(variant=variant):
                host = CountingHost()
                context = history_context(
                    host,
                    execution_profile=AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
                    current_request_blocks=(CURRENT_GOAL_BLOCK, CURRENT_ATTACHMENT_BLOCK),
                )
                history = context.read_bounded_conversation_history()
                exact_handles = tuple(message.handle for message in history.messages)
                history_blocks = [
                    block for message in history.messages for block in message.content
                ]
                exact_input = [
                    *history_blocks,
                    CURRENT_GOAL_BLOCK,
                    CURRENT_ATTACHMENT_BLOCK,
                ]
                adversarial_input = {
                    "history_omitted": [
                        *history_blocks[1:],
                        CURRENT_GOAL_BLOCK,
                        CURRENT_ATTACHMENT_BLOCK,
                    ],
                    "history_substituted": [
                        dict(history_blocks[0]),
                        *history_blocks[1:],
                        CURRENT_GOAL_BLOCK,
                        CURRENT_ATTACHMENT_BLOCK,
                    ],
                    "history_reordered": [
                        *reversed(history_blocks),
                        CURRENT_GOAL_BLOCK,
                        CURRENT_ATTACHMENT_BLOCK,
                    ],
                    "goal_omitted": [
                        *history_blocks,
                        CURRENT_ATTACHMENT_BLOCK,
                    ],
                    "goal_duplicated": [
                        *exact_input,
                        dict(CURRENT_GOAL_BLOCK),
                    ],
                    "attachment_omitted": [
                        *history_blocks,
                        CURRENT_GOAL_BLOCK,
                    ],
                    "attachment_duplicated": [
                        *exact_input,
                        dict(CURRENT_ATTACHMENT_BLOCK),
                    ],
                }[variant]

                with self.assertRaises(AgentRunContextUnavailable):
                    context.invoke_bound_model_inference(
                        {"input": adversarial_input},
                        conversation_history_handles=exact_handles,
                    )
                frozen = context._freeze_and_revoke()

                self.assertEqual(host.calls, 0)
                self.assertTrue(frozen.cardinality_violated)
                self.assertIsNone(frozen.attempt)

    def test_history_source_is_single_read_and_thread_affine(self) -> None:
        source_reads = 0

        def read_source(authority_revalidator) -> AgentRunConversationHistorySource:
            nonlocal source_reads
            authority_revalidator(object())
            source_reads += 1
            return bounded_history_source()

        context = history_context(lambda _payload: successful_attempt(), source=read_source)
        context.read_bounded_conversation_history()

        with self.assertRaises(AgentRunContextUnavailable):
            context.read_bounded_conversation_history()

        self.assertEqual(source_reads, 1)
        self.assertTrue(context._freeze_and_revoke().cardinality_violated)

    def test_legacy_profile_cannot_read_or_claim_conversation_history(self) -> None:
        source_reads = 0

        def read_source(authority_revalidator) -> AgentRunConversationHistorySource:
            nonlocal source_reads
            authority_revalidator(object())
            source_reads += 1
            return bounded_history_source()

        context = AgentRunProviderInvocationContext(
            operation_binding_context=binding_context(),
            controller=BoundModelAttemptController(
                lambda _payload: successful_attempt(),
                conversation_history_source=read_source,
            ),
        )

        with self.assertRaises(AgentRunContextUnavailable):
            context.read_bounded_conversation_history()

        self.assertEqual(source_reads, 0)
        self.assertTrue(context._freeze_and_revoke().cardinality_violated)


if __name__ == "__main__":
    unittest.main()
