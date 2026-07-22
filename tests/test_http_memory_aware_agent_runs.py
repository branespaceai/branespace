from __future__ import annotations

import asyncio
import threading
import unittest
from dataclasses import replace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient, Response

from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
    AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.memory_aware_agent_runs import (
    MemoryAwareAgentRunCommandProjection,
    MemoryAwareAgentRunLaneProjection,
    MemoryAwareAgentRunSelection,
)
from branespace.surfaces.http.contracts.services import HttpServices
from tests.test_http_status import StaticStatusService

PATH = "/api/v1/agent-runs/memory-aware"
AUTHORIZATION = {"Authorization": "Bearer test"}
IDEMPOTENCY = {"Idempotency-Key": "memory-aware-http-request-1"}
PRIVATE_GOAL = "PRIVATE_MEMORY_AWARE_HTTP_GOAL"

AGENT_PROVIDER_ID = "agent.engine.default"
MODEL_PROVIDER_ID = "model.provider.default"
MODEL_ID = "model-default"
JOB_ID = "123e4567-e89b-42d3-a456-426614174000"
RUN_ID = "123e4567-e89b-42d3-a456-426614174001"
MOVE_ID = "123e4567-e89b-42d3-a456-426614174002"
INVOCATION_ID = "123e4567-e89b-42d3-a456-426614174003"
CHILD_INVOCATION_ID = "123e4567-e89b-42d3-a456-426614174004"
TRACE_EVENT_ID = "123e4567-e89b-42d3-a456-426614174005"

RECALL_SELECTIONS = (
    MemoryAwareAgentRunSelection(
        provider_id="memory.alpha",
        memory_scope_id="agent.memory.alpha.v1",
        required=True,
    ),
    MemoryAwareAgentRunSelection(
        provider_id="memory.shared",
        memory_scope_id="agent.memory.shared.v1",
        required=False,
    ),
)
OBSERVE_SELECTIONS = (
    MemoryAwareAgentRunSelection(
        provider_id="memory.shared",
        memory_scope_id="agent.memory.shared.v1",
        required=True,
    ),
    MemoryAwareAgentRunSelection(
        provider_id="memory.beta",
        memory_scope_id="agent.memory.beta.v1",
        required=False,
    ),
)


class HttpMemoryAwareAgentRunTests(unittest.TestCase):
    def test_strict_request_forwards_exact_ordered_profile_and_returns_typed_output(
        self,
    ) -> None:
        command = _Command(
            _projection(
                memory_recall=RECALL_SELECTIONS,
                memory_observe=OBSERVE_SELECTIONS,
            )
        )

        response = self._client(command).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        self.assertEqual(
            command.calls,
            [
                {
                    "authority_scope": "test-scope",
                    "idempotency_key": IDEMPOTENCY["Idempotency-Key"],
                    "agent_provider_id": AGENT_PROVIDER_ID,
                    "model_provider_id": MODEL_PROVIDER_ID,
                    "model_id": MODEL_ID,
                    "memory_recall": RECALL_SELECTIONS,
                    "memory_observe": OBSERVE_SELECTIONS,
                    "request_payload": {
                        "schema_version": 1,
                        "goal": [
                            {"type": "text", "text": PRIVATE_GOAL},
                            {"type": "text", "text": "second block"},
                        ],
                        "metadata": {},
                    },
                }
            ],
        )
        body = response.json()
        self.assertEqual(body["command_name"], AGENT_RUN_INVOKE_COMMAND)
        self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(body["initiator_kind"], AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND)
        self.assertEqual(body["initiator_id"], AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID)
        self.assertEqual(body["execution_profile"], AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE)
        self.assertEqual(body["response"]["output"], [{"type": "text", "text": "done"}])
        self.assertEqual(
            [lane["provider_id"] for lane in body["memory_recall_lanes"]],
            [selection.provider_id for selection in RECALL_SELECTIONS],
        )
        self.assertEqual(
            [lane["participant_ordinal"] for lane in body["memory_recall_lanes"]],
            [0, 1],
        )
        self.assertEqual(
            [lane["participant_required"] for lane in body["memory_observe_lanes"]],
            [True, False],
        )
        self.assertNotIn("memory_scope_id", response.text)

    def test_authority_precedes_idempotency_body_and_command_resolution(self) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        verifier = _Verifier()
        client = self._client(command, verifier=verifier)

        missing = client.post(PATH, content="PRIVATE_MALFORMED_BODY")
        denied = client.post(
            PATH,
            headers={"Authorization": "Bearer denied"},
            content="PRIVATE_MALFORMED_BODY",
        )

        for response in (missing, denied):
            self.assertEqual(response.status_code, 401, response.text)
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE_MALFORMED_BODY", response.text)
        self.assertEqual(command.calls, [])
        self.assertEqual(verifier.calls, ["Bearer denied"])

        missing_command = self._client(None).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )
        self.assertEqual(missing_command.status_code, 503)
        self.assert_no_store(missing_command)

    def test_malformed_verifier_result_is_sanitized_no_store_before_body(self) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        verifier = _MalformedVerifier()
        client = TestClient(
            self._app(command, verifier=verifier),
            raise_server_exceptions=False,
        )

        response = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content="PRIVATE_MALFORMED_BODY",
        )

        self.assertEqual(response.status_code, 503, response.text)
        self.assert_no_store(response)
        self.assertEqual(
            response.json()["detail"],
            "Local HTTP command authority verifier is unavailable.",
        )
        self.assertNotIn("PRIVATE_MALFORMED_BODY", response.text)
        self.assertEqual(command.calls, [])
        self.assertEqual(verifier.calls, [AUTHORIZATION["Authorization"]])

    def test_duplicate_authorization_and_idempotency_headers_fail_before_command(
        self,
    ) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        client = self._client(command)

        duplicate_authority = client.post(
            PATH,
            headers=[
                ("Authorization", "Bearer test"),
                ("Authorization", "Bearer second"),
                ("Idempotency-Key", IDEMPOTENCY["Idempotency-Key"]),
            ],
            json=_request_body(),
        )
        duplicate_idempotency = client.post(
            PATH,
            headers=[
                ("Authorization", AUTHORIZATION["Authorization"]),
                ("Idempotency-Key", "memory-aware-request-1"),
                ("Idempotency-Key", "memory-aware-request-2"),
            ],
            json=_request_body(),
        )

        self.assertEqual(duplicate_authority.status_code, 401)
        self.assertEqual(duplicate_idempotency.status_code, 422)
        self.assert_no_store(duplicate_authority)
        self.assert_no_store(duplicate_idempotency)
        self.assertEqual(command.calls, [])

    def test_malformed_json_and_strict_schema_errors_are_bounded_and_no_store(self) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        client = self._client(command)

        malformed = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            content="PRIVATE_NOT_JSON",
        )
        extra_body = _request_body()
        extra_body["caller_plugin_id"] = "PRIVATE_SPOOFED_CALLER"
        extra = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=extra_body,
        )
        coerced_body = _request_body()
        coerced_body["request"]["schema_version"] = True  # type: ignore[index]
        coerced = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=coerced_body,
        )
        metadata_body = _request_body()
        metadata_body["request"]["metadata"] = {"private": PRIVATE_GOAL}  # type: ignore[index]
        metadata = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=metadata_body,
        )
        padded_body = _request_body()
        padded_body["agent_provider_id"] = f" {AGENT_PROVIDER_ID}"
        padded = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=padded_body,
        )

        expected = ((malformed, 400), (extra, 422), (coerced, 422), (metadata, 422), (padded, 422))
        for response, status_code in expected:
            self.assertEqual(response.status_code, status_code, response.text)
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE_NOT_JSON", response.text)
            self.assertNotIn("PRIVATE_SPOOFED_CALLER", response.text)
            self.assertNotIn(PRIVATE_GOAL, response.text)
        self.assertEqual(command.calls, [])

    def test_required_flag_is_explicit_and_strict_for_every_memory_lane(self) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        client = self._client(command)

        missing_body = _request_body()
        del missing_body["memory_recall"][0]["required"]  # type: ignore[index]
        missing = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=missing_body,
        )
        coerced_body = _request_body()
        coerced_body["memory_observe"][0]["required"] = "true"  # type: ignore[index]
        coerced = client.post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=coerced_body,
        )

        for response in (missing, coerced):
            self.assertEqual(response.status_code, 422, response.text)
            self.assert_no_store(response)
        self.assertEqual(command.calls, [])

    def test_each_role_rejects_duplicates_and_excess_participants(self) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        client = self._client(command)
        responses: list[Response] = []

        for role in ("memory_recall", "memory_observe"):
            duplicate_body = _request_body()
            duplicate_body[role] = [
                {
                    "provider_id": "memory.duplicate",
                    "memory_scope_id": "agent.memory.one.v1",
                    "required": True,
                },
                {
                    "provider_id": "memory.duplicate",
                    "memory_scope_id": "agent.memory.two.v1",
                    "required": False,
                },
            ]
            responses.append(
                client.post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=duplicate_body,
                )
            )

        role_maxima = {
            "memory_recall": AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
            "memory_observe": AGENT_RUN_MEMORY_OBSERVE_MAXIMUM_PARTICIPANTS,
        }
        for role, maximum in role_maxima.items():
            excessive_body = _request_body()
            excessive_body[role] = [
                {
                    "provider_id": f"memory.provider{i}",
                    "memory_scope_id": f"agent.memory.scope{i}.v1",
                    "required": i % 2 == 0,
                }
                for i in range(maximum + 1)
            ]
            responses.append(
                client.post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=excessive_body,
                )
            )

        for response in responses:
            self.assertEqual(response.status_code, 422, response.text)
            self.assert_no_store(response)
        self.assertEqual(command.calls, [])

    def test_status_mapping_is_closed_and_every_result_is_no_store(self) -> None:
        expected_statuses = {
            "completed": 200,
            "failed": 200,
            "duplicate_in_progress": 202,
            "duplicate_completed": 200,
            "duplicate_failed": 200,
            "idempotency_conflict": 409,
            "payload_invalid": 422,
            "unavailable": 503,
            "outcome_unknown": 503,
        }

        for result_state, expected_status in expected_statuses.items():
            with self.subTest(result_state=result_state):
                response = self._client(_Command(_projection(result_state=result_state))).post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=_request_body(),
                )

                self.assertEqual(response.status_code, expected_status, response.text)
                self.assert_no_store(response)
                self.assertEqual(response.json()["result_state"], result_state)

    def test_reasons_are_allowlisted_and_private_provider_reasons_are_not_echoed(self) -> None:
        safe_projection = _projection(result_state="failed")
        safe_projection = replace(
            safe_projection,
            result_reason="memory_recall_failed",
            invocation_reason="memory_recall_failed",
        )
        safe = self._client(_Command(safe_projection)).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )

        private_projection = _projection(result_state="failed")
        private_projection = replace(
            private_projection,
            result_reason="PRIVATE_PROVIDER_RESULT_REASON",
            invocation_reason="PRIVATE_PROVIDER_RESULT_REASON",
        )
        private = self._client(_Command(private_projection)).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )

        unavailable_projection = replace(
            _projection(result_state="unavailable"),
            result_reason="PRIVATE_IDEMPOTENCY_REASON",
        )
        unavailable = self._client(_Command(unavailable_projection)).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )

        confused_projection = replace(
            _projection(result_state="failed"),
            result_reason="agent run completed.",
            invocation_reason="agent run completed.",
        )
        confused = self._client(_Command(confused_projection)).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )

        self.assertEqual(safe.json()["result_reason"], "memory_recall_failed")
        self.assertEqual(safe.json()["invocation_reason"], "memory_recall_failed")
        self.assertEqual(private.json()["result_reason"], "agent run failed.")
        self.assertEqual(private.json()["invocation_reason"], "agent run failed.")
        self.assertEqual(
            unavailable.json()["result_reason"],
            "Memory-aware agent run idempotency is unavailable.",
        )
        self.assertEqual(confused.json()["result_reason"], "agent run failed.")
        self.assertEqual(confused.json()["invocation_reason"], "agent run failed.")
        for response in (safe, private, unavailable, confused):
            self.assert_no_store(response)
            self.assertNotIn("PRIVATE", response.text)

    def test_finalization_uncertainty_preserves_every_legitimate_invocation_shape(self) -> None:
        base = _projection(result_state="outcome_unknown")
        metadata_fields = {
            field_name: getattr(base, field_name)
            for field_name in (
                "execution_profile",
                "agent_provider_plugin_id",
                "model_provider_plugin_id",
                "binding_schema_id",
                "binding_digest",
                "authority_scope_schema_id",
                "authority_scope_digest",
                "model_authority_scope_schema_id",
                "model_authority_scope_digest",
                "runtime_requirement_digest",
                "memory_recall_lanes",
                "memory_observe_lanes",
            )
        }
        cases = {
            "succeeded": replace(
                base,
                invocation_state="succeeded",
                invocation_reason="agent run completed.",
                child_model_invocation_id=CHILD_INVOCATION_ID,
            ),
            "failed": replace(
                base,
                invocation_state="failed",
                invocation_reason="agent_provider_failed",
            ),
            "outcome_unknown": base,
        }
        pre_lifecycle_reasons = {
            "unavailable": "Memory-aware agent coordination unavailable.",
            "not_routed": "agent run binding is unavailable.",
            "admission_denied": "exact agent run authority is required.",
        }
        for state, reason in pre_lifecycle_reasons.items():
            cases[state] = replace(
                base,
                invocation_state=state,
                invocation_reason=reason,
                job_id=None,
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
                **{field_name: None for field_name in metadata_fields},
            )

        for state, projection in cases.items():
            with self.subTest(invocation_state=state):
                response = self._client(_Command(projection)).post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=_request_body(),
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                body = response.json()
                self.assertEqual(body["result_state"], "outcome_unknown")
                self.assertEqual(body["invocation_state"], state)
                self.assertIsNone(body["response"])

    def test_closed_pre_lifecycle_failure_shape_remains_available(self) -> None:
        response = self._client(_Command(_pre_lifecycle_failure_projection())).post(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assert_no_store(response)
        body = response.json()
        self.assertEqual(body["result_state"], "failed")
        self.assertEqual(body["invocation_state"], "admission_denied")
        self.assertIsNone(body["job_id"])
        self.assertIsNone(body["execution_profile"])
        self.assertIsNone(body["memory_recall_lanes"])

    def test_terminal_duplicate_trace_survives_without_lifecycle_replay(self) -> None:
        for result_state in ("duplicate_completed", "duplicate_failed"):
            with self.subTest(result_state=result_state):
                projection = replace(
                    _projection(result_state=result_state),
                    trace_event_id=TRACE_EVENT_ID,
                    trace_event_sequence=7,
                )
                response = self._client(_Command(projection)).post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=_request_body(),
                )

                self.assertEqual(response.status_code, 200, response.text)
                self.assert_no_store(response)
                body = response.json()
                self.assertEqual(body["result_state"], result_state)
                self.assertEqual(body["trace_event_id"], TRACE_EVENT_ID)
                self.assertEqual(body["trace_event_sequence"], 7)
                self.assertIsNone(body["job_id"])

    def test_malformed_command_projections_fail_closed_without_echo(self) -> None:
        valid = _projection()
        recall_lanes = valid.memory_recall_lanes
        assert recall_lanes is not None
        memory_metadata = {
            field: getattr(valid, field)
            for field in (
                "execution_profile",
                "agent_provider_plugin_id",
                "model_provider_plugin_id",
                "binding_schema_id",
                "binding_digest",
                "authority_scope_schema_id",
                "authority_scope_digest",
                "model_authority_scope_schema_id",
                "model_authority_scope_digest",
                "runtime_requirement_digest",
                "memory_recall_lanes",
                "memory_observe_lanes",
            )
        }
        malformed = (
            object(),
            replace(valid, result_state="PRIVATE_STATE"),
            replace(valid, requested_agent_provider_id="PRIVATE_PROVIDER"),
            replace(valid, execution_profile="PRIVATE_PROFILE"),
            replace(valid, agent_provider_plugin_id="PRIVATE_PLUGIN_SECRET"),
            replace(valid, model_provider_plugin_id="Model.Plugin"),
            replace(valid, binding_schema_id="agent.run.memory_aware.binding.v2"),
            replace(valid, binding_digest="sha256:" + "A" * 64),
            replace(valid, binding_digest=None),
            replace(valid, response_payload=None),
            replace(valid, job_id="job-substituted"),
            replace(
                _projection(result_state="payload_invalid"),
                agent_run_invocation_id=INVOCATION_ID,
                job_id=JOB_ID,
                run_id=RUN_ID,
                move_id=MOVE_ID,
                child_model_invocation_id=CHILD_INVOCATION_ID,
                trace_event_id=TRACE_EVENT_ID,
                trace_event_sequence=7,
            ),
            replace(
                _projection(result_state="duplicate_completed"),
                job_id=JOB_ID,
                run_id=RUN_ID,
                move_id=MOVE_ID,
            ),
            replace(
                _projection(result_state="duplicate_completed"),
                agent_run_invocation_id=None,
            ),
            replace(
                _projection(result_state="duplicate_in_progress"),
                trace_event_id=TRACE_EVENT_ID,
                trace_event_sequence=7,
            ),
            replace(
                _projection(result_state="idempotency_conflict"),
                agent_run_invocation_id=INVOCATION_ID,
            ),
            replace(
                _projection(result_state="idempotency_conflict"),
                trace_event_id=TRACE_EVENT_ID,
                trace_event_sequence=7,
            ),
            replace(
                valid,
                idempotency_record_state="failed",
                idempotency_failure_category="agent_run",
                idempotency_failure_reason="failed",
            ),
            replace(
                _projection(result_state="failed"),
                idempotency_record_state="completed",
                idempotency_failure_category=None,
                idempotency_failure_reason=None,
            ),
            replace(
                _projection(result_state="failed"),
                idempotency_failure_reason="admission_denied",
            ),
            replace(
                _projection(result_state="duplicate_completed"),
                idempotency_record_state="in_progress",
            ),
            replace(
                _projection(result_state="idempotency_conflict"),
                idempotency_failure_category="agent_run",
                idempotency_failure_reason="failed",
            ),
            replace(
                valid,
                job_id="PRIVATE_JOB",
                response_payload={
                    **valid.response_payload,
                    "job_id": "PRIVATE_JOB",
                },
            ),
            replace(
                _projection(result_state="failed"),
                trace_event_id="PRIVATE_TRACE_CONTENT",
            ),
            replace(
                _projection(result_state="failed"),
                run_id=None,
                move_id=None,
            ),
            replace(
                _projection(result_state="failed"),
                agent_run_invocation_id=None,
            ),
            replace(
                _projection(result_state="failed"),
                job_id=None,
                run_id=None,
                move_id=None,
                child_model_invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
            ),
            replace(
                _projection(result_state="failed"),
                invocation_state="unavailable",
                invocation_reason="agent run is unavailable.",
            ),
            replace(
                _projection(result_state="failed"),
                result_reason="memory_recall_failed",
                invocation_reason="agent_provider_failed",
            ),
            replace(
                _pre_lifecycle_failure_projection(),
                invocation_state="command_denied",
                invocation_reason="agent run command denied.",
                idempotency_failure_reason="command_denied",
            ),
            replace(
                _pre_lifecycle_failure_projection(),
                invocation_state="payload_invalid",
                invocation_reason="agent run request payload is invalid.",
                idempotency_failure_reason="payload_invalid",
            ),
            replace(
                valid,
                memory_recall_lanes=(
                    replace(recall_lanes[0], provider_id="PRIVATE_MEMORY_PROVIDER"),
                    *recall_lanes[1:],
                ),
            ),
            replace(
                valid,
                memory_recall_lanes=(
                    replace(recall_lanes[0], provider_plugin_id="PRIVATE_PLUGIN_SECRET"),
                    *recall_lanes[1:],
                ),
            ),
            replace(
                valid,
                memory_recall_lanes=(
                    replace(recall_lanes[0], binding_schema_id="memory.recall.binding.v2"),
                    *recall_lanes[1:],
                ),
            ),
            replace(
                valid,
                memory_recall_lanes=(
                    replace(recall_lanes[0], memory_scope_digest="sha256:bad"),
                    *recall_lanes[1:],
                ),
            ),
            replace(
                _projection(result_state="outcome_unknown"),
                execution_profile=None,
                agent_provider_plugin_id=None,
                model_provider_plugin_id=None,
                binding_schema_id=None,
                binding_digest=None,
                authority_scope_schema_id=None,
                authority_scope_digest=None,
                model_authority_scope_schema_id=None,
                model_authority_scope_digest=None,
                runtime_requirement_digest=None,
                memory_recall_lanes=None,
                memory_observe_lanes=None,
            ),
            replace(
                _projection(result_state="outcome_unknown"),
                invocation_state="succeeded",
                invocation_reason="agent run completed.",
                child_model_invocation_id=None,
            ),
            *(
                replace(_projection(result_state=result_state), **memory_metadata)
                for result_state in (
                    "payload_invalid",
                    "unavailable",
                    "duplicate_in_progress",
                    "duplicate_completed",
                    "duplicate_failed",
                    "idempotency_conflict",
                )
            ),
            replace(
                valid,
                response_payload={
                    "schema_version": 1,
                    "job_id": JOB_ID,
                    "run_id": RUN_ID,
                    "move_id": MOVE_ID,
                    "output": [{"type": "PRIVATE_TYPE", "text": "PRIVATE_TEXT"}],
                },
            ),
        )

        for projection in malformed:
            with self.subTest(projection=repr(projection)[:80]):
                response = self._client(_Command(projection)).post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=_request_body(),
                )

                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                self.assertEqual(
                    response.json()["detail"],
                    "Memory-aware agent run endpoint is unavailable.",
                )
                self.assertNotIn("PRIVATE", response.text)

    def test_command_exceptions_are_sanitized_and_no_store(self) -> None:
        for failure in (
            RuntimeError("PRIVATE_COMMAND_RUNTIME"),
            HTTPException(status_code=418, detail="PRIVATE_COMMAND_HTTP"),
        ):
            with self.subTest(failure=type(failure).__name__):
                command = _Command(_projection(), failure=failure)
                response = self._client(command).post(
                    PATH,
                    headers={**AUTHORIZATION, **IDEMPOTENCY},
                    json=_request_body(),
                )

                self.assertEqual(response.status_code, 503, response.text)
                self.assert_no_store(response)
                self.assertEqual(
                    response.json()["detail"],
                    "Memory-aware agent run endpoint is unavailable.",
                )
                self.assertNotIn("PRIVATE", response.text)
                self.assertEqual(len(command.calls), 1)

    def test_framework_redirect_and_method_errors_are_no_store(self) -> None:
        command = _Command(_projection(), failure=AssertionError("must not invoke"))
        client = self._client(command)

        redirect = client.post(
            f"{PATH}/",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=_request_body(),
            follow_redirects=False,
        )
        wrong_method = client.get(
            PATH,
            headers={**AUTHORIZATION, **IDEMPOTENCY},
        )

        self.assertEqual(redirect.status_code, 307, redirect.text)
        self.assertEqual(wrong_method.status_code, 405, wrong_method.text)
        self.assert_no_store(redirect)
        self.assert_no_store(wrong_method)
        self.assertEqual(command.calls, [])

    def test_blocking_command_runs_off_event_loop(self) -> None:
        command = _BlockingCommand(_projection())
        app = self._app(command)

        async def exercise() -> tuple[Response, Response]:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                invocation = asyncio.create_task(
                    client.post(
                        PATH,
                        headers={**AUTHORIZATION, **IDEMPOTENCY},
                        json=_request_body(),
                    )
                )
                try:
                    deadline = asyncio.get_running_loop().time() + 1.0
                    while not command.started.is_set():
                        if invocation.done():
                            self.fail("Memory-aware command completed before blocking.")
                        if asyncio.get_running_loop().time() >= deadline:
                            self.fail("Memory-aware command did not start within one second.")
                        await asyncio.sleep(0.01)
                    status = await asyncio.wait_for(client.get("/api/v1/status"), timeout=1.0)
                finally:
                    command.release.set()
                return await invocation, status

        invocation_response, status_response = asyncio.run(exercise())

        self.assertEqual(invocation_response.status_code, 200, invocation_response.text)
        self.assert_no_store(invocation_response)
        self.assertEqual(status_response.status_code, 200, status_response.text)

    def assert_no_store(self, response: Response) -> None:
        self.assertEqual(response.headers["cache-control"], "no-store")

    def _client(
        self,
        command: _Command | _BlockingCommand | None,
        *,
        verifier: _Verifier | None = None,
    ) -> TestClient:
        return TestClient(self._app(command, verifier=verifier))

    def _app(
        self,
        command: _Command | _BlockingCommand | None,
        *,
        verifier: _Verifier | None = None,
    ) -> object:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=verifier or _Verifier(),
                memory_aware_agent_run_command=command,
            )
        )


class _Verifier:
    def __init__(self) -> None:
        self.calls: list[str | None] = []

    @property
    def authority_scope(self) -> str:
        return "test-scope"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        self.calls.append(authorization_header)
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "authorization denied.",
            authority_scope="test-scope" if allowed else None,
        )


class _MalformedVerifier(_Verifier):
    def verify(self, *, authorization_header: str | None) -> object:
        self.calls.append(authorization_header)
        return object()


class _Command:
    def __init__(
        self,
        projection: object,
        *,
        failure: Exception | None = None,
    ) -> None:
        self.projection = projection
        self.failure = failure
        self.calls: list[dict[str, object]] = []

    def invoke(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.failure is not None:
            raise self.failure
        return self.projection


class _BlockingCommand(_Command):
    def __init__(self, projection: object) -> None:
        super().__init__(projection)
        self.started = threading.Event()
        self.release = threading.Event()

    def invoke(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        self.started.set()
        if not self.release.wait(timeout=3.0):
            raise RuntimeError("test command release timed out")
        return self.projection


def _request_body() -> dict[str, object]:
    return {
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": MODEL_PROVIDER_ID,
        "model_id": MODEL_ID,
        "memory_recall": [_selection_payload(selection) for selection in RECALL_SELECTIONS],
        "memory_observe": [_selection_payload(selection) for selection in OBSERVE_SELECTIONS],
        "request": {
            "schema_version": 1,
            "goal": [
                {"type": "text", "text": PRIVATE_GOAL},
                {"type": "text", "text": "second block"},
            ],
            "metadata": {},
        },
    }


def _selection_payload(selection: MemoryAwareAgentRunSelection) -> dict[str, object]:
    return {
        "provider_id": selection.provider_id,
        "memory_scope_id": selection.memory_scope_id,
        "required": selection.required,
    }


def _projection(
    *,
    result_state: str = "completed",
    memory_recall: tuple[MemoryAwareAgentRunSelection, ...] = RECALL_SELECTIONS,
    memory_observe: tuple[MemoryAwareAgentRunSelection, ...] = OBSERVE_SELECTIONS,
) -> MemoryAwareAgentRunCommandProjection:
    invocation_state_by_result = {
        "completed": "succeeded",
        "failed": "failed",
        "outcome_unknown": "outcome_unknown",
    }
    invocation_reason_by_state = {
        "succeeded": "agent run completed.",
        "failed": "agent_provider_failed",
        "outcome_unknown": "agent run durable outcome is unknown.",
    }
    result_reason_by_state = {
        "completed": "agent run completed.",
        "failed": "agent_provider_failed",
        "duplicate_in_progress": "idempotency key already has matching request.",
        "duplicate_completed": "idempotency key already has matching request.",
        "duplicate_failed": "idempotency key already has matching request.",
        "idempotency_conflict": "idempotency key reused for different request.",
        "payload_invalid": "agent run request payload is invalid.",
        "unavailable": "Memory-aware agent run idempotency is unavailable.",
        "outcome_unknown": "agent run durable outcome is unknown.",
    }
    idempotency_state_by_result = {
        "completed": "reserved",
        "failed": "reserved",
        "duplicate_in_progress": "duplicate_in_progress",
        "duplicate_completed": "duplicate_completed",
        "duplicate_failed": "duplicate_failed",
        "idempotency_conflict": "conflict",
        "payload_invalid": None,
        "unavailable": None,
        "outcome_unknown": "reserved",
    }
    idempotency_reason_by_state = {
        "reserved": "idempotency key reserved.",
        "duplicate_in_progress": "idempotency key already has matching request.",
        "duplicate_completed": "idempotency key already has matching request.",
        "duplicate_failed": "idempotency key already has matching request.",
        "conflict": "idempotency key reused for different request.",
    }
    record_state_by_result = {
        "completed": "completed",
        "failed": "failed",
        "duplicate_in_progress": "in_progress",
        "duplicate_completed": "completed",
        "duplicate_failed": "failed",
        "idempotency_conflict": "completed",
        "payload_invalid": None,
        "unavailable": None,
        "outcome_unknown": "in_progress",
    }
    invocation_state = invocation_state_by_result.get(result_state)
    idempotency_state = idempotency_state_by_result[result_state]
    has_memory_metadata = invocation_state is not None
    failed_record = result_state in {"failed", "duplicate_failed"}
    return MemoryAwareAgentRunCommandProjection(
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        initiator_kind=AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
        initiator_id=AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_agent_provider_id=AGENT_PROVIDER_ID,
        requested_model_provider_id=MODEL_PROVIDER_ID,
        selected_model_id=MODEL_ID,
        result_state=result_state,
        result_reason=result_reason_by_state[result_state],
        idempotency_state=idempotency_state,
        idempotency_reason=(
            None if idempotency_state is None else idempotency_reason_by_state[idempotency_state]
        ),
        idempotency_record_state=record_state_by_result[result_state],
        idempotency_failure_category="agent_run" if failed_record else None,
        idempotency_failure_reason="failed" if failed_record else None,
        invocation_state=invocation_state,
        invocation_reason=(
            None if invocation_state is None else invocation_reason_by_state[invocation_state]
        ),
        agent_run_invocation_id=(
            None
            if result_state in {"payload_invalid", "unavailable", "idempotency_conflict"}
            else INVOCATION_ID
        ),
        job_id=JOB_ID if invocation_state is not None else None,
        run_id=RUN_ID if invocation_state is not None else None,
        move_id=MOVE_ID if invocation_state is not None else None,
        child_model_invocation_id=(CHILD_INVOCATION_ID if result_state == "completed" else None),
        response_payload=(
            {
                "schema_version": 1,
                "job_id": JOB_ID,
                "run_id": RUN_ID,
                "move_id": MOVE_ID,
                "output": [{"type": "text", "text": "done"}],
            }
            if result_state == "completed"
            else None
        ),
        trace_event_id=TRACE_EVENT_ID if invocation_state is not None else None,
        trace_event_sequence=7 if invocation_state is not None else None,
        execution_profile=(
            AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE if has_memory_metadata else None
        ),
        agent_provider_plugin_id="agent.plugin" if has_memory_metadata else None,
        model_provider_plugin_id="model.plugin" if has_memory_metadata else None,
        binding_schema_id=(
            AGENT_RUN_MEMORY_AWARE_BINDING_SCHEMA_ID if has_memory_metadata else None
        ),
        binding_digest="sha256:" + "a" * 64 if has_memory_metadata else None,
        authority_scope_schema_id=(
            AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID if has_memory_metadata else None
        ),
        authority_scope_digest="sha256:" + "b" * 64 if has_memory_metadata else None,
        model_authority_scope_schema_id=(
            MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID if has_memory_metadata else None
        ),
        model_authority_scope_digest=("sha256:" + "c" * 64 if has_memory_metadata else None),
        runtime_requirement_digest=("sha256:" + "d" * 64 if has_memory_metadata else None),
        memory_recall_lanes=(
            _lanes(
                memory_recall,
                role=AGENT_RUN_MEMORY_RECALL_PROVIDER_ROLE,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            )
            if has_memory_metadata
            else None
        ),
        memory_observe_lanes=(
            _lanes(
                memory_observe,
                role=AGENT_RUN_MEMORY_OBSERVE_PROVIDER_ROLE,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            )
            if has_memory_metadata
            else None
        ),
    )


def _pre_lifecycle_failure_projection() -> MemoryAwareAgentRunCommandProjection:
    return replace(
        _projection(result_state="failed"),
        result_reason="exact agent run authority is required.",
        idempotency_failure_reason="admission_denied",
        invocation_state="admission_denied",
        invocation_reason="exact agent run authority is required.",
        job_id=None,
        run_id=None,
        move_id=None,
        child_model_invocation_id=None,
        trace_event_id=None,
        trace_event_sequence=None,
        execution_profile=None,
        agent_provider_plugin_id=None,
        model_provider_plugin_id=None,
        binding_schema_id=None,
        binding_digest=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        model_authority_scope_schema_id=None,
        model_authority_scope_digest=None,
        runtime_requirement_digest=None,
        memory_recall_lanes=None,
        memory_observe_lanes=None,
    )


def _lanes(
    selections: tuple[MemoryAwareAgentRunSelection, ...],
    *,
    role: str,
    capability_name: str,
) -> tuple[MemoryAwareAgentRunLaneProjection, ...]:
    return tuple(
        MemoryAwareAgentRunLaneProjection(
            role=role,
            capability_name=capability_name,
            provider_id=selection.provider_id,
            provider_plugin_id=f"plugin.{selection.provider_id}",
            participant_ordinal=ordinal,
            participant_required=selection.required,
            memory_scope_digest="sha256:" + f"{ordinal + 1:x}" * 64,
            binding_schema_id=f"{capability_name}.binding.v1",
            binding_digest="sha256:" + f"{ordinal + 3:x}" * 64,
            authority_scope_schema_id=f"{capability_name}.authority_scope.v1",
            authority_scope_digest="sha256:" + f"{ordinal + 5:x}" * 64,
        )
        for ordinal, selection in enumerate(selections)
    )


if __name__ == "__main__":
    unittest.main()
