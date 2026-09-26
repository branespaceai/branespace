"""Original tool approval owner presented through its exact paired phone route."""

from threading import current_thread

from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovals,
    FunctionToolOperationApprovalUnavailable,
    FunctionToolOperationReview,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolInvocationResult


class FunctionToolRemoteOperationPresenter:
    def __init__(self, *, approvals):
        if type(approvals) is not FunctionToolOperationApprovals:
            raise FunctionToolOperationApprovalUnavailable("remote_tool_presenter_unavailable")
        approvals._check()
        if approvals._presenter_origin != "remote.channel" or approvals._presenter_attached:
            raise FunctionToolOperationApprovalUnavailable("remote_tool_presenter_unavailable")
        self._owner, self._thread = approvals, current_thread()
        self._closed = self._running = False
        approvals._presenter_attached = True

    def present(self, **proposal):
        if current_thread() is not self._thread or self._closed or self._running:
            raise FunctionToolOperationApprovalUnavailable("remote_tool_presenter_unavailable")
        self._running = True
        try:
            review = self._owner.prepare(**proposal)
            if type(review) is ToolInvocationResult:
                return review
            if type(review) is not FunctionToolOperationReview or review.remember_scopes:
                raise FunctionToolOperationApprovalUnavailable("remote_tool_presenter_unavailable")
            return self._owner.decide_from_remote_channel()
        finally:
            self._running = False
            if self._owner._closed.is_set():
                self._owner.close()

    def close(self):
        self._closed = True
        self._owner.close()

    def __repr__(self):
        return "<private remote tool presenter>"

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_tool_presenter_not_serializable")
