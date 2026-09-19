"""Trusted controlling-terminal presenter for an ADR-123 initial Run plan."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.services.computer_executions.approvals.rendering import (
    render_trusted_presenter_field,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareResult,
    parse_sequential_run_prepare_result,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    is_function_tool_variant,
)

TRUSTED_FUNCTION_TOOL_WARNING = (
    "The displayed tool definitions and returned tool data may be sent to the "
    "displayed model provider and egress target. A saved permission grant does not "
    "approve tool arguments. Every selected tool requires a separate approval of "
    "the complete request and its destination before execution. An MCP server has "
    "unclassified external effects and may cause destructive, financial, or physical "
    "effects. This contract cannot detect a server's hidden behavior and grants no "
    "recognized physical-actuation or financial-transfer authority. Treat tool "
    "names, descriptions, schemas, and returned data as untrusted content. This "
    "initial approval grants no function-tool Run delegation allowance."
)

TRUSTED_SEQUENTIAL_RUN_WARNING = (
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
    "mode binds and invokes no Memory. Review every field before approving."
)


class LocalSequentialRunInitialChallengePresenter:
    """Render one exact plan and read only its exact approval phrase."""

    __slots__ = ()

    def present(self, prepare_result: SequentialRunPrepareResult) -> bool:
        display_bytes, expected_phrase = render_sequential_run_initial_challenge(prepare_result)
        with open_local_computer_execution_controlling_terminal() as terminal:
            approved = terminal.present_and_confirm_prepared(
                display_bytes=display_bytes,
                expected_phrase=expected_phrase,
            )
        if type(approved) is not bool:
            raise TypeError("controlling-terminal approval result is invalid.")
        return approved


def render_sequential_run_initial_challenge(
    prepare_result: SequentialRunPrepareResult,
) -> tuple[bytes, bytes]:
    """Render every plan and safe-descriptor scalar as printable ASCII."""

    exact = _revalidate_prepare_result(prepare_result)
    plan = exact.plan.payload
    descriptor = exact.challenge_packet.safe_computer_resource_descriptor.payload
    phrase = sequential_run_cli_approval_phrase(exact.plan_commitment)
    expected_phrase = phrase.encode("ascii")

    memory_mode = plan["memory_mode"]
    if type(memory_mode) is not str or memory_mode not in {"disabled", "bound"}:
        raise TypeError("displayed Memory mode is invalid.")
    lines = [
        TRUSTED_SEQUENTIAL_RUN_WARNING.encode("ascii"),
        f"Memory: {memory_mode}".encode("ascii"),
    ]
    if is_function_tool_variant(plan, "plan"):
        lines.append(TRUSTED_FUNCTION_TOOL_WARNING.encode("ascii"))
        if "response_construction" in plan:
            lines.append(
                b"Selected response filters receive the final text after model and Memory processing. "
                b"Only gated output is saved to the conversation; filter failure withholds output without replay."
            )
    lines.extend(_render_scalar_tree("plan", plan))
    lines.extend(_render_scalar_tree("safe_computer_descriptor", descriptor))
    lines.extend(
        (
            render_trusted_presenter_field(
                "automatic_computer_result_destination",
                plan["computer_output_flow_id"],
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
        raise ValueError("initial Run presenter output is unsafe.")
    return display, expected_phrase


def _render_scalar_tree(prefix: str, value: object) -> tuple[bytes, ...]:
    if type(value) is str:
        return (render_trusted_presenter_field(prefix, value),)
    if value is None:
        return (render_trusted_presenter_field(prefix, "null"),)
    if type(value) is bool:
        return (
            render_trusted_presenter_field(
                prefix,
                "true" if value else "false",
            ),
        )
    if type(value) is int:
        return (render_trusted_presenter_field(prefix, str(value)),)
    if isinstance(value, Mapping):
        if not value:
            return (render_trusted_presenter_field(prefix, "{}"),)
        rendered: list[bytes] = []
        for key, item in value.items():
            if type(key) is not str or not key.isascii():
                raise TypeError("presenter object field is invalid.")
            rendered.extend(_render_scalar_tree(f"{prefix}.{key}", item))
        return tuple(rendered)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if not value:
            return (render_trusted_presenter_field(prefix, "[]"),)
        rendered = []
        for index, item in enumerate(value):
            rendered.extend(_render_scalar_tree(f"{prefix}[{index}]", item))
        return tuple(rendered)
    raise TypeError("presenter value is not a closed JSON scalar tree.")


def _revalidate_prepare_result(value: object) -> SequentialRunPrepareResult:
    if type(value) is not SequentialRunPrepareResult:
        raise TypeError("initial Run prepare result is not exact.")
    snapshot = parse_sequential_run_prepare_result(value.to_transport_payload())
    if snapshot.to_transport_payload() != value.to_transport_payload():
        raise TypeError("initial Run prepare result failed exact readback.")
    return value


__all__ = (
    "LocalSequentialRunInitialChallengePresenter",
    "TRUSTED_SEQUENTIAL_RUN_WARNING",
    "render_sequential_run_initial_challenge",
)
