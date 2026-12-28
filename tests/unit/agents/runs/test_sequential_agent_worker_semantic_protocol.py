from __future__ import annotations

import socket
import time
import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.app.runtime.agent_worker.protocol import (
    _AgentRunSequentialWorkerIdentity,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _receive_semantic_start,
    _receive_worker_message,
    _send_operation_request,
    _send_semantic_start,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import tool_definition_set_digest
from tests.contract.tools.agent.test_binding_authority import typed_binding_payload
from tests.support.computer.resources.descriptors import _descriptor


class SequentialAgentWorkerSemanticProtocolTests(unittest.TestCase):
    def test_round_budget_extension_is_not_admitted_by_the_legacy_v1_context(self) -> None:
        with self.assertRaises(ValueError):
            _semantic_input(provider_context=_provider_context() | {"maximum_model_rounds": 42})

    def test_computer_allowance_above_sixteen_round_trips_without_losing_precision(self) -> None:
        for allowance in (1, 16, 17, MAX_EXACT_INTEGER):
            with self.subTest(allowance=allowance):
                context = _provider_context(allowance_total=allowance)
                semantic_input = _semantic_input(provider_context=context)
                received = _round_trip_start(semantic_input)

                received_allowance = received.provider_context["computer_plan"]["allowance_total"]
                self.assertEqual(received_allowance, allowance)
                self.assertIs(type(received_allowance), int)
                self.assertEqual(received, semantic_input)

    def test_computer_allowance_rejects_nonpositive_noninteger_and_inexact_values(self) -> None:
        for allowance in (True, False, 0, -1, 1.5, 17.0, MAX_EXACT_INTEGER + 1, "17", None):
            with self.subTest(allowance=allowance):
                context = _provider_context(allowance_total=allowance)
                with self.assertRaises(ValueError):
                    _semantic_input(provider_context=context)

    def test_cross_run_semantic_response_is_rejected(self) -> None:
        parent, child = socket.socketpair()
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        identity = _identity()
        expected = _semantic_input()
        foreign = AgentRunSequentialWorkerSemanticInput(
            request=expected.request,
            provider_context=dict(expected.provider_context),
            run_id=str(uuid4()),
            session_id=expected.session_id,
        )
        deadline = time.monotonic_ns() + 2_000_000_000
        operation = _AgentRunSequentialWorkerOperationRequest(
            operation="seal_base",
            operation_ordinal=1,
            payload={"blocks": [{"type": "text", "text": "goal"}]},
        )

        _send_operation_request(
            child,
            identity,
            foreign.affinity,
            operation,
            deadline_monotonic_ns=deadline,
        )
        with self.assertRaisesRegex(ValueError, "affinity drifted"):
            _receive_worker_message(
                parent,
                identity,
                expected.affinity,
                deadline_monotonic_ns=deadline,
            )


def _identity() -> _AgentRunSequentialWorkerIdentity:
    return _AgentRunSequentialWorkerIdentity(
        provider_id="ai.example.agent.sequential",
        provider_plugin_id="ai.example.agent",
        activated_manifest_digest="sha256:" + "a" * 64,
        runtime_artifact_revision="revision-1",
        runtime_artifact_paths=("sequential.py",),
        steward_plugin_id=AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        contract_digest=AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
        execution_profile=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        facet_id=AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
        staged_module_name="sequential",
        handler_name="handle",
        launch_nonce=str(uuid4()),
        worker_generation_id=str(uuid4()),
        parent_pid=1234,
    )


def _semantic_input(
    *, request: dict[str, object] | None = None, provider_context: dict[str, object] | None = None
) -> AgentRunSequentialWorkerSemanticInput:
    return AgentRunSequentialWorkerSemanticInput(
        request=_request() if request is None else request,
        provider_context=_provider_context() if provider_context is None else provider_context,
        run_id=str(uuid4()),
        session_id=str(uuid4()),
    )


def _round_trip_start(
    semantic_input: AgentRunSequentialWorkerSemanticInput, *, execution_profile: str | None = None
) -> AgentRunSequentialWorkerSemanticInput:
    parent, child = socket.socketpair()
    with parent, child:
        identity = _identity()
        if execution_profile is not None:
            identity = replace(identity, execution_profile=execution_profile)
        deadline = time.monotonic_ns() + 2_000_000_000
        _send_semantic_start(parent, identity, semantic_input, deadline_monotonic_ns=deadline)
        return _receive_semantic_start(child, identity, deadline_monotonic_ns=deadline)


def _request() -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": "goal"}],
    }


def _provider_context(*, allowance_total: object = 1) -> dict[str, object]:
    return {
        "schema_id": "agent.run.sequential.provider_context.v1",
        "schema_version": 1,
        "execution_profile": AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
        "binding_digest": "sha256:" + "b" * 64,
        "memory_mode": "disabled",
        "plugin_settings": {
            "schema_id": "agent.run.sequential.worker_settings.v1",
            "schema_version": 1,
            "plugin_id": "ai.example.agent",
            "plugin_version": "1.0.0",
            "manifest_digest": "sha256:" + "a" * 64,
            "revision": None,
            "settings": {},
        },
        "computer_plan": {
            "schema_id": "agent.run.sequential.computer_plan.v1",
            "schema_version": 1,
            "role_alias": "computer",
            "safe_resource_descriptor": _descriptor().payload,
            "approved_cwd": "/tmp",
            "approved_predicates": [
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": 1,
                    "approval_requirement": "run_delegated",
                    "predicate_kind": "exact_executable",
                    "executable": "/bin/printf",
                }
            ],
            "allowance_total": allowance_total,
            "delegation_expires_at": "2026-08-01T12:00:00Z",
            "principal_class": "current_user",
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "mediated_callbacks_only": True,
            "agent_worker_containment": "none",
        },
    }


def _function_tool_provider_context() -> dict[str, object]:
    bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
    definitions = [item.definition.payload for item in bindings.bindings]
    return _provider_context() | {
        "schema_id": "agent.run.sequential.provider_context.v2",
        "schema_version": 2,
        "execution_profile": FUNCTION_TOOLS_PROFILE,
        "image_generation_available": True,
        "web_search_available": True,
        "tool_definitions": definitions,
        "tool_binding_set_digest": bindings.digest,
        "tool_definition_set_digest": tool_definition_set_digest(bindings.digest, definitions),
    }
