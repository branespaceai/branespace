from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core import terminal_facts as agent_run_terminal_facts
from branespace.app.services.agents.runs.core import (
    terminalization as agent_run_terminalization,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
)
from branespace.app.services.agents.runs.core.lifecycle import (
    AgentRunLifecycle,
    initialize_memory_aware_agent_run_lifecycle,
)
from branespace.app.services.agents.runs.core.model_child import incomplete_attempt
from branespace.app.services.models.inference.dtos import (
    BoundModelInferenceInvocationResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    agent_run_memory_aware_model_inference_intent_payload,
    agent_run_memory_selection_recorded_payload,
    parse_agent_run_memory_aware_failure_closure_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_outcomes import (
    select_agent_run_memory_aware_failure_reason,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
)
from branespace.kernel.services.agent_runs.facts import (
    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
)
from tests.support.agents.runs.bindings import _profile, prepared_binding
from tests.support.plugins.lifecycle import (
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)


class MemoryAwareAgentTerminalizationTests(unittest.TestCase):
    def test_incomplete_model_only_success_attempt_precedes_home_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_home = Path(tmpdir) / "missing"

            terminal = agent_run_terminalization.write_success_terminal(
                app_home=missing_home,
                prepared=prepared_binding(),
                lifecycle=AgentRunLifecycle(
                    job_id="job-1",
                    run_id="run-1",
                    move_id="move-1",
                ),
                agent_run_invocation_id="invocation-1",
                attempt=incomplete_attempt("unavailable"),
            )

            self.assertEqual(
                (terminal.state, terminal.reason),
                ("failed", "bound_model_provenance_invalid"),
            )
            self.assertFalse(missing_home.exists())

    def test_model_only_success_preserves_public_fact_eligibility_seam(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="success")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = agent_run_terminal_facts.require_closure_eligible_running_facts

            with patch.object(
                agent_run_terminal_facts,
                "require_closure_eligible_running_facts",
                wraps=original,
            ) as seam:
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertEqual(seam.call_count, 1)

    def test_model_only_failure_variant_preserves_public_fact_eligibility_seam(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            write_fixture_plugins(source_root, behavior="invalid_result")
            app_home = initialized_home(root)
            activate_fixture_plugins(app_home, source_root)
            grant_fixture_authority(app_home, source_root)
            original = agent_run_terminal_facts.require_closure_eligible_running_facts

            with patch.object(
                agent_run_terminal_facts,
                "require_closure_eligible_running_facts",
                wraps=original,
            ) as seam:
                result = invoke_fixture(app_home, source_root)

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "agent_provider_result_invalid")
            self.assertEqual(seam.call_count, 1)

    def test_memory_profile_keeps_full_eligibility_off_the_model_only_seam(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            selection = fixture.append_selection()
            attempt = fixture.append_successful_model_chain(memory_selection_event_id=selection.id)

            with patch.object(
                agent_run_terminal_facts,
                "require_closure_eligible_running_facts",
                side_effect=AssertionError("model-only seam must not classify Memory facts"),
            ) as seam:
                terminal = agent_run_terminalization._write_memory_aware_success_terminal(
                    app_home=fixture.app_home,
                    initiator=fixture.initiator,
                    binding=fixture.binding,
                    authority_scope=fixture.authority_scope,
                    lifecycle=fixture.lifecycle,
                    agent_run_invocation_id=fixture.invocation_id,
                    attempt=attempt,
                )

            self.assertEqual(terminal.state, "succeeded", terminal)
            seam.assert_not_called()

    def test_success_commits_relation_trace_and_completed_readback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            selection = fixture.append_selection()
            attempt = fixture.append_successful_model_chain(memory_selection_event_id=selection.id)

            terminal = agent_run_terminalization._write_memory_aware_success_terminal(
                app_home=fixture.app_home,
                initiator=fixture.initiator,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                lifecycle=fixture.lifecycle,
                agent_run_invocation_id=fixture.invocation_id,
                attempt=attempt,
            )

            self.assertEqual(terminal.state, "succeeded", terminal)
            facts = fixture.read_facts()
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertIsNotNone(facts.memory_selection_event)
            self.assertIsNotNone(facts.relation)
            self.assertIsNotNone(facts.outer_trace_event)
            self.assertIsNone(facts.failure_closure_event)

    def test_selection_only_failure_uses_memory_closure_and_canonical_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            fixture.append_selection()

            terminal = fixture.write_failure(
                failure_reason="bound_model_not_attempted",
                attempt=None,
            )

            self.assertEqual(
                (terminal.state, terminal.reason),
                ("failed", "bound_model_not_attempted"),
            )
            facts = fixture.read_facts()
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            assert facts.failure_closure_event is not None
            closure = parse_agent_run_memory_aware_failure_closure_payload(
                facts.failure_closure_event.payload
            )
            self.assertIs(closure["memory_selection_recorded"], True)
            self.assertIs(closure["model_intent_recorded"], False)
            self.assertIs(closure["model_relation_recorded"], False)

    def test_preselection_failure_records_no_selection_or_model_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir), recall_required=(True,))

            terminal = fixture.write_failure(
                failure_reason="memory_recall_unavailable",
                attempt=None,
            )

            self.assertEqual(
                (terminal.state, terminal.reason),
                ("failed", "memory_recall_unavailable"),
            )
            facts = fixture.read_facts()
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            assert facts.failure_closure_event is not None
            closure = parse_agent_run_memory_aware_failure_closure_payload(
                facts.failure_closure_event.payload
            )
            self.assertIs(closure["memory_selection_recorded"], False)
            self.assertIs(closure["model_intent_recorded"], False)
            self.assertIs(closure["model_relation_recorded"], False)

    def test_post_model_failure_commits_preferred_relation_and_all_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            selection = fixture.append_selection()
            attempt = fixture.append_successful_model_chain(memory_selection_event_id=selection.id)

            terminal = fixture.write_failure(
                failure_reason="agent_provider_result_invalid",
                attempt=attempt,
            )

            self.assertEqual(
                (terminal.state, terminal.reason),
                ("failed", "agent_provider_result_invalid"),
            )
            facts = fixture.read_facts()
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertIsNotNone(facts.relation)
            assert facts.failure_closure_event is not None
            closure = parse_agent_run_memory_aware_failure_closure_payload(
                facts.failure_closure_event.payload
            )
            self.assertIs(closure["memory_selection_recorded"], True)
            self.assertIs(closure["model_intent_recorded"], True)
            self.assertIs(closure["model_relation_recorded"], True)
            self.assertIs(closure["outer_trace_recorded"], True)

    def test_invalid_selection_rolls_back_success_then_closes_without_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            fixture.append_selection()
            attempt = fixture.append_successful_model_chain(
                memory_selection_event_id=str(uuid.uuid4())
            )
            before = fixture.durable_counts()

            success = agent_run_terminalization._write_memory_aware_success_terminal(
                app_home=fixture.app_home,
                initiator=fixture.initiator,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                lifecycle=fixture.lifecycle,
                agent_run_invocation_id=fixture.invocation_id,
                attempt=attempt,
            )

            self.assertEqual(
                (success.state, success.reason),
                ("failed", MEMORY_SELECTION_PROVENANCE_INVALID_REASON),
            )
            self.assertEqual(fixture.durable_counts(), before)

            failure = fixture.write_failure(
                failure_reason="agent_provider_failed",
                attempt=attempt,
            )

            self.assertEqual(
                (failure.state, failure.reason),
                ("failed", MEMORY_SELECTION_PROVENANCE_INVALID_REASON),
            )
            facts = fixture.read_facts()
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertIsNone(facts.relation)
            assert facts.failure_closure_event is not None
            closure = parse_agent_run_memory_aware_failure_closure_payload(
                facts.failure_closure_event.payload
            )
            self.assertIs(closure["memory_selection_recorded"], True)
            self.assertIs(closure["model_intent_recorded"], False)
            self.assertIs(closure["model_relation_recorded"], False)

    def test_duplicate_selection_precedes_an_incomplete_child_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            selection = fixture.append_selection()
            fixture.append_event(
                event_type=selection.event_type,
                actor_id=selection.actor_id,
                source=selection.source,
                payload=selection.payload,
            )
            before = fixture.durable_counts()

            terminal = agent_run_terminalization._write_memory_aware_success_terminal(
                app_home=fixture.app_home,
                initiator=fixture.initiator,
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                lifecycle=fixture.lifecycle,
                agent_run_invocation_id=fixture.invocation_id,
                attempt=incomplete_attempt("unavailable"),
            )

            self.assertEqual(
                (terminal.state, terminal.reason),
                ("failed", MEMORY_SELECTION_PROVENANCE_INVALID_REASON),
            )
            self.assertEqual(fixture.durable_counts(), before)

    def test_failure_readback_uncertainty_is_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            fixture.append_selection()
            original = agent_run_terminalization.read_agent_run_facts

            with patch.object(
                agent_run_terminalization,
                "read_agent_run_facts",
                side_effect=RuntimeError("fault-injected readback failure"),
            ):
                terminal = fixture.write_failure(
                    failure_reason="bound_model_not_attempted",
                    attempt=None,
                )

            self.assertEqual(terminal.state, "outcome_unknown")
            facts = original(
                app_home=fixture.app_home,
                job_id=fixture.lifecycle.job_id,
            )
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertEqual(facts.reason_code, "bound_model_not_attempted")

    def test_foreign_terminalization_identity_rolls_back_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            fixture.append_selection()
            before = fixture.durable_counts()

            terminal = agent_run_terminalization._write_memory_aware_failure_terminal(
                app_home=fixture.app_home,
                initiator=AgentRunInitiator.for_plugin("ai.example.foreign"),
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                lifecycle=fixture.lifecycle,
                agent_run_invocation_id=fixture.invocation_id,
                failure_reason="bound_model_not_attempted",
                attempt=None,
            )

            self.assertEqual(terminal.state, "structural_invalid")
            self.assertEqual(fixture.durable_counts(), before)

    def test_foreign_success_identity_precedes_an_incomplete_child_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir))
            fixture.append_selection()
            before = fixture.durable_counts()

            terminal = agent_run_terminalization._write_memory_aware_success_terminal(
                app_home=fixture.app_home,
                initiator=AgentRunInitiator.for_plugin("ai.example.foreign"),
                binding=fixture.binding,
                authority_scope=fixture.authority_scope,
                lifecycle=fixture.lifecycle,
                agent_run_invocation_id=fixture.invocation_id,
                attempt=incomplete_attempt("unavailable"),
            )

            self.assertEqual(terminal.state, "structural_invalid")
            self.assertEqual(fixture.durable_counts(), before)

    def test_local_operator_terminal_trace_preserves_exact_initiator(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _TerminalFixture.build(Path(tmpdir), local_operator=True)
            fixture.append_selection()

            terminal = fixture.write_failure(
                failure_reason="bound_model_not_attempted",
                attempt=None,
            )

            self.assertEqual(terminal.state, "failed", terminal)
            facts = fixture.read_facts()
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            assert facts.outer_trace_event is not None
            self.assertEqual(
                facts.outer_trace_event.payload["initiator"],
                fixture.initiator.payload,
            )

    def test_memory_precedence_selector_is_closed_and_deterministic(self) -> None:
        self.assertEqual(
            select_agent_run_memory_aware_failure_reason(
                {
                    "agent_provider_failed",
                    MEMORY_SELECTION_PROVENANCE_INVALID_REASON,
                    "memory_recall_failed",
                }
            ),
            "memory_recall_failed",
        )


@dataclass(frozen=True, slots=True)
class _TerminalFixture:
    app_home: Path
    invocation_id: str
    initiator: AgentRunInitiator
    binding: AgentRunMemoryAwareBinding
    authority_scope: AgentRunMemoryAwareAuthorityScope
    lifecycle: AgentRunLifecycle

    @classmethod
    def build(
        cls,
        root: Path,
        *,
        recall_required: tuple[bool, ...] = (),
        local_operator: bool = False,
    ) -> _TerminalFixture:
        app_home = ensure_home(root / ".branespace")
        initialize_database(app_home)
        invocation_id = str(uuid.uuid4())
        initiator = (
            AgentRunInitiator.for_local_operator(command_origin=AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN)
            if local_operator
            else AgentRunInitiator.for_plugin("ai.example.caller")
        )
        binding, authority_scope = _profile(recall_required=recall_required)
        initialized = initialize_memory_aware_agent_run_lifecycle(
            app_home=app_home,
            agent_run_invocation_id=invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
        )
        if initialized.state != "initialized" or initialized.lifecycle is None:
            raise AssertionError(initialized)
        return cls(
            app_home=app_home,
            invocation_id=invocation_id,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            lifecycle=initialized.lifecycle,
        )

    def append_selection(self):
        return self.append_event(
            event_type=AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
            actor_id=self.agent_plugin_id,
            source=AGENT_RUN_EVENT_SOURCE,
            payload=agent_run_memory_selection_recorded_payload(
                agent_run_invocation_id=self.invocation_id,
                job_id=self.lifecycle.job_id,
                run_id=self.lifecycle.run_id,
                move_id=self.lifecycle.move_id,
                binding=self.binding,
                authority_scope=self.authority_scope,
                recall_attempted=False,
                base_block_count=1,
                selected_base_block_count=1,
                memory_recall_slots=(),
            ),
        )

    def append_successful_model_chain(
        self,
        *,
        memory_selection_event_id: str,
    ) -> AgentRunBoundModelAttemptResult:
        child_id = str(uuid.uuid4())
        model = self.binding.payload["model_provider"]
        with closing(connect_database(database_path(self.app_home))) as connection:
            events = SQLiteEventStore(connection)
            intent = events.append(
                event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                actor_id=self.agent_plugin_id,
                source=AGENT_RUN_EVENT_SOURCE,
                payload=agent_run_memory_aware_model_inference_intent_payload(
                    agent_run_invocation_id=self.invocation_id,
                    child_model_invocation_id=child_id,
                    job_id=self.lifecycle.job_id,
                    run_id=self.lifecycle.run_id,
                    move_id=self.lifecycle.move_id,
                    memory_selection_event_id=memory_selection_event_id,
                    initiator=self.initiator,
                    binding=self.binding,
                    authority_scope=self.authority_scope,
                ),
            )
            common = {
                "invocation_id": child_id,
                "caller_plugin_id": self.agent_plugin_id,
                "capability_name": MODEL_INFER_CAPABILITY_NAME,
                "selected_provider_id": model["provider_id"],
                "selected_provider_plugin_id": model["provider_plugin_id"],
                "selected_model_id": self.binding.payload["selected_model_id"],
                "request_schema_id": MODEL_INFER_REQUEST_SCHEMA_ID,
                "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
                "provider_class": model["provider_class"],
                "data_egress_class": model["data_egress_class"],
                "connection_type_id": model["connection_type_id"],
                "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
                "authority_scope_digest": self.binding.payload["model_authority_scope_digest"],
                "payload_persisted": False,
                "response_data_persisted": False,
            }
            started = events.append(
                event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
                actor_id=self.agent_plugin_id,
                source=MODEL_INVOCATION_EVENT_SOURCE,
                payload=model_invocation_started_payload(
                    command_name="kernel.capability_invocations.invoke",
                    command_origin=self.initiator.command_origin,
                    **common,
                ),
            )
            terminal = events.append(
                event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                actor_id=self.agent_plugin_id,
                source=MODEL_INVOCATION_EVENT_SOURCE,
                payload=model_invocation_terminal_payload(
                    terminal_state="completed",
                    terminal_reason=MODEL_RESPONSE_VALID_REASON,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                    usage_summary={},
                    provider_trace_summary={},
                    **common,
                ),
            )
            trace = events.append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=self.agent_plugin_id,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload=capability_invocation_trace_payload(
                    invocation_id=child_id,
                    command_name="kernel.capability_invocations.invoke",
                    command_origin=self.initiator.command_origin,
                    caller_plugin_id=self.agent_plugin_id,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    requested_provider_id=model["provider_id"],
                    selected_provider_id=model["provider_id"],
                    selected_provider_plugin_id=model["provider_plugin_id"],
                    selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
                    selected_risk_class=RiskClass.HIGH.value,
                    invocation_state="succeeded",
                    invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                ),
            )
            connection.commit()
        return AgentRunBoundModelAttemptResult(
            attempt_state="succeeded",
            provider_result=BoundModelInferenceInvocationResult(
                invocation_state="succeeded",
                invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                response_envelope=None,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                trace_state="recorded",
                trace_reason="trace recorded.",
                trace_event_id=trace.id,
                trace_event_sequence=trace.sequence,
            ),
            child_model_invocation_id=child_id,
            intent_event=intent,
            started_event=started,
            terminal_event=terminal,
            trace_event=trace,
        )

    def write_failure(
        self,
        *,
        failure_reason: str,
        attempt: AgentRunBoundModelAttemptResult | None,
    ):
        return agent_run_terminalization._write_memory_aware_failure_terminal(
            app_home=self.app_home,
            initiator=self.initiator,
            binding=self.binding,
            authority_scope=self.authority_scope,
            lifecycle=self.lifecycle,
            agent_run_invocation_id=self.invocation_id,
            failure_reason=failure_reason,
            attempt=attempt,
        )

    def append_event(self, *, event_type: str, actor_id: str, source: str, payload):
        with closing(connect_database(database_path(self.app_home))) as connection:
            event = SQLiteEventStore(connection).append(
                event_type=event_type,
                actor_id=actor_id,
                source=source,
                payload=payload,
            )
            connection.commit()
            return event

    def read_facts(self):
        return agent_run_terminalization.read_agent_run_facts(
            app_home=self.app_home,
            job_id=self.lifecycle.job_id,
        )

    def durable_counts(self) -> tuple[int, int]:
        with closing(connect_database(database_path(self.app_home))) as connection:
            event_count = len(SQLiteEventStore(connection).list_events())
            relation_count = len(
                SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="move",
                    target_id=self.lifecycle.move_id,
                    relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=10,
                )
            )
        return event_count, relation_count

    @property
    def agent_plugin_id(self) -> str:
        return self.binding.payload["agent_provider"]["provider_plugin_id"]


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
