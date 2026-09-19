"""Test-only terminal disclosure adapter for the response-flow experiment.

This package-excluded module is feasibility evidence, not a Branespace wire
contract or production presenter.  It deliberately gives transformed output a
distinct ``test.flow.*`` identity instead of pretending that it remains the
closed ADR-123 command-result value.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
    serialize_agent_run_sequential_command_result,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.surfaces.http.features.agents.agent_runs.sequential.execution_schemas import (
    SequentialRunStartResultResponse,
)
from tests.system.information_flows.response_flow_experiment import (
    PreparedResponseFlow,
    PublicTextSubject,
    ResponseFlowResult,
)

PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID = "test.flow.public_response_disclosure.v1"

# Capture the real classmethod before a focused test replaces the public seam.
# The exact ADR-123 HTTP value produced by this validator is deliberately never
# returned from the disclosure adapter.
_validate_http_start_result = SequentialRunStartResultResponse.from_domain


class ResponseDisclosureWithheld(RuntimeError):
    """A fixed, content-free refusal to emit either the source or a candidate."""

    def __init__(self) -> None:
        super().__init__("public_response_disclosure_withheld")


class PublicResponseDisclosure(BaseModel):
    """One distinct test-only value approved for a terminal public sink."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_id: Literal["test.flow.public_response_disclosure.v1"] = (
        PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID
    )
    schema_version: Literal[1] = 1
    state: Literal["released"] = "released"
    source_command_result_schema_id: str
    source_command_result_schema_version: int
    source_response_schema_id: str
    source_response_schema_version: int
    challenge_id: str
    invocation_id: str
    job_id: str
    run_id: str
    flow_plan_digest: str
    final_generation: int
    blocks: tuple[str, ...] = Field(repr=False)

    def __repr__(self) -> str:
        return "<test public response disclosure: content redacted>"

    def __str__(self) -> str:
        return "test public response disclosure (content redacted)"


def successful_command_result_fixture(text: str) -> AgentRunSequentialCommandResult:
    """Construct one exact successful ADR-123 value for the sink proof."""

    return parse_agent_run_sequential_command_result(
        {
            "schema_id": "agent.run.sequential.command_result.v1",
            "schema_version": 1,
            "state": "succeeded",
            "lifecycle_present": True,
            "challenge_id": "00000000-0000-4000-8000-000000000001",
            "invocation_id": "00000000-0000-4000-8000-000000000002",
            "job_id": "00000000-0000-4000-8000-000000000003",
            "run_id": "00000000-0000-4000-8000-000000000004",
            "delegation_id": "00000000-0000-4000-8000-000000000005",
            "reason_code": None,
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": "00000000-0000-4000-8000-000000000003",
                "run_id": "00000000-0000-4000-8000-000000000004",
                "move_count": 0,
                "final_move_id": None,
                "output": [{"type": "text", "text": text}],
            },
            "observation_lane_state": "disabled",
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


def present_public_response_disclosure(
    command_result: AgentRunSequentialCommandResult,
    *,
    prepared_flow: PreparedResponseFlow,
) -> PublicResponseDisclosure:
    """Validate ADR-123, run the sealed flow, and return only approved ``Xn``.

    The exact source command result is serialized before ``X0`` may be yielded.
    It is serialized again after evaluation to prove that the experiment did
    not mutate either the result or its exact response payload.  Every invalid,
    failed, or withheld path collapses to one content-free exception; there is
    intentionally no source-response fallback.
    """

    try:
        exact = revalidate_agent_run_sequential_command_result(command_result)
        if exact is not command_result:
            raise TypeError
        source_response = exact.response
        source_wire = canonical_json_bytes(serialize_agent_run_sequential_command_result(exact))
        if type(prepared_flow) is not PreparedResponseFlow:
            raise TypeError
        if (
            exact.state is not AgentRunSequentialCommandResultState.SUCCEEDED
            or source_response is None
        ):
            raise TypeError

        evaluated = prepared_flow.evaluate()

        if exact.response is not source_response:
            raise TypeError
        revalidated = revalidate_agent_run_sequential_command_result(exact)
        if revalidated is not exact:
            raise TypeError
        if (
            canonical_json_bytes(serialize_agent_run_sequential_command_result(revalidated))
            != source_wire
        ):
            raise TypeError
        if (
            type(evaluated) is not ResponseFlowResult
            or evaluated.state != "released"
            or type(evaluated.released_subject) is not PublicTextSubject
            or type(evaluated.final_generation) is not int
        ):
            raise TypeError
        if not all(
            type(value) is str
            for value in (
                exact.challenge_id,
                exact.invocation_id,
                exact.job_id,
                exact.run_id,
            )
        ):
            raise TypeError

        return PublicResponseDisclosure(
            source_command_result_schema_id=exact.schema_id,
            source_command_result_schema_version=exact.schema_version,
            source_response_schema_id=source_response.payload["schema_id"],
            source_response_schema_version=source_response.payload["schema_version"],
            challenge_id=exact.challenge_id,
            invocation_id=exact.invocation_id,
            job_id=exact.job_id,
            run_id=exact.run_id,
            flow_plan_digest=prepared_flow.plan.plan_digest,
            final_generation=evaluated.final_generation,
            blocks=evaluated.released_subject.blocks,
        )
    except ResponseDisclosureWithheld:
        raise
    except Exception:
        raise ResponseDisclosureWithheld from None


def make_cli_disclosure_serializer(
    prepared_flow: PreparedResponseFlow,
) -> Callable[[AgentRunSequentialCommandResult], Mapping[str, Any]]:
    """Bind a one-shot flow to the CLI serializer-shaped injection seam."""

    def serialize(
        command_result: AgentRunSequentialCommandResult,
    ) -> Mapping[str, Any]:
        return present_public_response_disclosure(
            command_result,
            prepared_flow=prepared_flow,
        ).model_dump(mode="json")

    return serialize


def make_http_disclosure_from_domain(
    prepared_flow: PreparedResponseFlow,
) -> Callable[[AgentRunSequentialCommandResult], PublicResponseDisclosure]:
    """Bind a one-shot flow to the HTTP ``from_domain`` injection seam."""

    def from_domain(
        command_result: AgentRunSequentialCommandResult,
    ) -> PublicResponseDisclosure:
        try:
            exact_http_value = _validate_http_start_result(command_result)
            if type(exact_http_value) is not SequentialRunStartResultResponse:
                raise TypeError
        except Exception:
            raise ResponseDisclosureWithheld from None
        return present_public_response_disclosure(
            command_result,
            prepared_flow=prepared_flow,
        )

    return from_domain
