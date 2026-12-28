"""Private closed-payload validation for ADR-125 transient Run plans."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    AgentRunSequentialResponseConstructionDisplay,
    agent_run_sequential_response_construction_display_digest,
    parse_agent_run_sequential_response_construction_display,
    parse_agent_run_sequential_response_construction_selection,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    _DISPLAYED_PLAN_FIELDS as _V1_DISPLAYED_PLAN_FIELDS,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    _MEMORY_PREPARE_FIELDS,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    _PREPARE_REQUEST_FIELDS as _V1_PREPARE_REQUEST_FIELDS,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
    SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
    SequentialRunChallengeValidationError,
    _authority_scope,
    _command_origin,
    _validate_agent_request,
    _validate_computer_delegation_fields,
    _validate_displayed_execution_fields,
    _validate_memory_group,
    _validate_presenter_shape,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    canonical_limit,
    exact_object,
    freeze,
    literal,
    optional_uuid,
    profile,
    sha256,
    strict_json_snapshot,
    text,
    uuid,
)
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL

SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID = (
    "agent.run.prepare_request.sequential_trusted_host.v2"
)
SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID = (
    "agent.run.plan.sequential_trusted_host.v2"
)
SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID = "agent.run.warning.trusted_host_delegation.v2"
SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PLAN_COMMITMENT_PROTOCOL = (
    "agent.run.plan_commitment.hmac_sha256.v2"
)

SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT = (
    "WARNING: This agent Run may choose and execute future host-mediated commands. "
    "A predicate marked run_delegated permits matching commands without asking "
    "again; a predicate marked per_operation requires exact command approval before "
    "execution. Commands run as the displayed current-user principal on this trusted "
    "host with no isolation. One allowed shell command can read, change, or delete "
    "files, use the network, launch persistent descendants, or have effects far "
    "larger than the finite allowance. The selected agent plugin is trusted same-user "
    "code and is not sandboxed; it can access files, networks, credentials, and "
    "processes directly outside these callbacks, predicates, and allowance. The "
    "working directory, expiry, cancellation, allowance, and approval are not "
    "containment or rollback. Command output may contain sensitive data. Every "
    "bounded validated computer response is returned automatically to the selected "
    "agent without another approval while the exact callback remains live and the "
    "Run has not been revoked; cancellation can suppress delivery after recording "
    "the known outcome. The agent may send any delivered output to the displayed "
    "model and egress target or include it in the transient result returned to the "
    "local operator. Core does not inspect, classify, or redact that content. In "
    "bound Memory mode, the displayed Memory plugin receives the original input and "
    "may retain it under its sealed policy after a known terminal outcome; disabled "
    "mode binds and invokes no Memory. Review every field before approving. "
    "After a successful Run, the host will pass the transient response candidate "
    "through the displayed response operators in their displayed order before the "
    "mandatory host disclosure gate. Each operator receives the entire current "
    "candidate. These operators execute as trusted same-user code in the local host "
    "process with no containment; although this contract grants no nested effect "
    "authority, they may use ambient operating-system access outside it. Before a "
    "terminal release disposition, a denial, failure, invalid result, authority loss, "
    "or uncertainty releases no raw or last-good response and is not retried. The "
    "gate and operators do not guarantee detection, redaction, or safety. Review "
    "every operator, order, and final sink before approving."
)

_PREPARE_REQUEST_FIELDS = _V1_PREPARE_REQUEST_FIELDS | {"response_construction_selection"}
_DISPLAYED_PLAN_FIELDS = _V1_DISPLAYED_PLAN_FIELDS | {
    "response_construction",
    "response_construction_display_digest",
}


def validate_sequential_run_response_construction_prepare_request_payload(
    value: Any,
) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "response-construction prepare request"),
        _PREPARE_REQUEST_FIELDS,
        "response-construction prepare request",
    )
    _schema_v2(
        payload,
        SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    )
    for field_name in ("agent_provider_id", "model_provider_id", "model_id"):
        text(field_name, payload[field_name])
    optional_uuid("presenter_session_id", payload["presenter_session_id"])
    _validate_memory_group(payload, fields=_MEMORY_PREPARE_FIELDS)
    uuid("resource_reference", payload["resource_reference"])
    _validate_computer_delegation_fields(payload)
    payload["request"] = _validate_agent_request(payload["request"])
    payload["response_construction_selection"] = (
        parse_agent_run_sequential_response_construction_selection(
            payload["response_construction_selection"]
        ).payload
    )
    canonical_limit(
        payload,
        maximum=SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
        label="response-construction prepare request",
    )
    return freeze(payload)


def validate_sequential_run_response_construction_displayed_plan_payload(
    value: Any,
) -> Mapping[str, Any]:
    payload = exact_object(
        strict_json_snapshot(value, "response-construction displayed plan"),
        _DISPLAYED_PLAN_FIELDS,
        "response-construction displayed plan",
    )
    _schema_v2(
        payload,
        SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    )
    profile(payload)
    for field_name in ("challenge_id", "invocation_id", "host_generation_id"):
        uuid(field_name, payload[field_name])
    literal("command_name", payload["command_name"], SEQUENTIAL_RUN_COMMAND_NAME)
    origin = _command_origin(payload["command_origin"])
    literal("actor_id", payload["actor_id"], SEQUENTIAL_RUN_ACTOR_ID)
    _authority_scope(payload["authority_scope"])
    _validate_presenter_shape(payload)
    literal(
        "warning_id",
        payload["warning_id"],
        SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
    )
    _validate_displayed_execution_fields(payload)
    literal("request_schema_id", payload["request_schema_id"], AGENT_RUN_REQUEST_SCHEMA_ID)
    payload["request"] = _validate_agent_request(payload["request"])
    display = parse_agent_run_sequential_response_construction_display(
        payload["response_construction"]
    )
    _validate_origin_sink(origin, display)
    payload["response_construction"] = display.payload
    digest = sha256(
        "response_construction_display_digest",
        payload["response_construction_display_digest"],
    )
    if digest != agent_run_sequential_response_construction_display_digest(display):
        raise SequentialRunChallengeValidationError(
            "response construction display digest does not match its display."
        )
    canonical_limit(
        {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": (SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PLAN_COMMITMENT_PROTOCOL),
            "plan": payload,
        },
        maximum=SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES,
        label="response-construction displayed plan envelope",
    )
    return freeze(payload)


def _schema_v2(payload: Mapping[str, Any], schema_id: str) -> None:
    literal("schema_id", payload["schema_id"], schema_id)
    literal("schema_version", payload["schema_version"], 2)


def _validate_origin_sink(
    origin: str,
    display: AgentRunSequentialResponseConstructionDisplay,
) -> None:
    expected = {
        "local.cli": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID,
        "local.http": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    }[origin]
    if display.payload["sink_adapter_id"] != expected:
        raise SequentialRunChallengeValidationError(
            "command origin and response construction sink adapter differ."
        )
