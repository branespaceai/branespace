from __future__ import annotations

import tempfile
import unittest
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.agents.runs.core.model_child as model_child
import branespace.app.services.governance.capabilities.invocations.queries as invocation_queries
from branespace.app.services.agents.runs.core.model_child import execute_strict_model_child
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
    prepare_model_inference_provider_invocation,
)
from branespace.app.services.models.inference.bindings import (
    ModelInferenceProviderBindingContext,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_delegation import (
    MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_CONTRACT_INVALID_REASON,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tests.support.plugins.lifecycle import (
    STRICT_AGENT_PROVIDER_PLUGIN_ID as AGENT_PROVIDER_PLUGIN_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_INVALID_RESPONSE_SENTINEL as INVALID_RESPONSE_SENTINEL,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_ID as MODEL_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_OUTPUT_SENTINEL as MODEL_OUTPUT_SENTINEL,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_PROVIDER_ID as MODEL_PROVIDER_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_PROVIDER_PLUGIN_ID as MODEL_PROVIDER_PLUGIN_ID,
)
from tests.support.plugins.lifecycle import (
    STRICT_PROVIDER_FAILURE_SENTINEL as PROVIDER_FAILURE_SENTINEL,
)
from tests.support.plugins.lifecycle import (
    install_enable_activate_plugin,
    model_authority_scope,
    model_request,
    write_agent_model_caller,
    write_leaf_model_provider,
)
from tests.support.substrate.home import initialized_home

AGENT_PROVIDER_ID = "ai.branespace.fixture.strict_agent_provider.default"
ORIGINAL_CALLER_PLUGIN_ID = "ai.branespace.fixture.strict_original_caller"

BINDING_DIGEST = "sha256:" + ("1" * 64)
AGENT_AUTHORITY_SCOPE_DIGEST = "sha256:" + ("2" * 64)
MODEL_INPUT_SENTINEL = "strict-child-private-input"

STRICT_CHILD_EVENT_TYPES = (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
PROVIDER_RESULT_FIELDS = {
    "invocation_state",
    "invocation_reason",
    "response_envelope",
    "provider_error_type",
    "provider_error_reason",
    "response_error",
    "trace_state",
    "trace_reason",
    "trace_event_id",
    "trace_event_sequence",
}


@dataclass(frozen=True)
class StrictLeafFixture:
    app_home: Path
    plugin_source_root: Path
    call_log_path: Path


class AgentRunStrictModelChildTests(unittest.TestCase):
    def test_success_commits_intent_and_started_before_one_leaf_side_effect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            request = prepared.request_envelope
            assert request is not None
            child_invocation_id = request.invocation_id
            captured_child_ids: list[str] = []

            binding = prepared.operation_binding_context
            self.assertIsInstance(binding, ModelInferenceProviderBindingContext)
            assert isinstance(binding, ModelInferenceProviderBindingContext)
            self.assertFalse(binding.downstream_required)
            self.assertIsNone(binding.downstream)
            self.assertEqual(binding.binding_count, 1)
            self.assertEqual(binding.primary.provider_id, MODEL_PROVIDER_ID)

            original_invoke = model_child._invoke_untyped_prepared_capability_provider
            durable_prefixes_seen_at_dispatch: list[tuple[str, ...]] = []

            def invoke_after_durable_prefix(*args: Any, **kwargs: Any):
                durable_prefixes_seen_at_dispatch.append(
                    tuple(event.event_type for event in child_events(fixture, child_invocation_id))
                )
                return original_invoke(*args, **kwargs)

            def payload_factory(captured_id: str):
                captured_child_ids.append(captured_id)
                return intent_payload(captured_id)

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                side_effect=invoke_after_durable_prefix,
            ):
                attempt = execute_strict_model_child(
                    prepared=prepared,
                    intent_actor_id=AGENT_PROVIDER_PLUGIN_ID,
                    intent_payload_factory=payload_factory,
                )

            events = child_events(fixture, child_invocation_id)
            self.assertEqual(captured_child_ids, [child_invocation_id])
            self.assertEqual(
                durable_prefixes_seen_at_dispatch,
                [
                    (
                        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                        MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    )
                ],
            )
            self.assertEqual(provider_call_count(fixture), 1)
            self.assertEqual(attempt.attempt_state, "succeeded")
            self.assertEqual(attempt.child_model_invocation_id, child_invocation_id)
            self.assertEqual(
                events,
                (
                    attempt.intent_event,
                    attempt.started_event,
                    attempt.terminal_event,
                    attempt.trace_event,
                ),
            )
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                ),
            )
            self.assertEqual(len({event.id for event in events}), 4)
            self.assertEqual(
                tuple(event.sequence for event in events),
                tuple(sorted(event.sequence for event in events)),
            )

            intent, started, terminal, trace = events
            self.assertEqual(intent.actor_id, AGENT_PROVIDER_PLUGIN_ID)
            self.assertEqual(intent.source, AGENT_RUN_EVENT_SOURCE)
            self.assertEqual(intent.payload["child_model_invocation_id"], child_invocation_id)
            for event in (started, terminal, trace):
                self.assertEqual(event.actor_id, AGENT_PROVIDER_PLUGIN_ID)
                self.assertEqual(event.payload["invocation_id"], child_invocation_id)
                self.assertEqual(event.payload["caller_plugin_id"], AGENT_PROVIDER_PLUGIN_ID)
                self.assertEqual(event.payload["selected_provider_id"], MODEL_PROVIDER_ID)
                self.assertEqual(
                    event.payload["selected_provider_plugin_id"],
                    MODEL_PROVIDER_PLUGIN_ID,
                )
                self.assertFalse(event.payload["payload_persisted"])
                self.assertFalse(event.payload["response_data_persisted"])
            self.assertEqual(started.source, MODEL_INVOCATION_EVENT_SOURCE)
            self.assertEqual(terminal.source, MODEL_INVOCATION_EVENT_SOURCE)
            self.assertEqual(trace.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
            self.assertEqual(attempt.provider_result.trace_event_id, trace.id)
            self.assertEqual(attempt.provider_result.trace_event_sequence, trace.sequence)
            self.assertEqual(attempt.provider_result.trace_state, "recorded")
            self.assertIsNotNone(attempt.provider_result.response_envelope)
            assert attempt.provider_result.response_envelope is not None
            self.assertEqual(
                attempt.provider_result.response_envelope.data["output"][0]["text"],
                MODEL_OUTPUT_SENTINEL,
            )
            self.assert_provider_surface_is_sanitized(attempt)
            self.assert_content_free(events)
            self.assert_exact_strict_diagnostics(attempt, state="succeeded")
            self.assertEqual(
                event_store.read_events_by_type(
                    database_path(fixture.app_home),
                    event_types=(MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE,),
                ),
                (),
            )

    def test_provider_failure_and_response_invalid_keep_exact_host_facts(self) -> None:
        cases = (
            (
                "provider_failure",
                "failed",
                "provider_failed",
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                "failed",
                "timeout",
            ),
            (
                "provider_exception",
                "failed",
                "provider_failed",
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                "failed",
                "provider_failed",
            ),
            (
                "response_invalid",
                "response_invalid",
                "response_invalid",
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
                "response_invalid",
                None,
            ),
        )
        for (
            mode,
            attempt_state,
            invocation_state,
            terminal_type,
            terminal_state,
            provider_failure_code,
        ) in cases:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                fixture = strict_leaf_fixture(Path(tmpdir), mode=mode)
                prepared = prepare_child(fixture)
                child_invocation_id = prepared.request_envelope.invocation_id

                attempt = execute_child(prepared)

                events = child_events(fixture, child_invocation_id)
                self.assertEqual(provider_call_count(fixture), 1)
                self.assertEqual(attempt.attempt_state, attempt_state)
                self.assertEqual(attempt.provider_result.invocation_state, invocation_state)
                self.assertIsNone(attempt.provider_result.response_envelope)
                self.assertEqual(
                    tuple(event.event_type for event in events),
                    (
                        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                        MODEL_INVOCATION_STARTED_EVENT_TYPE,
                        terminal_type,
                        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    ),
                )
                self.assertEqual(
                    events,
                    (
                        attempt.intent_event,
                        attempt.started_event,
                        attempt.terminal_event,
                        attempt.trace_event,
                    ),
                )
                self.assertEqual(events[2].payload["terminal_state"], terminal_state)
                self.assertEqual(events[3].payload["invocation_state"], invocation_state)
                self.assertEqual(
                    events[2].payload["provider_error_reason"],
                    provider_failure_code,
                )
                self.assertEqual(
                    events[3].payload["provider_error_reason"],
                    provider_failure_code,
                )
                self.assertEqual(attempt.provider_result.trace_event_id, events[3].id)
                self.assert_provider_surface_is_sanitized(attempt)
                self.assert_content_free(events)
                self.assert_exact_strict_diagnostics(
                    attempt,
                    state=invocation_state,
                    provider_failure_code=provider_failure_code,
                )

    def test_model_contract_exception_text_never_crosses_strict_boundary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            secret_detail = "secret-bearing-model-contract-diagnostic"

            with patch.object(
                model_child.ModelInferenceResponse,
                "from_payload",
                side_effect=model_child.ModelInferenceContractValidationError(secret_detail),
            ):
                attempt = execute_child(prepared)

            self.assertEqual(attempt.attempt_state, "response_invalid")
            self.assert_exact_strict_diagnostics(attempt, state="response_invalid")
            assert attempt.terminal_event is not None
            self.assertEqual(
                attempt.terminal_event.payload["terminal_reason"],
                MODEL_RESPONSE_CONTRACT_INVALID_REASON,
            )
            self.assertNotIn(secret_detail, repr(attempt.provider_result))
            self.assertNotIn(
                secret_detail,
                repr(
                    tuple(
                        event.payload
                        for event in child_events(fixture, prepared.request_envelope.invocation_id)
                    )
                ),
            )

    def test_already_invalid_lower_result_is_normalized_before_trace_and_exposure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            secret_detail = "secret-bearing-lower-layer-diagnostic"
            poisoned = replace(
                invocation_queries.handler_missing_result(preparation=prepared.preparation),
                invocation_state="response_invalid",
                invocation_reason=secret_detail,
                request_envelope=prepared.request_envelope,
                response_error=secret_detail,
            )

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                return_value=poisoned,
            ):
                attempt = execute_child(prepared)

            self.assertEqual(attempt.attempt_state, "response_invalid")
            self.assert_exact_strict_diagnostics(attempt, state="response_invalid")
            self.assertNotIn(secret_detail, repr(attempt.provider_result))
            self.assertNotIn(
                secret_detail,
                repr(
                    tuple(
                        event.payload
                        for event in child_events(fixture, prepared.request_envelope.invocation_id)
                    )
                ),
            )

    def test_grant_revocation_after_intent_prevents_started_and_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            child_invocation_id = prepared.request_envelope.invocation_id
            original_append = model_child.append_strict_event

            def append_then_revoke(**kwargs: Any) -> Event:
                event = original_append(**kwargs)
                if kwargs["event_type"] == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE:
                    revoke_model_grant(fixture.app_home)
                return event

            with patch.object(
                model_child,
                "append_strict_event",
                side_effect=append_then_revoke,
            ):
                attempt = execute_child(prepared)

            events = child_events(fixture, child_invocation_id)
            self.assertEqual(attempt.attempt_state, "authority_denied")
            self.assertEqual(attempt.child_model_invocation_id, child_invocation_id)
            self.assertEqual(events, (attempt.intent_event,))
            self.assertEqual(
                tuple(event.event_type for event in events),
                (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
            )
            self.assertEqual(provider_call_count(fixture), 0)
            self.assertIsNone(attempt.started_event)
            self.assertIsNone(attempt.terminal_event)
            self.assertIsNone(attempt.trace_event)
            self.assert_provider_surface_is_sanitized(attempt)

    def test_composed_authority_revalidation_after_intent_prevents_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            child_invocation_id = prepared.request_envelope.invocation_id
            checks = 0

            def deny_composed_authority() -> str:
                nonlocal checks
                checks += 1
                return "authority_denied"

            attempt = execute_strict_model_child(
                prepared=prepared,
                intent_actor_id=AGENT_PROVIDER_PLUGIN_ID,
                intent_payload_factory=intent_payload,
                pre_provider_revalidation=deny_composed_authority,
            )

            self.assertEqual(checks, 1)
            self.assertEqual(attempt.attempt_state, "authority_denied")
            self.assertEqual(
                child_events(fixture, child_invocation_id),
                (attempt.intent_event, attempt.started_event),
            )
            self.assertEqual(provider_call_count(fixture), 0)
            self.assertIsNotNone(attempt.started_event)
            self.assertIsNone(attempt.terminal_event)
            self.assertIsNone(attempt.trace_event)

    def test_handler_disappearance_is_canonical_unavailable_child_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            child_invocation_id = prepared.request_envelope.invocation_id
            missing = invocation_queries.handler_missing_result(
                preparation=prepared.preparation,
            )

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                return_value=missing,
            ):
                attempt = execute_child(prepared)

            events = child_events(fixture, child_invocation_id)
            self.assertEqual(attempt.attempt_state, "unavailable")
            self.assertEqual(attempt.provider_result.invocation_state, "unavailable")
            self.assertEqual(provider_call_count(fixture), 0)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                ),
            )
            self.assertIsNone(attempt.terminal_event)
            self.assertIsNone(attempt.trace_event)
            self.assert_content_free(events)

    def test_model_child_forwards_only_real_output_delta_activity_kind(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            emitted: list[tuple[str, dict[str, str]]] = []

            def emit_delta_then_report_missing(
                prepared_invocation: Any,
                **kwargs: Any,
            ) -> Any:
                kwargs["activity_sink"](
                    "output_text_delta",
                    {"text": "real upstream fragment"},
                )
                return invocation_queries.handler_missing_result(
                    preparation=prepared_invocation.preparation,
                )

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                side_effect=emit_delta_then_report_missing,
            ):
                execute_strict_model_child(
                    prepared=prepared,
                    intent_actor_id=AGENT_PROVIDER_PLUGIN_ID,
                    intent_payload_factory=intent_payload,
                    activity_sink=lambda kind, payload: emitted.append((kind, dict(payload))),
                )

        self.assertEqual(
            emitted,
            [("output_text_delta", {"text": "real upstream fragment"})],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)

            def spoof_agent_summary(_prepared: Any, **kwargs: Any) -> Any:
                kwargs["activity_sink"](
                    "reasoning_summary",
                    {"summary": "model provider tried to spoof the agent"},
                )
                raise AssertionError("the model activity membrane should reject first")

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                side_effect=spoof_agent_summary,
            ):
                attempt = execute_strict_model_child(
                    prepared=prepared,
                    intent_actor_id=AGENT_PROVIDER_PLUGIN_ID,
                    intent_payload_factory=intent_payload,
                    activity_sink=lambda kind, payload: emitted.append((kind, dict(payload))),
                )

        self.assertEqual(attempt.attempt_state, "unavailable")
        self.assertEqual(
            emitted,
            [("output_text_delta", {"text": "real upstream fragment"})],
        )

    def test_returned_outcome_unknown_keeps_only_the_pre_effect_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            prepared = prepare_child(fixture)
            child_invocation_id = prepared.request_envelope.invocation_id
            unknown = replace(
                invocation_queries.handler_missing_result(preparation=prepared.preparation),
                invocation_state="outcome_unknown",
                invocation_reason="provider outcome is unknown.",
                request_envelope=prepared.request_envelope,
            )

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                return_value=unknown,
            ):
                attempt = execute_child(prepared)

            events = child_events(fixture, child_invocation_id)
            self.assertEqual(attempt.attempt_state, "outcome_unknown")
            self.assertEqual(attempt.child_model_invocation_id, child_invocation_id)
            self.assertEqual(events, (attempt.intent_event, attempt.started_event))
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                ),
            )
            self.assertIsNone(attempt.terminal_event)
            self.assertIsNone(attempt.trace_event)
            self.assertEqual(provider_call_count(fixture), 0)
            self.assert_no_later_agent_closure(fixture, child_invocation_id)
            self.assert_content_free(events)

    def test_known_rollback_at_each_stage_stops_without_reinvocation(self) -> None:
        expected = {
            "intent": ("unavailable", (), 0),
            "started": (
                "provenance_invalid",
                (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
                0,
            ),
            "terminal": (
                "provenance_invalid",
                (
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                ),
                1,
            ),
            "trace": (
                "provenance_invalid",
                (
                    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ),
                1,
            ),
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            for stage, (attempt_state, expected_types, expected_calls) in expected.items():
                with self.subTest(stage=stage):
                    prepared = prepare_child(fixture, input_text=f"known-{stage}")
                    child_invocation_id = prepared.request_envelope.invocation_id
                    calls_before = provider_call_count(fixture)

                    with strict_stage_failure(
                        stage,
                        RuntimeError(f"known rollback at {stage}: {PROVIDER_FAILURE_SENTINEL}"),
                    ):
                        attempt = execute_child(prepared)

                    events = child_events(fixture, child_invocation_id)
                    self.assertEqual(attempt.attempt_state, attempt_state)
                    self.assertEqual(attempt.child_model_invocation_id, child_invocation_id)
                    self.assertEqual(
                        tuple(event.event_type for event in events),
                        expected_types,
                    )
                    self.assertEqual(
                        provider_call_count(fixture) - calls_before,
                        expected_calls,
                    )
                    self.assertEqual(known_attempt_facts(attempt), events)
                    self.assertIsNone(attempt.trace_event)
                    self.assertIsNone(attempt.provider_result.response_envelope)
                    self.assertNotIn(PROVIDER_FAILURE_SENTINEL, repr(attempt.provider_result))
                    self.assert_no_later_agent_closure(fixture, child_invocation_id)

    def test_commit_and_rollback_acknowledgement_uncertainty_stop_all_later_work(
        self,
    ) -> None:
        prior_types = {
            "intent": (),
            "started": (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
            "terminal": (
                AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
            ),
            "trace": (
                AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            ),
        }
        target_type = {
            "intent": AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            "started": MODEL_INVOCATION_STARTED_EVENT_TYPE,
            "terminal": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            "trace": CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        }
        expected_calls = {"intent": 0, "started": 0, "terminal": 1, "trace": 1}
        uncertainty_cases = (
            ("commit", TransactionCommitOutcomeUnknownError, True),
            ("rollback", TransactionRollbackOutcomeUnknownError, False),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            for uncertainty, error_type, persist_target in uncertainty_cases:
                for stage in prior_types:
                    with self.subTest(uncertainty=uncertainty, stage=stage):
                        prepared = prepare_child(
                            fixture,
                            input_text=f"unknown-{uncertainty}-{stage}",
                        )
                        child_invocation_id = prepared.request_envelope.invocation_id
                        calls_before = provider_call_count(fixture)
                        error = error_type(
                            f"{uncertainty} acknowledgement unknown at {stage}: "
                            f"{PROVIDER_FAILURE_SENTINEL}"
                        )

                        with strict_stage_failure(
                            stage,
                            error,
                            persist_target=persist_target,
                        ):
                            attempt = execute_child(prepared)

                        expected_types = prior_types[stage]
                        if persist_target:
                            expected_types += (target_type[stage],)
                        events = child_events(fixture, child_invocation_id)
                        self.assertEqual(attempt.attempt_state, "outcome_unknown")
                        self.assertEqual(
                            attempt.child_model_invocation_id,
                            child_invocation_id,
                        )
                        self.assertEqual(
                            tuple(event.event_type for event in events),
                            expected_types,
                        )
                        self.assertEqual(
                            provider_call_count(fixture) - calls_before,
                            expected_calls[stage],
                        )
                        self.assertEqual(
                            tuple(event.event_type for event in known_attempt_facts(attempt)),
                            prior_types[stage],
                        )
                        self.assertIsNone(attempt.trace_event)
                        self.assertEqual(
                            attempt.provider_result.invocation_state,
                            "unavailable",
                        )
                        self.assertIsNone(attempt.provider_result.response_envelope)
                        self.assertIsNone(attempt.provider_result.trace_event_id)
                        self.assertNotIn(
                            PROVIDER_FAILURE_SENTINEL,
                            repr(attempt.provider_result),
                        )
                        self.assert_no_later_agent_closure(fixture, child_invocation_id)

    def test_standalone_model_infer_keeps_best_effort_terminal_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            with patch(
                "branespace.app.services.models.inference.invocation_events."
                "record_model_invocation_terminal_event",
                side_effect=RuntimeError("standalone terminal write failed"),
            ):
                traced = invoke_model_inference_with_trace(
                    home=fixture.app_home,
                    caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("standalone"),
                    provider_id=MODEL_PROVIDER_ID,
                    plugin_source_roots=(fixture.plugin_source_root,),
                )

            invocation = traced.invocation_result
            request = invocation.request_envelope
            assert request is not None
            events = child_events(fixture, request.invocation_id)
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(provider_call_count(fixture), 1)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                ),
            )

    def assert_provider_surface_is_sanitized(self, attempt: Any) -> None:
        provider_result = attempt.provider_result
        self.assertEqual({field.name for field in fields(provider_result)}, PROVIDER_RESULT_FIELDS)
        for host_only_name in (
            "app_home",
            "preparation",
            "request_envelope",
            "child_model_invocation_id",
            "intent_event",
            "started_event",
            "terminal_event",
            "trace_event",
        ):
            self.assertFalse(hasattr(provider_result, host_only_name), host_only_name)
        for sentinel in (PROVIDER_FAILURE_SENTINEL, INVALID_RESPONSE_SENTINEL):
            self.assertNotIn(sentinel, repr(provider_result))

    def assert_exact_strict_diagnostics(
        self,
        attempt: Any,
        *,
        state: str,
        provider_failure_code: str | None = None,
    ) -> None:
        expected = {
            "succeeded": (
                CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                None,
                None,
                None,
            ),
            "provider_failed": (
                CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
                CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
                provider_failure_code or "provider_failed",
                None,
            ),
            "response_invalid": (
                CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
                None,
                None,
                CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
            ),
        }[state]
        provider_result = attempt.provider_result
        self.assertEqual(
            (
                provider_result.invocation_reason,
                provider_result.provider_error_type,
                provider_result.provider_error_reason,
                provider_result.response_error,
            ),
            expected,
        )
        assert attempt.trace_event is not None
        self.assertEqual(
            (
                attempt.trace_event.payload["invocation_reason"],
                attempt.trace_event.payload["provider_error_type"],
                attempt.trace_event.payload["provider_error_reason"],
                attempt.trace_event.payload["response_error"],
            ),
            expected,
        )

    def assert_content_free(self, events: tuple[Event, ...]) -> None:
        durable_text = repr(tuple(event.payload for event in events))
        for sentinel in (
            MODEL_INPUT_SENTINEL,
            MODEL_OUTPUT_SENTINEL,
            PROVIDER_FAILURE_SENTINEL,
            INVALID_RESPONSE_SENTINEL,
        ):
            self.assertNotIn(sentinel, durable_text)
        for event in events:
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])

    def assert_no_later_agent_closure(
        self,
        fixture: StrictLeafFixture,
        child_invocation_id: str,
    ) -> None:
        parent_invocation_id = f"agent-{child_invocation_id}"
        closure_events = event_store.read_events_by_type(
            database_path(fixture.app_home),
            event_types=(AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,),
        )
        self.assertFalse(
            any(
                event.payload.get("agent_run_invocation_id") == parent_invocation_id
                for event in closure_events
            )
        )
        trace_events = event_store.read_events_by_type(
            database_path(fixture.app_home),
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
        )
        self.assertFalse(
            any(
                event.payload.get("invocation_id") == parent_invocation_id
                or event.payload.get("capability_name") == "agent.run"
                for event in trace_events
            )
        )


def strict_leaf_fixture(root: Path, *, mode: str = "success") -> StrictLeafFixture:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    call_log_path = root / "strict-leaf-model-calls.log"
    write_leaf_model_provider(
        plugin_source_root,
        call_log_path=call_log_path,
        mode=mode,
    )
    write_agent_model_caller(plugin_source_root)
    install_enable_activate_plugin(
        app_home,
        MODEL_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        AGENT_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    grant_model_infer(app_home)
    return StrictLeafFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        call_log_path=call_log_path,
    )


def grant_model_infer(app_home: Path) -> None:
    mutate_model_grant(app_home, operation="grant")


def revoke_model_grant(app_home: Path) -> None:
    mutate_model_grant(app_home, operation="revoke")


def mutate_model_grant(app_home: Path, *, operation: str) -> None:
    scope = model_authority_scope()
    with closing(connect_database(database_path(app_home))) as connection:
        service = ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=event_store.SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        if operation == "grant":
            service.grant(
                caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id="test-user",
            )
            return
        if operation == "revoke":
            service.revoke(
                caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id="test-user",
            )
            return
    raise ValueError(f"unsupported grant mutation: {operation}")


def prepare_child(fixture: StrictLeafFixture, *, input_text: str = MODEL_INPUT_SENTINEL):
    prepared = prepare_model_inference_provider_invocation(
        home=fixture.app_home,
        caller_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request(input_text),
        provider_id=MODEL_PROVIDER_ID,
        plugin_source_roots=(fixture.plugin_source_root,),
    )
    if prepared.preparation.preparation_state != "ready":
        raise AssertionError(prepared.preparation.preparation_reason)
    if prepared.request_envelope is None:
        raise AssertionError("strict child preparation did not allocate an invocation id")
    return prepared


def execute_child(prepared: Any):
    return execute_strict_model_child(
        prepared=prepared,
        intent_actor_id=AGENT_PROVIDER_PLUGIN_ID,
        intent_payload_factory=intent_payload,
    )


def intent_payload(child_invocation_id: str):
    return agent_run_model_inference_intent_payload(
        agent_run_invocation_id=f"agent-{child_invocation_id}",
        child_model_invocation_id=child_invocation_id,
        job_id=f"job-{child_invocation_id}",
        run_id=f"run-{child_invocation_id}",
        move_id=f"move-{child_invocation_id}",
        caller_plugin_id=ORIGINAL_CALLER_PLUGIN_ID,
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PROVIDER_PLUGIN_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        selected_model_id=MODEL_ID,
        binding_digest=BINDING_DIGEST,
        agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
        model_authority_scope_digest=model_authority_scope().digest,
    )


def child_events(
    fixture: StrictLeafFixture,
    child_invocation_id: str,
) -> tuple[Event, ...]:
    events = event_store.read_events_by_type(
        database_path(fixture.app_home),
        event_types=STRICT_CHILD_EVENT_TYPES,
    )
    return tuple(
        event
        for event in events
        if event.payload.get("child_model_invocation_id") == child_invocation_id
        or event.payload.get("invocation_id") == child_invocation_id
    )


def provider_call_count(fixture: StrictLeafFixture) -> int:
    if not fixture.call_log_path.exists():
        return 0
    return len(fixture.call_log_path.read_text(encoding="utf-8").splitlines())


def known_attempt_facts(attempt: Any) -> tuple[Event, ...]:
    return tuple(
        event
        for event in (
            attempt.intent_event,
            attempt.started_event,
            attempt.terminal_event,
            attempt.trace_event,
        )
        if event is not None
    )


@contextmanager
def strict_stage_failure(
    stage: str,
    error: BaseException,
    *,
    persist_target: bool = False,
) -> Iterator[None]:
    original_append = model_child.append_strict_event
    original_started = model_child.append_model_started_event
    original_terminal = model_child.append_model_terminal_event

    def fail_selected_event(**kwargs: Any) -> Event:
        target_type = {
            "intent": AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            "trace": CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        }[stage]
        if kwargs["event_type"] != target_type:
            return original_append(**kwargs)
        if persist_target:
            original_append(**kwargs)
        raise error

    def fail_started(**kwargs: Any) -> Event:
        if persist_target:
            original_started(**kwargs)
        raise error

    def fail_terminal(**kwargs: Any) -> Event:
        if persist_target:
            original_terminal(**kwargs)
        raise error

    if stage in {"intent", "trace"}:
        with patch.object(
            model_child,
            "append_strict_event",
            side_effect=fail_selected_event,
        ):
            yield
        return
    if stage == "started":
        with patch.object(
            model_child,
            "append_model_started_event",
            side_effect=fail_started,
        ):
            yield
        return
    if stage == "terminal":
        with patch.object(
            model_child,
            "append_model_terminal_event",
            side_effect=fail_terminal,
        ):
            yield
        return
    raise ValueError(f"unsupported strict child stage: {stage}")


if __name__ == "__main__":
    unittest.main()
