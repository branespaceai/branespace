"""Observation of a retained tool review, without retrying a decision or write."""

from contextlib import nullcontext

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions import (
    WebShellPresenterVerificationUnavailableError,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


class FunctionToolApprovalObservationUnavailable(RuntimeError):
    """An observation failed; no decision or retry authority is supplied."""


class _ApprovalObservationInvalidated(Exception):
    """A proven refusal, published only after the observation's phase closes."""

    def __init__(self, state, diagnostic):
        self.state, self.diagnostic = state, diagnostic
        super().__init__(diagnostic)


def refresh_approval(owner):
    try:
        return require_pending_observation(owner)
    except _ApprovalObservationInvalidated as refused:
        return owner._terminate(refused.state, refused.diagnostic)


def require_pending_observation(owner, *, phase=None, resolve_presenter=None, check_pending=None):
    """Observe the exact review; a CLI decision may own the complete read and CAS."""
    from .operation_approval import (
        FunctionToolOperationApprovalOutcomeUnknown,
        FunctionToolOperationApprovalUnavailable,
    )

    try:
        with (
            owner._journal._storage.read("tool_approval_observation")
            if phase is None
            else nullcontext(phase)
        ) as observed:
            return _observe_pending(owner, observed, resolve_presenter, check_pending)
    except (
        _ApprovalObservationInvalidated,
        FunctionToolOperationApprovalUnavailable,
        FunctionToolOperationApprovalOutcomeUnknown,
        FunctionToolApprovalObservationUnavailable,
    ):
        raise
    except TransactionOutcomeUnknownError:
        owner._uncertain()
    except Exception:
        _observation_unavailable(owner, owner._pending)


def _observe_pending(owner, phase, resolve_presenter=None, check_pending=None):
    from .operation_approval import FunctionToolOperationApprovalUnavailable

    pending = owner._pending
    approval = pending.review.approval
    try:
        current = owner._read_approval(approval.payload["approval_id"], phase=phase)
    except TransactionOutcomeUnknownError:
        owner._uncertain()
    except Exception:
        _observation_unavailable(owner, pending)
    if current != approval:
        owner._uncertain()
    owner._last_acknowledged = current
    try:
        presenter = (
            owner._resolve_presenter(for_review=True)
            if resolve_presenter is None
            else owner._checked_presenter(resolve_presenter(phase.session))
        )
    except WebShellPresenterVerificationUnavailableError:
        _observation_unavailable(owner, pending)
    if presenter != owner._presenter:
        raise _ApprovalObservationInvalidated("invalidated", "presenter_unavailable")
    if expiry := owner._pending_expiry(pending):
        raise _ApprovalObservationInvalidated(expiry, "approval_expired")
    try:
        if check_pending is None:
            owner._require_pending(pending, phase=phase, scope=phase.scope)
        else:
            check_pending()
    except FunctionToolAdmissionError:
        # Revalidation can cross the original deadline. Keep that distinct
        # from a changed binding; neither outcome permits dispatch.
        expiry = owner._pending_expiry(pending)
        raise _ApprovalObservationInvalidated(
            expiry or "invalidated", "approval_expired" if expiry else "binding_drifted"
        ) from None
    except TransactionOutcomeUnknownError:
        owner._uncertain()
    except FunctionToolOperationApprovalUnavailable:
        raise
    except Exception:
        _observation_unavailable(owner, pending)
    return pending.review


def _observation_unavailable(owner, pending):
    from .operation_approval import FunctionToolOperationApprovalUnavailable

    if owner._pending_expiry(pending):
        owner._closed.set()
        raise FunctionToolOperationApprovalUnavailable("tool_operation_review_expired") from None
    raise FunctionToolApprovalObservationUnavailable(
        "tool_operation_observation_unavailable"
    ) from None
