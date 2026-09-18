from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunProviderResult,
    AgentRunRequest,
    validate_agent_run_authority_scope_payload,
    validate_agent_run_binding_payload,
    validate_agent_run_response_payload,
    validate_agent_run_runtime_requirement_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_failure_closure_payload,
    agent_run_job_metadata_payload,
    agent_run_model_inference_intent_payload,
    agent_run_model_inference_relation_participants,
    agent_run_move_metadata_payload,
    parse_agent_run_failure_closure_payload,
    parse_agent_run_job_metadata_payload,
    parse_agent_run_model_inference_intent_payload,
    parse_agent_run_move_metadata_payload,
    validate_agent_run_narrowed_model_request_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_AGENT_PROVIDER_CLASS,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
)

RUNTIME_REQUIREMENT_DIGEST = (
    "sha256:e3d0f7585205bbd27f4e6d81e4f9f7857c22679720089042b970d7a893339057"
)
MODEL_AUTHORITY_SCOPE_DIGEST = (
    "sha256:b6b298a99b1e363db14b292bc8743f73af145aeb48fd823fa7aa9cb61ff30940"
)
BINDING_DIGEST = "sha256:6590ac83deaa5a46349a15b686c1910e2ff1c87de6cdf297561bd77d580fc15b"
AGENT_AUTHORITY_SCOPE_DIGEST = (
    "sha256:55ffdfe59e73aed0d97e2d49a37ee0fb6fb8147050df6f2c04df3100b9d1db70"
)


def closed_contract_cases() -> tuple[
    tuple[
        str,
        Callable[[Any], object],
        dict[str, Any],
        frozenset[str],
        dict[str, Any],
    ],
    ...,
]:
    request = valid_request_payload()
    provider_result = valid_provider_result_payload()
    response = valid_response_payload()
    requirement = golden_runtime_requirement_payload()
    binding = golden_binding_payload()
    authority = golden_agent_authority_scope_payload()
    job = dict(valid_job_metadata_payload())
    move = dict(valid_move_metadata_payload())
    intent = dict(valid_intent_payload())
    failure = dict(valid_failure_payload())
    narrowed = {
        "schema_version": 1,
        "input": [{"type": "text", "text": "prompt"}],
        "metadata": {},
    }
    return (
        (
            "request",
            AgentRunRequest.from_payload,
            request,
            frozenset(("schema_version", "goal")),
            {"schema_version": True, "goal": {}, "metadata": []},
        ),
        (
            "provider_result",
            AgentRunProviderResult.from_payload,
            provider_result,
            frozenset(provider_result),
            {"schema_version": True, "output": {}},
        ),
        (
            "response",
            validate_agent_run_response_payload,
            response,
            frozenset(response),
            {
                "schema_version": True,
                "job_id": 7,
                "run_id": 7,
                "move_id": 7,
                "output": {},
            },
        ),
        (
            "runtime_requirement",
            validate_agent_run_runtime_requirement_payload,
            requirement,
            frozenset(requirement),
            {key: wrong_json_type(value) for key, value in requirement.items()},
        ),
        (
            "binding",
            validate_agent_run_binding_payload,
            binding,
            frozenset(binding),
            {key: wrong_json_type(value) for key, value in binding.items()},
        ),
        (
            "authority_scope",
            validate_agent_run_authority_scope_payload,
            authority,
            frozenset(authority),
            {key: wrong_json_type(value) for key, value in authority.items()},
        ),
        (
            "job_metadata",
            parse_agent_run_job_metadata_payload,
            job,
            frozenset(job),
            {key: wrong_json_type(value) for key, value in job.items()},
        ),
        (
            "move_metadata",
            parse_agent_run_move_metadata_payload,
            move,
            frozenset(move),
            {key: wrong_json_type(value) for key, value in move.items()},
        ),
        (
            "model_intent",
            parse_agent_run_model_inference_intent_payload,
            intent,
            frozenset(intent),
            {key: wrong_json_type(value) for key, value in intent.items()},
        ),
        (
            "failure_closure",
            parse_agent_run_failure_closure_payload,
            failure,
            frozenset(failure),
            {key: wrong_json_type(value) for key, value in failure.items()},
        ),
        (
            "narrowed_model_request",
            validate_agent_run_narrowed_model_request_payload,
            narrowed,
            frozenset(("schema_version", "input")),
            {"schema_version": True, "input": {}, "metadata": []},
        ),
    )


def valid_request_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "goal": [
            {"type": "text", "text": "achieve the goal"},
            {"type": "text", "text": "respect the boundary"},
        ],
        "metadata": {},
    }


def valid_provider_result_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "output": [
            {"type": "text", "text": "bounded output"},
            {"type": "text", "text": "second block"},
        ],
    }


def valid_response_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "job_id": "job-1",
        "run_id": "run-1",
        "move_id": "move-1",
        "output": [{"type": "text", "text": "bounded output"}],
    }


def golden_runtime_requirement_payload() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.runtime_requirement.v1",
        "schema_version": 1,
        "provider_id": "ai.example.agent.default",
        "provider_plugin_id": "ai.example.agent",
        "execution_profile": "agent.run.single_move.model_only.v1",
        "required_model_role": "agent.run.model_provider",
        "required_capability": "model.infer",
        "accepted_bound_model_callback_attempts": 1,
    }


def golden_model_authority_scope_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "provider": {
            "provider_id": "ai.example.model.default",
            "provider_plugin_id": "ai.example.model",
            "provider_class": "cloud_api",
        },
        "model": {"model_id": "example-model-1"},
        "data_egress": {"class": "external_provider"},
        "connection": {"connection_type_id": None},
    }


def golden_binding_payload() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.binding.v1",
        "schema_version": 1,
        "execution_profile": "agent.run.single_move.model_only.v1",
        "agent_provider": {
            "role": "agent.run.agent_provider",
            "provider_id": "ai.example.agent.default",
            "provider_plugin_id": "ai.example.agent",
            "capability_name": "agent.run",
            "risk_class": "high",
            "activated_manifest_digest": "sha256:" + ("1" * 64),
        },
        "model_provider": {
            "role": "agent.run.model_provider",
            "provider_id": "ai.example.model.default",
            "provider_plugin_id": "ai.example.model",
            "capability_name": "model.infer",
            "risk_class": "high",
            "activated_manifest_digest": "sha256:" + ("2" * 64),
            "provider_class": "cloud_api",
            "data_egress_class": "external_provider",
            "connection_type_id": None,
        },
        "selected_model_id": "example-model-1",
        "model_authority_scope_digest": MODEL_AUTHORITY_SCOPE_DIGEST,
        "runtime_requirement_digest": RUNTIME_REQUIREMENT_DIGEST,
    }


def golden_agent_authority_scope_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "agent_provider": {
            "provider_id": "ai.example.agent.default",
            "provider_plugin_id": "ai.example.agent",
            "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
            "direct_egress_class": "none",
        },
        "execution_profile": "agent.run.single_move.model_only.v1",
        "model_authority_scope": golden_model_authority_scope_payload(),
        "binding_digest": BINDING_DIGEST,
    }


def valid_job_metadata_payload() -> Mapping[str, Any]:
    return agent_run_job_metadata_payload(
        agent_run_invocation_id="agent-invocation-1",
        caller_plugin_id="caller.plugin",
        agent_provider_id="agent.default",
        agent_provider_plugin_id="agent.plugin",
        binding_digest=BINDING_DIGEST,
        agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
    )


def valid_move_metadata_payload() -> Mapping[str, Any]:
    return agent_run_move_metadata_payload(
        agent_run_invocation_id="agent-invocation-1",
        agent_provider_id="agent.default",
        agent_provider_plugin_id="agent.plugin",
        model_provider_id="model.default",
        model_provider_plugin_id="model.plugin",
        selected_model_id="model-1",
        binding_digest=BINDING_DIGEST,
        model_authority_scope_digest=MODEL_AUTHORITY_SCOPE_DIGEST,
    )


def valid_intent_payload() -> Mapping[str, Any]:
    return agent_run_model_inference_intent_payload(
        agent_run_invocation_id="agent-invocation-1",
        child_model_invocation_id="model-invocation-1",
        job_id="job-1",
        run_id="run-1",
        move_id="move-1",
        caller_plugin_id="caller.plugin",
        agent_provider_id="agent.default",
        agent_provider_plugin_id="agent.plugin",
        model_provider_id="model.default",
        model_provider_plugin_id="model.plugin",
        selected_model_id="model-1",
        binding_digest=BINDING_DIGEST,
        agent_authority_scope_digest=AGENT_AUTHORITY_SCOPE_DIGEST,
        model_authority_scope_digest=MODEL_AUTHORITY_SCOPE_DIGEST,
    )


def valid_failure_payload(**overrides: Any) -> Mapping[str, Any]:
    values = {
        "agent_run_invocation_id": "agent-invocation-1",
        "job_id": "job-1",
        "run_id": "run-1",
        "move_id": "move-1",
        "caller_plugin_id": "caller.plugin",
        "agent_provider_id": "agent.default",
        "agent_provider_plugin_id": "agent.plugin",
        "model_provider_id": "model.default",
        "model_provider_plugin_id": "model.plugin",
        "selected_model_id": "model-1",
        "binding_digest": BINDING_DIGEST,
        "agent_authority_scope_digest": AGENT_AUTHORITY_SCOPE_DIGEST,
        "model_authority_scope_digest": MODEL_AUTHORITY_SCOPE_DIGEST,
        "failure_reason_code": "bound_model_failed",
        "model_intent_recorded": True,
        "model_relation_recorded": True,
        "outer_trace_recorded": True,
    }
    values.update(overrides)
    return agent_run_failure_closure_payload(**values)


def valid_relation_participants() -> tuple[RelationParticipant, ...]:
    return agent_run_model_inference_relation_participants(
        move_id="move-1",
        model_inference_intent_event_id="intent-event-1",
        model_invocation_started_event_id="started-event-1",
        model_invocation_terminal_event_id="terminal-event-1",
        model_inference_trace_event_id="trace-event-1",
    )


def wrong_json_type(value: Any) -> Any:
    if type(value) is bool:
        return 0
    if type(value) is int:
        return True
    if isinstance(value, str):
        return 7
    if isinstance(value, list):
        return {}
    if isinstance(value, dict):
        return []
    if value is None:
        return 7
    raise AssertionError(f"no wrong type fixture for {type(value)!r}")


def independent_digest(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        payload,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"
