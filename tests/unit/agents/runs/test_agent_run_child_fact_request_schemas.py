from __future__ import annotations

import unittest
from types import SimpleNamespace

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_NONE,
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    PROVIDER_CLASS_DETERMINISTIC_TEST,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.agent_runs.child_facts import (
    _single_started_event,
    _single_terminal_event,
)

_AGENT_PLUGIN_ID = "ai.example.agent"
_MODEL_PLUGIN_ID = "ai.example.model"
_MODEL_PROVIDER_ID = "ai.example.model.default"
_MODEL_ID = "example-model"
_CHILD_INVOCATION_ID = "11111111-1111-4111-8111-111111111111"

_PROFILE_REQUEST_SCHEMAS = (
    (
        AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
        MODEL_INFER_REQUEST_SCHEMA_ID,
    ),
    (
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
        MODEL_INFER_REQUEST_SCHEMA_ID,
    ),
    (
        AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
        MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ),
    (
        AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ),
)


class AgentRunChildFactRequestSchemaTests(unittest.TestCase):
    def test_started_fact_requires_the_profile_request_schema(self) -> None:
        for execution_profile, expected_schema in _PROFILE_REQUEST_SCHEMAS:
            with self.subTest(execution_profile=execution_profile):
                parent, authority_scope = _parent(execution_profile)
                errors: list[str] = []
                event, payload = _single_started_event(
                    (_started_event(expected_schema, authority_scope=authority_scope),),
                    parent=parent,
                    child_invocation_id=_CHILD_INVOCATION_ID,
                    errors=errors,
                )
                self.assertIsNotNone(event)
                self.assertIsNotNone(payload)
                self.assertEqual(errors, [])

                errors = []
                event, payload = _single_started_event(
                    (
                        _started_event(
                            _other_request_schema(expected_schema),
                            authority_scope=authority_scope,
                        ),
                    ),
                    parent=parent,
                    child_invocation_id=_CHILD_INVOCATION_ID,
                    errors=errors,
                )
                self.assertIsNone(event)
                self.assertIsNone(payload)
                self.assertEqual(
                    errors,
                    ["model started identities or metadata are invalid."],
                )

    def test_terminal_fact_requires_the_profile_request_schema(self) -> None:
        for execution_profile, expected_schema in _PROFILE_REQUEST_SCHEMAS:
            with self.subTest(execution_profile=execution_profile):
                parent, authority_scope = _parent(execution_profile)
                errors: list[str] = []
                event, payload = _single_terminal_event(
                    (_terminal_event(expected_schema, authority_scope=authority_scope),),
                    parent=parent,
                    child_invocation_id=_CHILD_INVOCATION_ID,
                    started_payload=None,
                    errors=errors,
                )
                self.assertIsNotNone(event)
                self.assertIsNotNone(payload)
                self.assertEqual(errors, [])

                errors = []
                event, payload = _single_terminal_event(
                    (
                        _terminal_event(
                            _other_request_schema(expected_schema),
                            authority_scope=authority_scope,
                        ),
                    ),
                    parent=parent,
                    child_invocation_id=_CHILD_INVOCATION_ID,
                    started_payload=None,
                    errors=errors,
                )
                self.assertIsNone(event)
                self.assertIsNone(payload)
                self.assertEqual(
                    errors,
                    ["model terminal identities or metadata are invalid."],
                )


def _parent(execution_profile: str) -> tuple[SimpleNamespace, ModelInferenceAuthorityScope]:
    authority_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=_MODEL_PROVIDER_ID,
        provider_plugin_id=_MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
        model_id=_MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_NONE,
        connection_type_id=None,
    )
    return (
        SimpleNamespace(
            execution_profile=execution_profile,
            job_metadata={
                "initiator": AgentRunInitiator.for_local_operator(
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN
                ).payload,
                "agent_provider_plugin_id": _AGENT_PLUGIN_ID,
            },
            move_metadata={
                "model_provider_id": _MODEL_PROVIDER_ID,
                "model_provider_plugin_id": _MODEL_PLUGIN_ID,
                "selected_model_id": _MODEL_ID,
                "model_authority_scope_digest": authority_scope.digest,
            },
        ),
        authority_scope,
    )


def _started_event(
    request_schema_id: str,
    *,
    authority_scope: ModelInferenceAuthorityScope,
) -> Event:
    return Event(
        sequence=1,
        id=f"started-{request_schema_id}",
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=_AGENT_PLUGIN_ID,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_invocation_started_payload(
            invocation_id=_CHILD_INVOCATION_ID,
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            caller_plugin_id=_AGENT_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            selected_provider_id=_MODEL_PROVIDER_ID,
            selected_provider_plugin_id=_MODEL_PLUGIN_ID,
            selected_model_id=_MODEL_ID,
            request_schema_id=request_schema_id,
            response_schema_id=MODEL_INFER_RESPONSE_SCHEMA_ID,
            provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
            data_egress_class=DATA_EGRESS_CLASS_NONE,
            connection_type_id=None,
            authority_scope_schema_id=MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=authority_scope.digest,
            payload_persisted=False,
            response_data_persisted=False,
        ),
        created_at="2026-08-24T00:00:00Z",
    )


def _terminal_event(
    request_schema_id: str,
    *,
    authority_scope: ModelInferenceAuthorityScope,
) -> Event:
    return Event(
        sequence=2,
        id=f"terminal-{request_schema_id}",
        event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        actor_id=_AGENT_PLUGIN_ID,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=model_invocation_terminal_payload(
            invocation_id=_CHILD_INVOCATION_ID,
            caller_plugin_id=_AGENT_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            selected_provider_id=_MODEL_PROVIDER_ID,
            selected_provider_plugin_id=_MODEL_PLUGIN_ID,
            selected_model_id=_MODEL_ID,
            request_schema_id=request_schema_id,
            response_schema_id=MODEL_INFER_RESPONSE_SCHEMA_ID,
            provider_class=PROVIDER_CLASS_DETERMINISTIC_TEST,
            data_egress_class=DATA_EGRESS_CLASS_NONE,
            connection_type_id=None,
            authority_scope_schema_id=MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=authority_scope.digest,
            terminal_state="completed",
            terminal_reason=MODEL_RESPONSE_VALID_REASON,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
            usage_summary={},
            provider_trace_summary={},
            payload_persisted=False,
            response_data_persisted=False,
        ),
        created_at="2026-08-24T00:00:01Z",
    )


def _other_request_schema(request_schema_id: str) -> str:
    if request_schema_id == MODEL_INFER_REQUEST_SCHEMA_ID:
        return MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
    return MODEL_INFER_REQUEST_SCHEMA_ID


if __name__ == "__main__":
    unittest.main()
