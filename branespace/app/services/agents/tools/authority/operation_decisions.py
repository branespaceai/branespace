"""Human decision acquisition and the original Run owner's atomic decision CAS."""

from contextlib import ExitStack, contextmanager
from threading import Event, Timer

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.kernel.domain.governance.remote_channels import RemoteChannelUnavailable
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolInvocationResult
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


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
    from branespace.app.services.agents.tools.authority.operation_observation import (
        _ApprovalObservationInvalidated,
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
            from .binding_observation import discard_admission_observations

            discard_admission_observations(self._admission)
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
        try:
            decided = self._decide_cas(
                current.approval,
                None,
                None,
                remember_scope=approved if approved in ("conversation", "profile") else "once",
                cli_decision="denied" if approved is False or approved == "deny" else "approved",
            )
        except _ApprovalObservationInvalidated as refused:
            return self._terminate(refused.state, refused.diagnostic)
        except FunctionToolAdmissionError:
            expiry = self._pending_expiry(self._pending)
            return self._terminate(
                expiry or "invalidated", "approval_expired" if expiry else "binding_drifted"
            )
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
            from .binding_observation import discard_admission_observations

            discard_admission_observations(self._admission)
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


def web_click_guard(journal, proof):
    from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
        ToolProofExpiredBeforeWrite,
    )
    from branespace.kernel.domain.tools.agent.values.primitives import (
        MAX_OPERATION_APPROVAL_SECONDS,
        tool_timestamp,
    )

    started = journal._monotonic_time()
    issued, expires = proof.payload["issued_at"], proof.payload["expires_at"]
    remaining = (tool_timestamp(expires) - tool_timestamp(journal._now())).total_seconds()
    deadline = started + min(remaining, MAX_OPERATION_APPROVAL_SECONDS)

    def check():
        if not issued <= journal._now() < expires or journal._monotonic_time() >= deadline:
            raise ToolProofExpiredBeforeWrite("tool_operation_proof_expired")

    return started + MAX_OPERATION_APPROVAL_SECONDS, check


def decide_cas(
    self,
    expected,
    replacement,
    timestamp,
    *,
    remember_scope="once",
    remote_decision=None,
    cli_decision=None,
    check_click=None,
):
    from .operation_approval import (
        FunctionToolOperationApprovalUnavailable,
    )
    from .operation_observation import (
        _ApprovalObservationInvalidated,
        require_pending_observation,
    )

    # The presenter already acquired the human decision. No human wait,
    # remote presentation or dispatch is allowed inside this transaction.
    pending = self._pending
    if pending is None or expected != pending.review.approval:
        raise FunctionToolOperationApprovalUnavailable("tool_operation_review_changed")
    if (
        cli_decision is None
        and remember_scope != "once"
        and remember_scope not in pending.review.remember_scopes
    ):
        raise FunctionToolAdmissionError("remembered_consent_unavailable")
    attempted = False
    try:
        with self._journal._transaction() as phase:
            scope = phase.scope
            if cli_decision is None:
                self._require_pending(pending, phase=phase, scope=scope)
            else:
                if (
                    self._presenter_origin != "local.cli"
                    or replacement is not None
                    or remote_decision is not None
                    or cli_decision not in {"approved", "denied"}
                ):
                    raise FunctionToolOperationApprovalUnavailable("tool_operation_review_changed")
                # After human reentry, this writer owns the same exact record,
                # presenter, deadline, rendering and authority checks as refresh.
                # No human callback or decision proof verification runs in this branch.
                require_pending_observation(self, phase=phase)
                if (
                    remember_scope != "once"
                    and remember_scope not in pending.review.remember_scopes
                ):
                    raise FunctionToolAdmissionError("remembered_consent_unavailable")
                timestamp = self._journal._now()
                if expiry := self._pending_expiry(pending):
                    raise _ApprovalObservationInvalidated(expiry, "approval_expired")
                replacement = expected.transition(
                    cli_decision,
                    expected_revision=expected.payload["revision"],
                    now=timestamp,
                )
            if expected.remote:
                if (
                    self._remote is None
                    or remote_decision is not self._remote._decision
                    or remote_decision is None
                    or replacement is not None
                    or remember_scope != "once"
                ):
                    raise FunctionToolAdmissionError("tool_remote_decision_unavailable")
                proof = self._remote.decision_proof(
                    phase.session,
                    scope,
                    approval=expected,
                )
                replacement = expected.transition(
                    "approved" if remote_decision.decision == "approve" else "denied",
                    expected_revision=expected.payload["revision"],
                    now=timestamp,
                    presenter_decision_proof_digest=proof,
                )
            elif remote_decision is not None:
                raise FunctionToolAdmissionError("tool_remote_decision_unavailable")
            if check_click is not None:
                check_click()
            attempted = True
            remembered = _write_decision(
                self, phase, pending, expected, replacement, timestamp, remember_scope
            )
    except Exception as error:
        if (
            attempted
            or cli_decision is not None
            and isinstance(error, TransactionOutcomeUnknownError)
        ):
            self._uncertain()
        raise
    return _confirm_decision(self, replacement, remembered)


def _write_decision(self, phase, pending, expected, replacement, timestamp, choice):
    from .remembered_consent import publish_remembered_consent

    result = phase.session.tool_approvals.compare_and_set(
        scope=phase.scope,
        expected=expected,
        replacement=replacement,
        transitioned_at=timestamp,
    )
    if result != replacement:
        raise ValueError
    return publish_remembered_consent(
        self,
        pending,
        replacement,
        choice=choice,
        phase=phase,
        scope=phase.scope,
        timestamp=timestamp,
    )


def _confirm_decision(self, replacement, remembered):
    self._readback(replacement)
    if remembered is not None:
        try:
            with self._snapshot() as phase:
                if (
                    phase.session.tool_approvals.remembered.get(remembered.payload["consent_id"])
                    != remembered
                ):
                    raise ValueError
        except Exception:
            self._uncertain()
        if remembered.payload["scope"] == "request":
            bindings = remembered.payload.get(
                "members", (replacement.payload["saved_profile_tool_binding_digest"],)
            )
            for binding in bindings:
                self._request_consents[binding] = remembered.payload["consent_id"]
    return replacement


def has_web_decision_writer(owner, proof):
    from branespace.app.runtime.storage.managed_history import has_native_phase_reader
    from branespace.app.services.governance.local_access.web_shell_presenter.registry import (
        original_decision_writer,
    )

    from .binding_observation import _original_dispatch
    from .operation_approval import _PENDING_FACTS_DISPATCH, FunctionToolOperationApprovals
    from .pending_facts import _capture

    if (
        proof.payload["presenter_session_id"] != owner._presenter_id
        or owner._remote is not None
        or owner._pending.review.approval.remote
        or not _original_dispatch(owner, FunctionToolOperationApprovals, _PENDING_FACTS_DISPATCH)
        or not has_native_phase_reader(owner._journal._storage.provider)
        or not original_decision_writer(owner._presenters)
    ):
        return False
    try:
        return _capture(owner, owner._pending) is not None
    except AttributeError, KeyError, TypeError, ValueError:
        return False


@contextmanager
def web_decision_writer(owner, proof, resolve, check_click):
    """Observe the pending review and apply its verified local proof under the same writer."""
    from .operation_observation import require_pending_observation
    from .pending_facts import pending_review_inputs

    pending = owner._pending
    choice = proof.payload.get("remember_scope", "once")
    attempted = False
    try:
        with owner._journal._transaction() as phase, ExitStack() as readers:
            tx, scope = phase.session.transactions, phase.scope
            sources = readers.enter_context(pending_review_inputs(owner, pending, phase, scope))

            def check():
                owner._check_pending_sources(pending, phase=phase, scope=scope, sources=sources)

            require_pending_observation(
                owner, phase=phase, resolve_presenter=resolve, check_pending=check
            )
            checkpoint = tx.phase_checkpoint(scope)

            def cas(expected, result, timestamp):
                nonlocal attempted, replacement, remembered
                if expected != pending.review.approval or owner._pending is not pending:
                    raise FunctionToolAdmissionError("tool_operation_review_stale")
                if choice != "once" and choice not in pending.review.remember_scopes:
                    raise FunctionToolAdmissionError("remembered_consent_unavailable")
                tx.require_phase_unchanged(scope, checkpoint)
                # Proof verification may consume time. Apply the original live
                # cancellation, rendering, recipient, deadline and consent checks
                # again before mutation. Only the writer's protected raw rows
                # may serve both checks. Leave this read interval before the CAS.
                check()
                readers.close()
                check_click()
                attempted = True
                replacement = result
                remembered = _write_decision(
                    owner, phase, pending, expected, result, timestamp, choice
                )
                return result

            replacement = remembered = None
            yield phase.session, cas
            if not attempted:
                raise FunctionToolAdmissionError("tool_operation_review_stale")
    except Exception as error:
        if attempted or isinstance(error, TransactionOutcomeUnknownError):
            owner._uncertain()
        raise
    _confirm_decision(owner, replacement, remembered)
