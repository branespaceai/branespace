from __future__ import annotations

import socket
import time
import unittest
from collections.abc import Sequence
from types import MappingProxyType
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime import agent_run_worker_semantic_protocol as semantic_protocol
from branespace.app.runtime.agent_run_worker_protocol import (
    _MAX_SEMANTIC_FRAME_BYTES,
    _AgentRunSequentialWorkerIdentity,
    _send_frame,
)
from branespace.app.runtime.agent_run_worker_semantic_protocol import (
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
from branespace.app.services.agent_runs.sequential.execution.coordinator.preparation import (
    _worker_strategy_request,
)
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunProviderResult,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
)
from tests.support.computer.resources.descriptors import _descriptor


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
        self.assertEqual(
            metadata["branespace.conversation_context.v1"]["messages"][0]["content"][0][  # type: ignore[index]
                "text"
            ],
            "Earlier request",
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


def _semantic_input() -> AgentRunSequentialWorkerSemanticInput:
    return AgentRunSequentialWorkerSemanticInput(
        request=_request(),
        provider_context=_provider_context(),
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
        "branespace.conversation_context.v1": {
            "schema_version": 1,
            "truncated": False,
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "Earlier request"}],
                }
            ],
        },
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
