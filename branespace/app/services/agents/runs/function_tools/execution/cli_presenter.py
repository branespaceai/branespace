"""Run-owned controlling-terminal delivery of one exact Core-authored tool review."""

from __future__ import annotations

import hashlib
from threading import current_thread

from branespace.app.runtime.computer.execution_terminal import (
    open_local_computer_execution_controlling_terminal,
)
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
    FunctionToolOperationApprovalUnavailable,
    FunctionToolOperationReview,
)
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolInvocationResult

_UNAVAILABLE = "tool_cli_presenter_unavailable"


class FunctionToolCliOperationPresenter:
    """Thread-affine local presentation; no transport decision endpoint or key."""

    def __init__(self, *, approvals):
        if type(approvals) is not FunctionToolOperationApprovals:
            raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
        approvals._check()
        if approvals._presenter_origin != "local.cli" or approvals._presenter_attached:
            raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
        self._owner, self._thread = approvals, current_thread()
        self._closed = self._running = False
        approvals._presenter_attached = True

    def present(self, **proposal):
        if current_thread() is not self._thread or self._closed or self._running:
            raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
        self._running = True
        try:
            review = self._owner.prepare(**proposal)
            if type(review) is ToolInvocationResult:
                return review
            if type(review) is ToolOperationApproval and review.derived:
                return review
            if type(review) is not FunctionToolOperationReview:
                raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
            return self._owner.decide_from_controlling_terminal()
        finally:
            self._running = False
            if self._owner._closed.is_set():
                self._owner.close()

    def close(self):
        self._closed = True
        self._owner.close()

    def __repr__(self):
        return "<private function-tool controlling-terminal presenter>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


def _confirm_exact_cli_review(review, *, interruption_event):
    if type(review) is not FunctionToolOperationReview:
        raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
    approval = review.approval
    rendering = review.rendering.encode("ascii")
    if (
        approval.payload["presenter_origin"] != "local.cli"
        or approval.payload["state"] != "prepared"
        or approval.payload["presenter_decision_proof_digest"] is not None
        or "sha256:" + hashlib.sha256(rendering).hexdigest()
        != approval.payload["trusted_rendering_digest"]
    ):
        raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
    phrase = ("APPROVE TOOL " + approval.digest).encode("ascii")
    with open_local_computer_execution_controlling_terminal() as terminal:
        if review.remember_scopes:
            choices = ("once", "conversation", "profile", "deny")
            phrases = tuple(
                (choice.upper() + " TOOL " + approval.digest).encode("ascii") for choice in choices
            )
            phrases = (phrase, *phrases[1:])
            selected = terminal.present_and_select_exact(
                display_bytes=rendering
                + b"\nType exactly one choice:\n"
                + b"\n".join(phrases)
                + b"\n",
                accepted_phrases=phrases,
                interruption_event=interruption_event,
            )
            if type(selected) is not int or not 0 <= selected < len(choices):
                raise FunctionToolOperationApprovalUnavailable(_UNAVAILABLE)
            return choices[selected]
        return terminal.present_and_confirm_prepared(
            display_bytes=rendering + b"\nType exactly to approve: " + phrase + b"\n",
            expected_phrase=phrase,
            interruption_event=interruption_event,
        )
