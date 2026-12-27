"""Canonical lifecycle phases on real sessions; no provider execution is claimed."""

import os
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core.bindings import prepare_agent_run_binding
from branespace.app.services.agents.runs.core.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agents.runs.core.lifecycle import (
    AgentRunLifecycleAllocation,
    initialize_agent_run_lifecycle_in_current_transaction,
)
from branespace.app.services.agents.runs.core.model_child import (
    append_model_intent_in_current_transaction,
    append_model_start_in_current_transaction,
    append_model_started_in_current_transaction,
    append_model_terminal_and_trace_in_current_transaction,
    bound_provider_result,
)
from branespace.app.services.agents.runs.core.terminal_values import _StructuralAgentFactInvalid
from branespace.app.services.agents.runs.core.terminalization import (
    AgentRunTerminalWriteProgress,
    append_outer_trace,
    read_agent_run_facts_in_snapshot,
    write_failure_terminal_variant_in_current_transaction,
    write_success_terminal_in_current_transaction,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.inference.invocation_events import ModelInvocationEventContext
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_job_metadata_payload_for_initiator,
    agent_run_model_inference_intent_payload_for_initiator,
    agent_run_move_metadata_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_outcomes import AgentRunTerminalWriteStage
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.managed_execution import ManagedAgentRunOrigin
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.support.agents.runs.bindings import prepared_binding, runtime_snapshot
from tests.support.substrate.home import sqlite_schema_home


def identifier():
    return str(uuid.uuid4())


def origin():
    return ManagedAgentRunOrigin(
        identifier(),
        identifier(),
        1,
        "work",
        identifier(),
        identifier(),
        identifier(),
        identifier(),
        identifier(),
        identifier(),
        identifier(),
    )


def child_context(facts):
    authority = facts.model_authority_scope
    return ModelInvocationEventContext(
        invocation_id=identifier(),
        command_name="kernel.capability_invocations.invoke",
        command_origin=facts.initiator.command_origin,
        caller_plugin_id=facts.agent_provider_plugin_id,
        capability_name="model.infer",
        selected_provider_id=facts.model_provider_id,
        selected_provider_plugin_id=facts.model_provider_plugin_id,
        selected_model_id=facts.selected_model_id,
        request_schema_id=MODEL_INFER_REQUEST_SCHEMA_ID,
        provider_class=authority.payload["provider"]["provider_class"],
        data_egress_class=authority.payload["data_egress"]["class"],
        connection_type_id=authority.payload["connection"]["connection_type_id"],
        authority_scope_schema_id=authority.schema_id,
        authority_scope_digest=authority.digest,
    )


def child_result(context):
    """Typed synthetic node evidence, not a claim of provider execution."""
    request = CapabilityInvocationRequestEnvelope(
        invocation_id=context.invocation_id,
        command_name=context.command_name,
        command_origin=context.command_origin,
        caller_plugin_id=context.caller_plugin_id,
        capability_name="model.infer",
        requested_provider_id=context.selected_provider_id,
        selected_provider_id=context.selected_provider_id,
        selected_provider_plugin_id=context.selected_provider_plugin_id,
        selected_capability_name="model.infer",
        selected_risk_class="high",
        payload={
            "schema_version": 1,
            "input": [{"type": "text", "text": "private input"}],
            "model": {"requested_model_id": context.selected_model_id},
        },
    )
    response = CapabilityInvocationResponseEnvelope(
        invocation_id=context.invocation_id,
        provider_id=context.selected_provider_id,
        provider_plugin_id=context.selected_provider_plugin_id,
        capability_name="model.infer",
        data={"schema_version": 1, "output": [{"type": "text", "text": "private output"}]},
    )
    return CapabilityProviderInvocationResult(
        app_home=None,
        command_name=context.command_name,
        command_origin=context.command_origin,
        command_allowed=True,
        command_reason="allowed",
        caller_plugin_id=context.caller_plugin_id,
        capability_name="model.infer",
        requested_provider_id=context.selected_provider_id,
        invocation_state="succeeded",
        invocation_reason="completed",
        preparation=None,
        request_envelope=request,
        response_envelope=response,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def child_intent(facts, lifecycle, operation_id, context):
    return agent_run_model_inference_intent_payload_for_initiator(
        agent_run_invocation_id=operation_id,
        child_model_invocation_id=context.invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        initiator=facts.initiator,
        agent_provider_id=facts.agent_provider_id,
        agent_provider_plugin_id=facts.agent_provider_plugin_id,
        model_provider_id=facts.model_provider_id,
        model_provider_plugin_id=facts.model_provider_plugin_id,
        selected_model_id=facts.selected_model_id,
        binding_digest=facts.binding.digest,
        agent_authority_scope_digest=facts.authority_scope.digest,
        model_authority_scope_digest=facts.model_authority_scope.digest,
        execution_profile=facts.execution_profile,
        request_schema_id=context.request_schema_id,
    )


def completed_child(session, scope, facts, lifecycle, operation_id):
    context = child_context(facts)
    intent = append_model_intent_in_current_transaction(
        session=session,
        scope=scope,
        context=context,
        intent_payload=child_intent(facts, lifecycle, operation_id, context),
    )
    started = append_model_started_in_current_transaction(
        session=session,
        scope=scope,
        context=context,
    )
    normalized, terminal, trace = append_model_terminal_and_trace_in_current_transaction(
        session=session,
        scope=scope,
        context=context,
        result=child_result(context),
    )
    return AgentRunBoundModelAttemptResult(
        attempt_state="succeeded",
        provider_result=bound_provider_result(normalized, trace=trace),
        child_model_invocation_id=context.invocation_id,
        intent_event=intent,
        started_event=started,
        terminal_event=terminal,
        trace_event=trace,
    )


class LifecycleStorageContract:
    def initialize(self, session, scope, *, facts=None, operation_id=None, allocation=None):
        facts = self.facts if facts is None else facts
        operation_id = self.operation_id if operation_id is None else operation_id
        return initialize_agent_run_lifecycle_in_current_transaction(
            session=session,
            scope=scope,
            allocation=allocation,
            job_payload=agent_run_job_metadata_payload_for_initiator(
                agent_run_invocation_id=operation_id,
                initiator=facts.initiator,
                agent_provider_id=facts.agent_provider_id,
                agent_provider_plugin_id=facts.agent_provider_plugin_id,
                binding_digest=facts.binding.digest,
                agent_authority_scope_digest=facts.authority_scope.digest,
                execution_profile=facts.execution_profile,
            ),
            move_payload=agent_run_move_metadata_payload(
                agent_run_invocation_id=operation_id,
                agent_provider_id=facts.agent_provider_id,
                agent_provider_plugin_id=facts.agent_provider_plugin_id,
                model_provider_id=facts.model_provider_id,
                model_provider_plugin_id=facts.model_provider_plugin_id,
                selected_model_id=facts.selected_model_id,
                binding_digest=facts.binding.digest,
                model_authority_scope_digest=facts.model_authority_scope.digest,
                execution_profile=facts.execution_profile,
            ),
        )

    def test_outer_trace_helper_rejects_inactive_caller_scope(self):
        before = self.session.events.list_events()
        with self.session.transactions.transaction() as scope:
            pass
        with self.assertRaises(TransactionScopeError):
            append_outer_trace(
                events=self.session.events,
                transactions=self.session.transactions,
                scope=scope,
                prepared=self.facts,
                agent_run_invocation_id=self.operation_id,
                invocation_state="succeeded",
                invocation_reason="agent_run_completed",
            )
        self.assertEqual(self.session.events.list_events(), before)

    def test_caller_commits_success_and_coherent_readback(self):
        with self.session.transactions.transaction() as scope:
            lifecycle = self.initialize(self.session, scope)
            attempt = completed_child(self.session, scope, self.facts, lifecycle, self.operation_id)
        with self.session.transactions.transaction() as scope:
            trace = write_success_terminal_in_current_transaction(
                session=self.session,
                scope=scope,
                prepared=self.facts,
                lifecycle=lifecycle,
                agent_run_invocation_id=self.operation_id,
                attempt=attempt,
            )
            with self.open_session() as other:
                self.assertEqual(other.runtime.get_move(lifecycle.move_id).state, MoveState.RUNNING)
        result = read_agent_run_facts_in_snapshot(session=self.session, job_id=lifecycle.job_id)
        self.assertEqual(result.validation_state, "completed", result.errors)
        self.assertEqual(result.outer_trace_event.id, trace.id)

    def test_caller_rollback_removes_initialized_lifecycle_and_other_facts(self):
        allocation = AgentRunLifecycleAllocation()
        with self.assertRaises(LookupError), self.session.transactions.transaction() as scope:
            lifecycle = self.initialize(self.session, scope, allocation=allocation)
            self.session.events.append(
                event_type="test.other", source="test", actor_id=None, payload={}
            )
            raise LookupError("injected")
        self.session.transactions.require_rolled_back(scope)
        self.assertEqual(allocation.lifecycle, lifecycle)
        self.assertEqual(self.session.runtime.list_jobs(), ())
        self.assertEqual(self.session.events.list_events(), self.initial_events)

    def test_terminal_phase_failure_requires_caller_rollback_and_preserves_progress(self):
        with self.session.transactions.transaction() as scope:
            lifecycle = self.initialize(self.session, scope)
            attempt = completed_child(self.session, scope, self.facts, lifecycle, self.operation_id)
        before = self.session.events.list_events()
        progress = AgentRunTerminalWriteProgress()
        with (
            self.assertRaises(LookupError),
            self.session.transactions.transaction() as scope,
            patch.object(
                self.session.runtime, "update_run_state", side_effect=LookupError("injected")
            ),
        ):
            write_success_terminal_in_current_transaction(
                session=self.session,
                scope=scope,
                prepared=self.facts,
                lifecycle=lifecycle,
                agent_run_invocation_id=self.operation_id,
                attempt=attempt,
                progress=progress,
            )
        self.session.transactions.require_rolled_back(scope)
        self.assertEqual(progress.stage, AgentRunTerminalWriteStage.TERMINALIZATION)
        self.assertEqual(self.session.events.list_events(), before)
        self.assertEqual(self.session.runtime.get_move(lifecycle.move_id).state, MoveState.RUNNING)

    def test_managed_failure_closure_matches_exact_canonical_parent(self):
        managed_origin = origin()
        managed = replace(
            self.facts, initiator=AgentRunInitiator.for_managed_origin(managed_origin)
        )
        operation_id = managed_origin.operation_id
        with self.session.transactions.transaction() as scope:
            lifecycle = self.initialize(
                self.session, scope, facts=managed, operation_id=operation_id
            )
        different_model = prepare_agent_run_binding(
            runtime_snapshot=runtime_snapshot(),
            caller_plugin_id=self.facts.caller_plugin_id,
            agent_provider_id=self.facts.agent_provider_id,
            model_provider_id=self.facts.model_provider_id,
            model_id="another-model",
        ).facts
        invalid_facts = [replace(different_model, initiator=managed.initiator)]
        for field in ("operation_id", "principal_id", "node_id", "attempt_id"):
            invalid_facts.append(
                replace(
                    managed,
                    initiator=AgentRunInitiator.for_managed_origin(
                        replace(managed_origin, **{field: identifier()})
                    ),
                )
            )
        before = self.session.events.list_events()
        for invalid in invalid_facts:
            with (
                self.assertRaises(_StructuralAgentFactInvalid),
                self.session.transactions.transaction() as scope,
            ):
                write_failure_terminal_variant_in_current_transaction(
                    session=self.session,
                    scope=scope,
                    prepared=invalid,
                    lifecycle=lifecycle,
                    agent_run_invocation_id=operation_id,
                    failure_reason="agent_authority_denied",
                    attempt=None,
                    include_relation=False,
                    include_trace=True,
                )
        self.assertEqual(self.session.events.list_events(), before)
        with self.session.transactions.transaction() as scope:
            write_failure_terminal_variant_in_current_transaction(
                session=self.session,
                scope=scope,
                prepared=managed,
                lifecycle=lifecycle,
                agent_run_invocation_id=operation_id,
                failure_reason="agent_authority_denied",
                attempt=None,
                include_relation=False,
                include_trace=True,
            )
        result = read_agent_run_facts_in_snapshot(session=self.session, job_id=lifecycle.job_id)
        self.assertEqual(result.validation_state, "failed", result.errors)
        self.assertEqual(result.job.payload["initiator"], managed.initiator.payload)

    def test_model_child_result_identity_and_unknown_reject_before_writes(self):
        context = child_context(self.facts)
        result = child_result(context)
        bad = [
            replace(result, invocation_state="outcome_unknown"),
            replace(result, command_origin="other"),
            replace(result, command_allowed=False),
        ]
        for field in (
            "invocation_id",
            "selected_provider_id",
            "selected_provider_plugin_id",
            "selected_capability_name",
            "selected_risk_class",
            "caller_plugin_id",
        ):
            bad.append(
                replace(
                    result, request_envelope=replace(result.request_envelope, **{field: "other"})
                )
            )
        for field in ("invocation_id", "provider_id", "provider_plugin_id", "capability_name"):
            bad.append(
                replace(
                    result, response_envelope=replace(result.response_envelope, **{field: "other"})
                )
            )
        bad.append(
            replace(
                result,
                requested_provider_id=None,
                request_envelope=replace(result.request_envelope, requested_provider_id=None),
            )
        )
        for invalid in bad:
            with (
                self.subTest(invalid=invalid.invocation_state),
                self.assertRaises(ValueError),
                self.session.transactions.transaction() as scope,
            ):
                append_model_terminal_and_trace_in_current_transaction(
                    session=self.session,
                    scope=scope,
                    context=context,
                    result=invalid,
                )
        with self.assertRaises(ValueError), self.session.transactions.transaction() as scope:
            append_model_started_in_current_transaction(
                session=self.session,
                scope=scope,
                context=replace(context, authority_scope_digest="sha256:" + "0" * 64),
            )
        self.assertEqual(self.session.events.list_events(), self.initial_events)

    def test_model_child_terminal_and_trace_are_atomic_and_sanitize_invalid_body(self):
        context = child_context(self.facts)
        with self.session.transactions.transaction() as scope:
            started = append_model_started_in_current_transaction(
                session=self.session,
                scope=scope,
                context=context,
            )
        result = child_result(context)
        invalid = replace(
            result,
            response_envelope=replace(
                result.response_envelope, data={"schema_version": 99, "private": "do not persist"}
            ),
        )
        append = self.session.events.append

        def fail_trace(**kwargs):
            if kwargs["event_type"] == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
                raise LookupError("injected trace failure")
            return append(**kwargs)

        with (
            self.assertRaises(LookupError),
            self.session.transactions.transaction() as scope,
            patch.object(self.session.events, "append", side_effect=fail_trace),
        ):
            append_model_terminal_and_trace_in_current_transaction(
                session=self.session,
                scope=scope,
                context=context,
                result=invalid,
            )
        self.session.transactions.require_rolled_back(scope)
        self.assertEqual(self.session.events.list_events(), self.initial_events + (started,))
        with self.session.transactions.transaction() as scope:
            normalized, terminal, trace = append_model_terminal_and_trace_in_current_transaction(
                session=self.session,
                scope=scope,
                context=context,
                result=invalid,
            )
            with self.open_session() as other:
                self.assertEqual(other.events.list_events(), self.initial_events + (started,))
        self.assertEqual(normalized.invocation_state, "response_invalid")
        self.assertIsNone(normalized.response_envelope)
        self.assertEqual(terminal.payload["terminal_state"], "response_invalid")
        self.assertEqual(trace.payload["invocation_state"], "response_invalid")
        self.assertNotIn("do not persist", repr(self.session.events.list_events()))

    def test_model_child_intent_and_event_participants_match_exact_context(self):
        with self.session.transactions.transaction() as scope:
            lifecycle = self.initialize(self.session, scope)
        before = self.session.events.list_events()
        context = child_context(self.facts)
        intent = child_intent(self.facts, lifecycle, self.operation_id, context)
        with self.assertRaises(ValueError), self.session.transactions.transaction() as scope:
            append_model_intent_in_current_transaction(
                session=self.session,
                scope=scope,
                context=replace(context, invocation_id=identifier()),
                intent_payload=intent,
            )
        with self.open_session() as other, self.session.transactions.transaction() as scope:
            with self.assertRaises(TransactionScopeError):
                append_model_started_in_current_transaction(
                    session=other, scope=scope, context=context
                )
            original = self.session.events
            self.session.events = other.events
            try:
                with self.assertRaises(TransactionScopeError):
                    append_model_terminal_and_trace_in_current_transaction(
                        session=self.session,
                        scope=scope,
                        context=context,
                        result=child_result(context),
                    )
            finally:
                self.session.events = original
        self.assertEqual(self.session.events.list_events(), before)

    def test_model_start_pair_is_ordered_and_rolls_back_together(self):
        with self.session.transactions.transaction() as scope:
            lifecycle = self.initialize(self.session, scope)
        before = self.session.events.list_events()
        context = child_context(self.facts)
        intent = child_intent(self.facts, lifecycle, self.operation_id, context)

        def start(scope, child):
            return append_model_start_in_current_transaction(
                session=self.session,
                scope=scope,
                context=child,
                intent_payload=intent,
            )

        with self.assertRaises(ValueError), self.session.transactions.transaction() as scope:
            start(scope, replace(context, invocation_id=identifier()))
        with (
            self.assertRaisesRegex(RuntimeError, "abort start"),
            self.session.transactions.transaction() as scope,
        ):
            start(scope, context)
            raise RuntimeError("abort start")
        self.assertEqual(self.session.events.list_events(), before)
        with self.session.transactions.transaction() as scope:
            accepted, started = start(scope, context)
        self.assertEqual(accepted.payload["child_model_invocation_id"], context.invocation_id)
        self.assertEqual(started.payload["invocation_id"], context.invocation_id)
        self.assertLess(accepted.sequence, started.sequence)
        self.assertEqual(self.session.events.get_event(accepted.id), accepted)
        self.assertEqual(self.session.events.get_event(started.id), started)

    def test_foreign_runtime_and_scope_reject_before_facts(self):
        with self.open_session() as other:
            with self.session.transactions.transaction() as scope:
                with self.assertRaises(TransactionScopeError):
                    self.initialize(other, scope)
                original = self.session.runtime
                self.session.runtime = other.runtime
                try:
                    with self.assertRaises(TransactionScopeError):
                        self.initialize(self.session, scope)
                finally:
                    self.session.runtime = original
            self.session.runtime = other.runtime
            try:
                with self.assertRaises(TransactionScopeError):
                    read_agent_run_facts_in_snapshot(session=self.session, job_id=identifier())
            finally:
                self.session.runtime = original
        self.assertEqual(self.session.events.list_events(), self.initial_events)


class SQLiteLifecycleStorageTests(LifecycleStorageContract, unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = database_path(sqlite_schema_home(root, directory="."))
        self.session = self.enterContext(self.open_session())
        self.facts, self.operation_id = prepared_binding().facts, identifier()
        self.initial_events = self.session.events.list_events()

    @contextmanager
    def open_session(self):
        with closing(connect_database(self.path)) as connection:
            yield SQLiteConversationSession(connection)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLLifecycleStorageTests(LifecycleStorageContract, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_run_phases_" + uuid.uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.provider = PostgreSQLConversationProofProvider(
            destination, initialize_conversation_proof(destination)
        )
        self.session = self.enterContext(self.open_session())
        self.facts, self.operation_id = prepared_binding().facts, identifier()
        self.initial_events = self.session.events.list_events()

    def open_session(self):
        return self.provider.session()
