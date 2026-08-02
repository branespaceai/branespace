"""Controlling-terminal presenter for one ADR-123 operation approval."""

from __future__ import annotations

from branespace.app.runtime.computer_execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.services.computer_executions.trusted_presenter_rendering import (
    render_trusted_presenter_field,
)
from branespace.kernel.domain.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPacket,
)

_TRUSTED_HOST_WARNING = (
    "WARNING: This command will run with your current user account on this trusted "
    "host. It can read, change, or delete files and use the network. Branespace does "
    "not isolate it or guarantee that child processes or side effects stop. Review "
    "every field before approving."
)


class LocalSequentialComputerOperationApprovalPresenter:
    """Render one exact packet on the verified local controlling terminal."""

    __slots__ = ()

    def present(self, packet: SequentialComputerOperationApprovalPacket) -> bool:
        display_bytes, expected_phrase = render_sequential_computer_operation_approval(packet)
        try:
            with open_local_computer_execution_controlling_terminal() as terminal:
                return terminal.present_and_confirm_prepared(
                    display_bytes=display_bytes,
                    expected_phrase=expected_phrase,
                )
        except ComputerExecutionControllingTerminalInputError:
            return False


def render_sequential_computer_operation_approval(
    packet: SequentialComputerOperationApprovalPacket,
) -> tuple[bytes, bytes]:
    """Render every safe plan scalar and the exact ``execute`` phrase."""

    exact = _revalidate_packet(packet)
    plan = exact.plan.payload
    request = exact.plan.request
    expected_phrase = f"execute {exact.fingerprint}".encode("ascii")
    fields = (
        ("approval_id", plan["approval_id"]),
        ("invocation_id", plan["invocation_id"]),
        ("job_id", plan["job_id"]),
        ("run_id", plan["run_id"]),
        ("delegation_id", plan["delegation_id"]),
        ("worker_generation_id", plan["worker_generation_id"]),
        ("callback_ordinal", str(plan["callback_ordinal"])),
        ("predicate_ordinal", str(plan["predicate_ordinal"])),
        ("approval_requirement", plan["approval_requirement"]),
        (
            "expected_delegation_revision",
            str(plan["expected_delegation_revision"]),
        ),
        ("operation_id", plan["operation_id"]),
        (
            "prospective_allowance_ordinal",
            str(plan["prospective_allowance_ordinal"]),
        ),
        ("operation_request_commitment", plan["operation_request_commitment"]),
        ("resource_reference", plan["resource_reference"]),
        ("principal_class", plan["principal_class"]),
        ("computer_output_flow_id", plan["computer_output_flow_id"]),
        (
            "presenter_session_id",
            "null" if plan["presenter_session_id"] is None else plan["presenter_session_id"],
        ),
        ("presenter_nonce", plan["presenter_nonce"]),
        ("issued_at", plan["issued_at"]),
        ("expires_at", plan["expires_at"]),
        ("executable", request.executable),
        ("cwd", request.cwd),
    )
    lines = [_TRUSTED_HOST_WARNING.encode("ascii")]
    lines.extend(render_trusted_presenter_field(label, value) for label, value in fields)
    lines.extend(
        render_trusted_presenter_field(f"argument[{index}]", argument)
        for index, argument in enumerate(request.arguments)
    )
    lines.extend(
        (
            render_trusted_presenter_field(
                "approval_plan_commitment",
                exact.approval_plan_commitment,
            ),
            render_trusted_presenter_field("fingerprint", exact.fingerprint),
            render_trusted_presenter_field(
                "approval_phrase",
                expected_phrase.decode("ascii"),
            ),
        )
    )
    return b"\n".join(lines) + b"\n", expected_phrase


def _revalidate_packet(
    value: object,
) -> SequentialComputerOperationApprovalPacket:
    if type(value) is not SequentialComputerOperationApprovalPacket:
        raise TypeError("operation approval packet is not exact.")
    snapshot = SequentialComputerOperationApprovalPacket.from_payload(
        value.payload,
        contract_id=value.plan.contract_id,
    )
    if snapshot != value:
        raise TypeError("operation approval packet is invalid.")
    return value


__all__ = (
    "LocalSequentialComputerOperationApprovalPresenter",
    "render_sequential_computer_operation_approval",
)
