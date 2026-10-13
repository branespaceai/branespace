"""Managed attribution cannot masquerade as an admitted local execution."""

from __future__ import annotations

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.agents.runs.core.terminal_values import (
    _model_only_terminalization_profile,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    parse_agent_run_failure_closure_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_model_inference_intent_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.runs.binding_facts import AgentRunBindingFacts
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload_with_agent_run_initiator,
    parse_capability_invocation_trace_payload_union,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    MANAGED_FAILURE_CLOSURE_SCHEMA_ID,
    MANAGED_JOB_METADATA_SCHEMA_ID,
    MANAGED_MODEL_INTENT_SCHEMA_ID,
    ManagedAgentRunOrigin,
)
from tests.support.agents.runs.bindings import prepared_binding
from tests.support.agents.runs.contracts import (
    valid_failure_payload,
    valid_intent_payload,
    valid_job_metadata_payload,
)


class ManagedAgentRunOriginTests(unittest.TestCase):
    def setUp(self):
        self.origin = ManagedAgentRunOrigin(
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            service_generation=3,
            context_id="enterprise",
            principal_id=str(uuid4()),
            private_space_id=str(uuid4()),
            node_id=str(uuid4()),
            origin_generation_id=str(uuid4()),
            operation_id=str(uuid4()),
            attempt_id=str(uuid4()),
            turn_id=str(uuid4()),
        )
        self.initiator = AgentRunInitiator.for_managed_origin(self.origin)

    def test_closed_identity_rejects_spoofed_actor_origin_extra_claims_and_old_schema(self):
        self.assertEqual(self.initiator.actor_id, self.origin.principal_id)
        for changes in (
            {"actor_id": "local.node.operator"},
            {"command_origin": "local.http"},
            {"authority_mode": "direct_command"},
            {"caller_plugin_id": "forged.plugin"},
            {"schema_id": "agent.run.initiator.v1"},
            {"is_admin": True},
            {"managed": {**self.origin.payload(), "service_generation": True}},
            {"managed": {**self.origin.payload(), "principal_id": "1"}},
        ):
            with (
                self.subTest(changes=tuple(changes)),
                self.assertRaises(AgentRunContractValidationError),
            ):
                AgentRunInitiator.from_payload({**self.initiator.payload, **changes})
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunInitiator.for_local_operator(command_origin="managed.http")

    def test_managed_fact_schemas_are_exact_operation_and_profile_bound(self):
        cases = (
            (
                valid_job_metadata_payload,
                parse_agent_run_job_metadata_payload,
                MANAGED_JOB_METADATA_SCHEMA_ID,
            ),
            (
                valid_intent_payload,
                parse_agent_run_model_inference_intent_payload,
                MANAGED_MODEL_INTENT_SCHEMA_ID,
            ),
            (
                valid_failure_payload,
                parse_agent_run_failure_closure_payload,
                MANAGED_FAILURE_CLOSURE_SCHEMA_ID,
            ),
        )
        for factory, parser, schema in cases:
            source = dict(factory())
            source.pop("caller_plugin_id")
            source.update(
                schema_id=schema,
                schema_version=1,
                initiator=self.initiator.payload,
                agent_run_invocation_id=self.origin.operation_id,
            )
            with self.subTest(schema=schema):
                self.assertEqual(parser(source)["initiator"], self.initiator.payload)
                for changes in (
                    {"agent_run_invocation_id": str(uuid4())},
                    {
                        "execution_profile": "agent.run.single_move.conversation_history.model_only.v1"
                    },
                    {"schema_version": 2},
                    {
                        "initiator": AgentRunInitiator.for_local_operator(
                            command_origin="local.cli"
                        ).payload
                    },
                ):
                    with self.assertRaises(AgentRunContractValidationError):
                        parser({**source, **changes})

    def test_contextual_attribution_keeps_other_managed_effect_families_closed(self):
        self.origin.require_operation(
            operation_id=self.origin.operation_id,
            execution_profile=AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
        )
        with self.assertRaises(AgentRunContractValidationError):
            self.origin.require_operation(
                operation_id=str(uuid4()),
                execution_profile=AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
            )
        for profile in (
            "agent.run.single_move.conversation_history.contextual.v1",
            "agent.run.sequential.contextual_trusted_host.v1",
            "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4",
        ):
            with self.subTest(profile=profile), self.assertRaises(AgentRunContractValidationError):
                self.origin.require_operation(
                    operation_id=self.origin.operation_id, execution_profile=profile
                )

    def test_managed_trace_cannot_relabel_operation_or_use_existing_trace_version(self):
        trace = capability_invocation_trace_payload_with_agent_run_initiator(
            invocation_id=self.origin.operation_id,
            command_name=AGENT_RUN_INVOKE_COMMAND,
            command_origin="managed.http",
            initiator=self.initiator.payload,
            capability_name="agent.run",
            requested_provider_id="engine",
            selected_provider_id="engine",
            selected_provider_plugin_id="engine.plugin",
            selected_capability_name="agent.run",
            selected_risk_class="high",
            invocation_state="succeeded",
            invocation_reason="agent_run_completed",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
        self.assertEqual(trace["schema_version"], 4)
        self.assertEqual(parse_capability_invocation_trace_payload_union(trace), trace)
        for changes in (
            {"schema_version": 2},
            {"schema_version": 3},
            {"command_origin": "local.http"},
            {"invocation_id": str(uuid4())},
        ):
            with self.assertRaises(CapabilityInvocationTraceValidationError):
                parse_capability_invocation_trace_payload_union({**trace, **changes})

    def test_terminalization_consumes_inert_facts_without_provider_handlers(self):
        prepared = replace(prepared_binding(), initiator=self.initiator)
        facts = prepared.facts
        self.assertIs(type(facts), AgentRunBindingFacts)
        self.assertFalse(hasattr(facts, "agent_handler"))
        self.assertFalse(hasattr(facts, "model_handler"))
        profile = _model_only_terminalization_profile(facts)
        self.assertEqual(profile.initiator, self.initiator)
        self.assertEqual(profile.binding_digest, prepared.binding.digest)
        self.assertEqual(_model_only_terminalization_profile(prepared).model_only_prepared, facts)
