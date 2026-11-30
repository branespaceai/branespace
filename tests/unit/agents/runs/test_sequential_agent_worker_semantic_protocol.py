from __future__ import annotations

import socket
import time
import unittest
from collections.abc import Sequence
from dataclasses import replace
from hashlib import sha256
from types import MappingProxyType
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker import semantic_protocol
from branespace.app.runtime.agent_worker.protocol import (
    _MAX_SEMANTIC_FRAME_BYTES,
    _AgentRunSequentialWorkerIdentity,
    _send_frame,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
    _receive_operation_result,
    _receive_semantic_start,
    _receive_worker_message,
    _send_final_result,
    _send_operation_request,
    _send_operation_result,
    _send_semantic_start,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _worker_strategy_request,
)
from branespace.app.services.agents.sessions.context.turn_context import conversation_context
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunProviderResult,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    HISTORICAL_MAXIMUM_MODEL_ROUNDS,
    AgentRunPolicy,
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

_EARLIER_REQUEST = "Earlier request"


class SequentialAgentWorkerSemanticProtocolTests(unittest.TestCase):
    def test_worker_strategy_receives_goal_but_artifact_bytes_remain_host_owned(self) -> None:
        metadata = _conversation_metadata()
        contextual = AgentRunRequest.from_sequential_payload(
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "Inspect the image."}],
                "attachments": [
                    {
                        "type": "artifact",
                        "artifact_id": "00000000-0000-4000-8000-000000000001",
                        "artifact_version_id": "00000000-0000-4000-8000-000000000002",
                        "content_object_id": (
                            "97b0560280ed60a5a1eaa1bc45492543c8a986ad5a25b468c427eb83c3e88191"
                        ),
                        "display_name": "current.txt",
                        "media_type": "text/plain",
                        "size_bytes": 7,
                        "encoding": "base64",
                        "data": "Y3VycmVudA==",
                    }
                ],
                "metadata": metadata,
            }
        )

        worker_request = _worker_strategy_request(contextual)

        self.assertEqual(
            worker_request,
            {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "Inspect the image."}],
                "metadata": metadata,
            },
        )
        self.assertIn("attachments", contextual.payload)

    def test_complete_start_preflight_accepts_exact_limit_and_rejects_one_byte_over(
        self,
    ) -> None:
        semantic_input = _semantic_input()
        identity = _identity()
        frame_bytes = semantic_protocol._semantic_start_frame_size(
            semantic_input,
            launch_nonce=semantic_protocol._SEMANTIC_START_PLACEHOLDER_UUID,
            worker_generation_id=(semantic_protocol._SEMANTIC_START_PLACEHOLDER_UUID),
        )

        with patch.object(
            semantic_protocol,
            "_MAX_SEMANTIC_FRAME_BYTES",
            frame_bytes,
        ):
            admitted = semantic_protocol._preflight_agent_run_sequential_worker_semantic_start(
                semantic_input
            )
            self.assertIs(
                admitted._claim_for_launched_worker(
                    launch_nonce=identity.launch_nonce,
                    worker_generation_id=identity.worker_generation_id,
                ),
                semantic_input,
            )
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                admitted._claim_for_launched_worker(
                    launch_nonce=identity.launch_nonce,
                    worker_generation_id=identity.worker_generation_id,
                )

        with (
            patch.object(
                semantic_protocol,
                "_MAX_SEMANTIC_FRAME_BYTES",
                frame_bytes - 1,
            ),
            self.assertRaisesRegex(ValueError, "frame is out of bounds"),
        ):
            semantic_protocol._preflight_agent_run_sequential_worker_semantic_start(semantic_input)

    def test_semantic_input_is_closed_frozen_and_affine(self) -> None:
        semantic_input = _semantic_input()

        self.assertIsInstance(semantic_input.request, MappingProxyType)
        self.assertIsInstance(semantic_input.request["goal"], Sequence)
        self.assertFalse(hasattr(semantic_input.request["goal"], "append"))
        self.assertIsInstance(semantic_input.provider_context, MappingProxyType)
        self.assertEqual(semantic_input.affinity.run_id, semantic_input.run_id)
        self.assertEqual(semantic_input.affinity.session_id, semantic_input.session_id)
        with self.assertRaises(TypeError):
            semantic_input.request["extra"] = True  # type: ignore[index]

        with self.assertRaises(ValueError):
            AgentRunSequentialWorkerSemanticInput(
                request=_request(),
                provider_context=_provider_context(),
                run_id="not-a-run-id",
                session_id=str(uuid4()),
            )

    def test_semantic_input_accepts_bounded_conversation_metadata(self) -> None:
        request = _request()
        request["metadata"] = _conversation_metadata()

        semantic_input = AgentRunSequentialWorkerSemanticInput(
            request=request,
            provider_context=_provider_context(),
            run_id=str(uuid4()),
            session_id=str(uuid4()),
        )

        metadata = semantic_input.request["metadata"]
        self.assertEqual(
            metadata["branespace.conversation_turn.v1"]["turn_id"],  # type: ignore[index]
            request["metadata"]["branespace.conversation_turn.v1"]["turn_id"],  # type: ignore[index]
        )
        coverage = metadata["branespace.conversation_context.v2"]
        self.assertEqual(set(coverage), {"schema_version", "message_count", "coverage_digest"})
        self.assertEqual((coverage["schema_version"], coverage["message_count"]), (2, 1))
        self.assertRegex(coverage["coverage_digest"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(coverage, request["metadata"]["branespace.conversation_context.v2"])
        self.assertNotIn(_EARLIER_REQUEST, repr(semantic_input.request))

    def test_private_semantic_input_rejects_raw_history_and_caller_supplied_handles(self) -> None:
        metadata = _conversation_metadata()
        coverage = metadata.pop("branespace.conversation_context.v2")
        messages = [{"role": "user", "content": [{"type": "text", "text": _EARLIER_REQUEST}]}]
        for key, context in (
            (
                "branespace.conversation_context.v1",
                {"schema_version": 1, "truncated": False, "messages": messages},
            ),
            ("branespace.conversation_context.v2", {**coverage, "messages": messages}),
            ("branespace.conversation_context.v2", {**coverage, "source_handle": "unissued"}),
        ):
            with (
                self.subTest(key=key, fields=tuple(context)),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                AgentRunSequentialWorkerSemanticInput(
                    request={**_request(), "metadata": {**metadata, key: context}},
                    provider_context=_provider_context(),
                    run_id=str(uuid4()),
                    session_id=str(uuid4()),
                )

    def test_semantic_input_uses_the_canonical_computer_plan_validator(self) -> None:
        context = _provider_context()
        computer_plan = dict(context["computer_plan"])  # type: ignore[arg-type]
        computer_plan["approved_predicates"] = [{"fixture": "formerly accepted"}]
        context["computer_plan"] = computer_plan

        with self.assertRaisesRegex(ValueError, "computer plan is invalid"):
            AgentRunSequentialWorkerSemanticInput(
                request=_request(),
                provider_context=context,
                run_id=str(uuid4()),
                session_id=str(uuid4()),
            )

    def test_function_tool_round_budget_round_trips_and_legacy_omission_is_explicit(self) -> None:
        for values in (
            {},
            {"maximum_model_rounds": 42},
            {"maximum_model_rounds": MAX_EXACT_INTEGER},
        ):
            with self.subTest(values=values):
                context = _function_tool_provider_context() | values
                expected = values.get("maximum_model_rounds", HISTORICAL_MAXIMUM_MODEL_ROUNDS)
                semantic_input = _semantic_input(provider_context=context)
                self.assertEqual(semantic_input.provider_context["maximum_model_rounds"], expected)
                context["maximum_model_rounds"] = 1
                self.assertEqual(semantic_input.provider_context["maximum_model_rounds"], expected)
                with self.assertRaises(TypeError):
                    semantic_input.provider_context["maximum_model_rounds"] = 1  # type: ignore[index]
                parent, child = socket.socketpair()
                self.addCleanup(parent.close)
                self.addCleanup(child.close)
                identity = replace(_identity(), execution_profile=FUNCTION_TOOLS_PROFILE)
                deadline = time.monotonic_ns() + 2_000_000_000
                _send_semantic_start(
                    parent, identity, semantic_input, deadline_monotonic_ns=deadline
                )
                received = _receive_semantic_start(child, identity, deadline_monotonic_ns=deadline)
                self.assertEqual(received.provider_context["maximum_model_rounds"], expected)

    def test_legacy_round_metadata_does_not_follow_a_new_initial_policy_default(self) -> None:
        with patch.object(AgentRunPolicy.__init__, "__defaults__", (99,)):
            self.assertEqual(AgentRunPolicy().maximum_model_rounds, 99)
            legacy = _semantic_input(provider_context=_function_tool_provider_context())
            self.assertEqual(
                legacy.provider_context["maximum_model_rounds"], HISTORICAL_MAXIMUM_MODEL_ROUNDS
            )
            explicit = _semantic_input(
                provider_context=_function_tool_provider_context()
                | {
                    "maximum_model_rounds": 42,
                }
            )
            self.assertEqual(explicit.provider_context["maximum_model_rounds"], 42)

    def test_function_tool_round_budget_rejects_explicit_invalid_values(self) -> None:
        for invalid in (None, True, False, 0, -1, 1.5, 42.0, "42", MAX_EXACT_INTEGER + 1):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _semantic_input(
                    provider_context=_function_tool_provider_context()
                    | {
                        "maximum_model_rounds": invalid,
                    }
                )

    def test_round_budget_extension_is_not_admitted_by_the_legacy_v1_context(self) -> None:
        with self.assertRaises(ValueError):
            _semantic_input(provider_context=_provider_context() | {"maximum_model_rounds": 42})

    def test_computer_allowance_above_sixteen_round_trips_without_losing_precision(self) -> None:
        for allowance in (1, 16, 17, MAX_EXACT_INTEGER):
            with self.subTest(allowance=allowance):
                context = _provider_context()
                context["computer_plan"] = {
                    **context["computer_plan"],  # type: ignore[dict-item]
                    "allowance_total": allowance,
                }
                semantic_input = _semantic_input(provider_context=context)
                parent, child = socket.socketpair()
                self.addCleanup(parent.close)
                self.addCleanup(child.close)
                identity = _identity()
                deadline = time.monotonic_ns() + 2_000_000_000

                _send_semantic_start(
                    parent, identity, semantic_input, deadline_monotonic_ns=deadline
                )
                received = _receive_semantic_start(child, identity, deadline_monotonic_ns=deadline)

                received_allowance = received.provider_context["computer_plan"]["allowance_total"]
                self.assertEqual(received_allowance, allowance)
                self.assertIs(type(received_allowance), int)
                self.assertEqual(received, semantic_input)

    def test_computer_allowance_rejects_nonpositive_noninteger_and_inexact_values(self) -> None:
        for allowance in (True, False, 0, -1, 1.5, 17.0, MAX_EXACT_INTEGER + 1, "17", None):
            with self.subTest(allowance=allowance):
                context = _provider_context()
                context["computer_plan"] = {
                    **context["computer_plan"],  # type: ignore[dict-item]
                    "allowance_total": allowance,
                }
                with self.assertRaises(ValueError):
                    _semantic_input(provider_context=context)

    def test_larger_computer_allowance_does_not_expand_the_predicate_limit(self) -> None:
        context = _provider_context()
        plan = dict(context["computer_plan"])  # type: ignore[arg-type]
        predicates = [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": ordinal,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": f"/bin/fixture-{ordinal}",
            }
            for ordinal in range(1, 18)
        ]
        plan["allowance_total"] = MAX_EXACT_INTEGER
        plan["approved_predicates"] = predicates[:16]
        context["computer_plan"] = plan
        semantic_input = _semantic_input(provider_context=context)
        self.assertEqual(
            len(semantic_input.provider_context["computer_plan"]["approved_predicates"]), 16
        )

        plan["approved_predicates"] = predicates
        with self.assertRaisesRegex(ValueError, "computer plan is invalid"):
            _semantic_input(provider_context=context)

    def test_start_and_ordered_callback_round_trip_preserve_exact_affinity(self) -> None:
        parent, child = socket.socketpair()
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        identity = _identity()
        semantic_input = _semantic_input()
        deadline = time.monotonic_ns() + 2_000_000_000

        _send_semantic_start(
            parent,
            identity,
            semantic_input,
            deadline_monotonic_ns=deadline,
        )
        received = _receive_semantic_start(
            child,
            identity,
            deadline_monotonic_ns=deadline,
        )
        self.assertEqual(received, semantic_input)

        operation = _AgentRunSequentialWorkerOperationRequest(
            operation="model_inference",
            operation_ordinal=1,
            payload={
                "generation": {},
                "layout": [{"kind": "base", "handle_ordinal": 0}],
            },
        )
        _send_operation_request(
            child,
            identity,
            received.affinity,
            operation,
            deadline_monotonic_ns=deadline,
        )
        kind, admitted = _receive_worker_message(
            parent,
            identity,
            semantic_input.affinity,
            deadline_monotonic_ns=deadline,
        )
        self.assertEqual(kind, "operation_request")
        self.assertEqual(admitted, operation)

        result = _AgentRunSequentialWorkerOperationResult(
            operation="model_inference",
            operation_ordinal=1,
            state="succeeded",
            result={
                "schema_id": "agent.run.sequential.model_callback_result.v1",
                "schema_version": 1,
                "output": [{"type": "text", "text": "done"}],
                "stop_reason": None,
            },
        )
        _send_operation_result(
            parent,
            identity,
            semantic_input.affinity,
            result,
            deadline_monotonic_ns=deadline,
        )
        returned = _receive_operation_result(
            child,
            identity,
            received.affinity,
            operation="model_inference",
            operation_ordinal=1,
            deadline_monotonic_ns=deadline,
        )
        self.assertEqual(returned, result)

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

    def test_bootstrap_and_semantic_frame_limits_are_distinct(self) -> None:
        stream = _RecordingSocket()
        large_body = {"value": "x" * 70_000}

        with self.assertRaisesRegex(ValueError, "out of bounds"):
            _send_frame(
                stream,
                kind="fixture",
                body=large_body,
                deadline_monotonic_ns=None,
            )

        _send_frame(
            stream,
            kind="fixture",
            body=large_body,
            deadline_monotonic_ns=None,
            max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
        )
        self.assertGreater(len(stream.sent), 65_536)

    def test_semantic_frame_exact_limit_is_accepted_and_one_byte_over_rejects(self) -> None:
        probe = _RecordingSocket()
        _send_frame(
            probe,
            kind="fixture",
            body={"value": ""},
            deadline_monotonic_ns=None,
            max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
        )
        envelope_overhead = len(probe.sent) - 4
        exact_text = "x" * (_MAX_SEMANTIC_FRAME_BYTES - envelope_overhead)
        exact = _RecordingSocket()

        _send_frame(
            exact,
            kind="fixture",
            body={"value": exact_text},
            deadline_monotonic_ns=None,
            max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
        )

        self.assertEqual(
            int.from_bytes(exact.sent[:4], "big"),
            _MAX_SEMANTIC_FRAME_BYTES,
        )
        self.assertEqual(len(exact.sent), _MAX_SEMANTIC_FRAME_BYTES + 4)
        with self.assertRaisesRegex(ValueError, "frame is out of bounds"):
            _send_frame(
                _RecordingSocket(),
                kind="fixture",
                body={"value": exact_text + "x"},
                deadline_monotonic_ns=None,
                max_frame_bytes=_MAX_SEMANTIC_FRAME_BYTES,
            )

    def test_named_request_settings_and_provider_result_limits_fail_closed(self) -> None:
        oversized_context = _provider_context()
        oversized_context["plugin_settings"] = {
            **oversized_context["plugin_settings"],  # type: ignore[dict-item]
            "revision": "revision-1",
            "settings": {"opaque": "x" * 1_048_576},
        }
        with self.assertRaisesRegex(ValueError, "worker settings is out of bounds"):
            AgentRunSequentialWorkerSemanticInput(
                request=_request(),
                provider_context=oversized_context,
                run_id=str(uuid4()),
                session_id=str(uuid4()),
            )

        oversized_result = AgentRunProviderResult.from_payload(
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "x" * 1_048_576}],
            }
        )
        with self.assertRaisesRegex(ValueError, "provider result is out of bounds"):
            _send_final_result(
                _RecordingSocket(),
                _identity(),
                _semantic_input().affinity,
                oversized_result,
                deadline_monotonic_ns=None,
            )


class _RecordingSocket:
    def __init__(self) -> None:
        self.sent = b""
        self.timeout: float | None = None

    def gettimeout(self) -> float | None:
        return self.timeout

    def settimeout(self, timeout: float | None) -> None:
        self.timeout = timeout

    def sendall(self, payload: bytes) -> None:
        self.sent = payload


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
    *, provider_context: dict[str, object] | None = None
) -> AgentRunSequentialWorkerSemanticInput:
    return AgentRunSequentialWorkerSemanticInput(
        request=_request(),
        provider_context=_provider_context() if provider_context is None else provider_context,
        run_id=str(uuid4()),
        session_id=str(uuid4()),
    )


def _request() -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": "goal"}],
    }


def _conversation_metadata() -> dict[str, object]:
    return {
        "branespace.conversation_turn.v1": {
            "schema_version": 1,
            "turn_id": str(uuid4()),
            "conversation_id": str(uuid4()),
            "preset_id": "preset_" + ("1" * 32),
            "preset_revision": "rev_" + ("2" * 32),
            "conversation_authority_agent_provider_id": "agent.example",
            "conversation_authority_agent_provider_plugin_id": "plugin.agent.example",
            "accepted_event_id": str(uuid4()),
            "claimed_generation_id": str(uuid4()),
        },
        "branespace.conversation_context.v2": conversation_context(
            AgentRunConversationHistorySource(
                messages=(
                    AgentRunConversationHistorySourceMessage(
                        message_id=str(uuid4()),
                        role="user",
                        text_blocks=(_EARLIER_REQUEST,),
                        content_object_id=sha256(_EARLIER_REQUEST.encode()).hexdigest(),
                    ),
                ),
                truncated=False,
            )
        ),
        "branespace.operation_workspace.v1": {
            "schema_version": 1,
            "working_directory": "/tmp/conversation/work",
            "input_directory": "/tmp/conversation/inputs",
            "output_directory": "/tmp/conversation/outputs",
            "input_files": [],
            "output_limits": {
                "max_files": 4,
                "max_file_bytes": 786_432,
                "max_aggregate_bytes": 2_097_152,
            },
        },
    }


def _provider_context() -> dict[str, object]:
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
            "allowance_total": 1,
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
