"""Trusted controlling-terminal presenter for an ADR-125 initial Run plan."""

from __future__ import annotations

from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    _render_scalar_tree,
)
from branespace.app.services.computer_executions.approvals.rendering import (
    render_trusted_presenter_field,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT,
    SequentialRunResponseConstructionPrepareResult,
    parse_sequential_run_response_construction_prepare_result,
    sequential_run_response_construction_cli_approval_phrase,
)


class LocalSequentialRunResponseConstructionInitialChallengePresenter:
    """Render one exact v2 plan and read only its exact approval phrase."""

    __slots__ = ()

    def present(
        self,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
    ) -> bool:
        display_bytes, expected_phrase = (
            render_sequential_run_response_construction_initial_challenge(prepare_result)
        )
        with open_local_computer_execution_controlling_terminal() as terminal:
            approved = terminal.present_and_confirm_prepared(
                display_bytes=display_bytes,
                expected_phrase=expected_phrase,
            )
        if type(approved) is not bool:
            raise TypeError("controlling-terminal approval result is invalid.")
        return approved


def render_sequential_run_response_construction_initial_challenge(
    prepare_result: SequentialRunResponseConstructionPrepareResult,
) -> tuple[bytes, bytes]:
    """Render every v2 plan and safe-descriptor scalar as printable ASCII."""

    exact = _revalidate_prepare_result(prepare_result)
    plan = exact.plan.payload
    construction = plan["response_construction"]
    descriptor = exact.challenge_packet.safe_computer_resource_descriptor.payload
    phrase = sequential_run_response_construction_cli_approval_phrase(exact.plan_commitment)
    expected_phrase = phrase.encode("ascii")

    memory_mode = plan["memory_mode"]
    if type(memory_mode) is not str or memory_mode not in {"disabled", "bound"}:
        raise TypeError("displayed Memory mode is invalid.")
    lines = [
        SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT.encode("ascii"),
        f"Memory: {memory_mode}".encode("ascii"),
    ]
    lines.extend(_render_scalar_tree("plan", plan))
    lines.extend(_render_scalar_tree("safe_computer_descriptor", descriptor))
    lines.extend(
        (
            render_trusted_presenter_field(
                "automatic_computer_result_destination",
                plan["computer_output_flow_id"],
            ),
            render_trusted_presenter_field(
                "response_construction_gate",
                construction["gate_id"],
            ),
            render_trusted_presenter_field(
                "public_response_sink_contract",
                construction["sink_contract_id"],
            ),
            render_trusted_presenter_field(
                "public_response_sink_adapter",
                construction["sink_adapter_id"],
            ),
            render_trusted_presenter_field(
                "public_response_command_result_schema",
                construction["command_result_schema_id"],
            ),
            render_trusted_presenter_field(
                "plan_commitment",
                exact.plan_commitment,
            ),
            render_trusted_presenter_field("fingerprint", exact.fingerprint),
            render_trusted_presenter_field("approval_phrase", phrase),
        )
    )
    display = b"\n".join(lines) + b"\n"
    if not display.isascii() or b"challenge_token" in display:
        raise ValueError("initial response-construction Run presenter output is unsafe.")
    return display, expected_phrase


def _revalidate_prepare_result(
    value: object,
) -> SequentialRunResponseConstructionPrepareResult:
    if type(value) is not SequentialRunResponseConstructionPrepareResult:
        raise TypeError("initial response-construction Run prepare result is not exact.")
    snapshot = parse_sequential_run_response_construction_prepare_result(
        value.to_transport_payload()
    )
    if snapshot.to_transport_payload() != value.to_transport_payload():
        raise TypeError("initial response-construction Run prepare result failed exact readback.")
    return value


__all__ = (
    "LocalSequentialRunResponseConstructionInitialChallengePresenter",
    "render_sequential_run_response_construction_initial_challenge",
)
