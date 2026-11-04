"""Human decision acquisition; the original Run owner retains the atomic CAS."""

from threading import Event, Timer

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.kernel.domain.governance.remote_channels import RemoteChannelUnavailable
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolInvocationResult


def decide_from_controlling_terminal(self):
    """Read exact human consent locally, then recheck and CAS this proposal."""
    from branespace.app.runtime.computer.execution_terminal import (
        ComputerExecutionControllingTerminalInputError,
        ComputerExecutionControllingTerminalInterruptedError,
        ComputerExecutionControllingTerminalUnavailableError,
    )
    from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
        _confirm_exact_cli_review,
    )
    from branespace.app.services.agents.tools.authority.operation_approval import (
        FunctionToolOperationApprovalUnavailable,
    )

    self._check()
    if self._pending is None or self._presenter_origin != "local.cli":
        raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
    self._busy = True
    try:
        current = self._refresh()
        if type(current) is ToolInvocationResult:
            return current
        with self._cli_lock:
            if self._closed.is_set():
                raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
            interrupted = self._cli_interruption = Event()
        expiry = Timer(
            max(0.0, self._pending.deadline_monotonic - self._journal._monotonic_time()),
            interrupted.set,
        )
        expiry.daemon = True
        expiry.start()
        try:
            approved = _confirm_exact_cli_review(current, interruption_event=interrupted)
        except (
            ComputerExecutionControllingTerminalInputError,
            ComputerExecutionControllingTerminalInterruptedError,
            ComputerExecutionControllingTerminalUnavailableError,
        ):
            current = self._refresh()
            if type(current) is ToolInvocationResult:
                return current
            return self._terminate("invalidated", "presenter_unavailable")
        finally:
            expiry.cancel()
            with self._cli_lock:
                self._cli_interruption = None
        if type(approved) is not bool and approved not in (
            "once",
            "conversation",
            "profile",
            "deny",
        ):
            return self._terminate("invalidated", "presenter_unavailable")
        current = self._refresh()
        if type(current) is ToolInvocationResult:
            return current
        now = self._journal._now()
        replacement = current.approval.transition(
            "denied" if approved is False or approved == "deny" else "approved",
            expected_revision=current.approval.payload["revision"],
            now=now,
        )
        try:
            decided = self._decide_cas(
                current.approval,
                replacement,
                now,
                remember_scope=approved if approved in ("conversation", "profile") else "once",
            )
        except FunctionToolAdmissionError:
            return self._terminate("invalidated", "binding_drifted")
        return self._acknowledge_decision(decided)
    finally:
        self._busy = False


def decide_from_remote_channel(self):
    from .operation_approval import FunctionToolOperationApprovalUnavailable

    self._check()
    if self._pending is None or self._presenter_origin != "remote.channel":
        raise FunctionToolOperationApprovalUnavailable("tool_remote_review_unavailable")
    self._busy = True
    try:
        current = self._refresh()
        if type(current) is ToolInvocationResult:
            return current
        try:
            with self._snapshot() as phase:
                event_id = phase.session.tool_approvals.source_event_id(current.approval)
            decision = self._remote.present(
                operation_id=current.approval.payload["approval_id"],
                review=current.rendering,
                deadline=current.approval.payload["deadline"],
                source_event_id=event_id,
            )
            current = self._refresh()
            if type(current) is ToolInvocationResult:
                return current
            decided = self._decide_cas(
                current.approval,
                None,
                self._journal._now(),
                remote_decision=decision,
            )
        except RemoteChannelUnavailable, FunctionToolAdmissionError:
            current = self._refresh()
            if type(current) is ToolInvocationResult:
                return current
            return self._terminate("invalidated", "presenter_unavailable")
        return self._acknowledge_decision(decided)
    finally:
        self._busy = False
