"""Bounded, process-local delivery between a Run thread and its Web presenter.

Request threads exchange immutable snapshots and authenticated proof messages.
Only the Run thread touches proposal custody, runtime admission or its database.
Losing a waiter never cancels a request, denies consent or retries an effect.
"""

from __future__ import annotations

import hashlib
import time
from contextlib import suppress
from dataclasses import dataclass, field
from threading import Condition, current_thread

from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
    FunctionToolOperationApprovals,
    FunctionToolOperationReview,
)
from branespace.app.services.agents.tools.authority.operation_observation import (
    FunctionToolApprovalObservationUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    ToolOperationPresenterProof,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.command_idempotency import validate_idempotency_key
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolInvocationResult
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .waiting import ReviewWake, review_deadline

MAX_PRESENTER_WAIT_MS = 30_000
MAX_PRESENTER_WAITERS = 16
MAX_PRESENTER_COMMANDS = 128


class FunctionToolPresenterUnavailable(RuntimeError):
    """Fixed transport failure, without authority or effect-outcome claims."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolApprovalSnapshot:
    approval_revision: int
    state: str
    approval_id: str | None
    review: FunctionToolOperationReview | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class FunctionToolDecisionReceipt:
    approval_id: str
    state: str
    approval_revision: int


@dataclass(slots=True, repr=False)
class _Decision:
    digest: str
    proof: ToolOperationPresenterProof | None
    approval_id: str
    receipt: FunctionToolDecisionReceipt | None = None


class FunctionToolOperationPresenter:
    """One Job, one live review, one queued decision and finite replay metadata."""

    def __init__(self, *, approvals: FunctionToolOperationApprovals):
        if (
            type(approvals) is not FunctionToolOperationApprovals
            or approvals._presenter_origin != "local.http"
        ):
            raise FunctionToolPresenterUnavailable("tool_presenter_owner_invalid")
        approvals._check()
        if approvals._presenter_attached:
            raise FunctionToolPresenterUnavailable("tool_presenter_owner_already_bound")
        self._owner, self._thread = approvals, current_thread()
        self._policy = CommandPolicy(
            descriptors=(
                CommandDescriptor("kernel.agent_tools.operation_approval.wait", ("local.http",)),
                CommandDescriptor("kernel.agent_tools.operation_approval.decide", ("local.http",)),
            )
        )
        self._condition = Condition()
        # All canonical review facts are dependencies: these validators also
        # inspect provenance and authority outside the selected tool's rows.
        self._wake = ReviewWake(
            self._condition,
            changes=getattr(approvals._journal._storage.provider, "local_changes", None),
        )
        self._wake.observe_retirement(approvals._presenters, approvals._presenter_id)
        self._snapshot = FunctionToolApprovalSnapshot(0, "idle", None, None)
        self._closed_receipt: FunctionToolApprovalSnapshot | None = None
        self._commands: dict[str, _Decision] = {}
        self._queued: _Decision | None = None
        self._in_flight = False
        self._running = self._closed = False
        self._waiters = 0
        approvals._presenter_attached = True

    def present(self, **proposal):
        """Prepare, publish and park only the Run thread until a proven decision."""
        if current_thread() is not self._thread:
            raise FunctionToolPresenterUnavailable("tool_presenter_owner_unavailable")
        with self._condition:
            if self._closed or self._running:
                raise FunctionToolPresenterUnavailable("tool_presenter_owner_unavailable")
            self._running = True
        try:
            result = self._owner.prepare(**proposal)
            if type(result) is ToolOperationApproval and result.derived:
                return result
            if type(result) is ToolInvocationResult:
                self._publish("unavailable", None)
                return result
            if type(result) is not FunctionToolOperationReview:
                raise FunctionToolPresenterUnavailable("tool_presenter_review_invalid")
            review = result
            published = False
            while True:
                observed = self._wake.checkpoint()
                with self._condition:
                    if self._closed:
                        raise FunctionToolPresenterUnavailable("tool_presenter_closed")
                    command = self._queued
                    self._queued = None
                    self._in_flight = command is not None
                if command is not None:
                    try:
                        result = self._owner.decide(command.proof)
                    except WebShellPresenterProofRejectedError:
                        self._complete(command, "rejected")
                        # Recheck and republish. An older in-flight snapshot cannot
                        # distinguish rejection from a decision still in progress.
                        published = False
                        continue
                    except FunctionToolApprovalObservationUnavailable:
                        self._complete(command, "unavailable")
                        continue
                    except FunctionToolOperationApprovalOutcomeUnknown:
                        self._publish("outcome_unknown", command.approval_id)
                        self._complete(command, "outcome_unknown")
                        raise
                    except Exception:
                        self._complete(command, "unavailable")
                        raise
                else:
                    try:
                        result = self._owner.refresh()
                    except FunctionToolApprovalObservationUnavailable:
                        self._wake.failed()
                        self._wait_for_decision(observed)
                        continue
                if type(result) is ToolOperationApproval or type(result) is ToolInvocationResult:
                    record = self._owner._last_acknowledged
                    if (
                        type(record) is not ToolOperationApproval
                        or record.payload["approval_id"] != review.approval.payload["approval_id"]
                        or record.payload["state"]
                        not in ("approved", "denied", "expired", "invalidated")
                    ):
                        raise FunctionToolPresenterUnavailable(
                            "tool_presenter_acknowledgement_unavailable"
                        )
                    self._publish(record.payload["state"], record.payload["approval_id"])
                    if command is not None:
                        self._complete(command, record.payload["state"])
                    return result
                if not published:
                    with self._condition:
                        self._publish("pending", review.approval.payload["approval_id"], review)
                        # The delivery's own notification is for observers. Do
                        # not immediately repeat its fresh read. Any other
                        # wake since the checkpoint must still be consumed.
                        if self._wake.version() == observed + 1:
                            observed += 1
                    published = True
                self._wait_for_decision(observed)
        except FunctionToolOperationApprovalOutcomeUnknown:
            with self._condition:
                if not self._closed and self._snapshot.state != "outcome_unknown":
                    self._publish_locked("outcome_unknown", self._snapshot.approval_id)
            raise
        except Exception:
            with self._condition:
                if self._closed:
                    raise FunctionToolPresenterUnavailable("tool_presenter_closed") from None
                if self._snapshot.state == "pending":
                    self._publish_locked("unavailable", self._snapshot.approval_id)
            raise
        finally:
            with self._condition:
                self._running = False
                self._in_flight = False
                if self._queued is not None:
                    self._complete_locked(self._queued, "unavailable")
                    self._queued = None
                self._condition.notify_all()
                closed = self._closed
            if closed:
                self._owner.close()

    def notify_cancellation(self):
        self._wake.signal("cancellation")

    def _wait_for_decision(self, observed):
        from branespace.app.services.agents.tools.authority.binding_observation import (
            discard_admission_observations,
        )

        # Refresh and rejected proofs can refill the Run's shared prompt owner.
        discard_admission_observations(self._owner._admission)
        self._wake.wait(observed, self._review_deadline())

    def _review_deadline(self):
        pending, journal = self._owner._pending, self._owner._journal
        return review_deadline(
            now=journal._now(),
            expires=(
                pending.review.approval.payload["deadline"],
                self._owner._presenter.expires_at,
            ),
            monotonic_remaining=pending.deadline_monotonic - journal._monotonic_time(),
        )

    def wait_for_approval(
        self,
        *,
        job_id,
        presenter_session_id,
        shell_origin,
        after_revision,
        wait_ms=MAX_PRESENTER_WAIT_MS,
        command_origin,
    ) -> FunctionToolApprovalSnapshot:
        """Bounded long-poll; timeout and disconnection have no decision semantics."""
        self._selectors("wait", command_origin, job_id, presenter_session_id, shell_origin)
        revision = _revision(after_revision, allow_zero=True)
        cutoff = self._wait_deadline(wait_ms)
        if wait_ms == 0:
            snapshot = self._active_call(lambda: self._read_snapshot(revision), preliminary=True)
            return self._deliver_snapshot(snapshot, revision)
        self._enter_waiter()
        admitted = False
        try:
            while True:
                observed = self._wake.version()
                try:
                    snapshot = self._active_call(
                        lambda: self._read_snapshot(revision), preliminary=True
                    )
                except FunctionToolPresenterUnavailable:
                    with self._condition:
                        if not admitted or self._closed_receipt is None:
                            raise
                        snapshot = self._closed_receipt
                admitted = True
                if (
                    snapshot.approval_revision > revision
                    or time.monotonic() >= cutoff
                    or snapshot.state == "closed"
                ):
                    return self._deliver_snapshot(snapshot, revision)
                self._wake.wait(observed, cutoff)
        finally:
            self._leave_waiter()

    def submit_decision(
        self,
        *,
        job_id,
        presenter_session_id,
        shell_origin,
        run_id,
        worker_generation,
        approval_id,
        approval_revision,
        proof,
        idempotency_key,
        command_origin,
        wait_ms=MAX_PRESENTER_WAIT_MS,
    ) -> FunctionToolDecisionReceipt:
        """Queue an exact proof; an acknowledged receipt reports consent only.

        Replay metadata lasts for this live Job presenter only. After custody
        loss, the durable approval record is inspected rather than reenqueued.
        """
        self._selectors("decide", command_origin, job_id, presenter_session_id, shell_origin)
        cutoff = self._wait_deadline(wait_ms)
        try:
            key = validate_idempotency_key(idempotency_key)
            identity = require_correlation_id(approval_id)
            revision = _revision(approval_revision)
            if (
                type(proof) is not ToolOperationPresenterProof
                or type(run_id) is not str
                or type(worker_generation) is not str
                or run_id != self._owner._admission._run_id
                or worker_generation != self._owner._admission._worker_generation
                or proof.payload["approval_id"] != identity
                or proof.payload["presenter_session_id"] != presenter_session_id
            ):
                raise ValueError
            exact = ToolOperationPresenterProof(proof.payload)
        except ValueError, TypeError:
            raise FunctionToolPresenterUnavailable("tool_presenter_decision_invalid") from None
        digest = (
            "sha256:"
            + hashlib.sha256(
                canonical_json_bytes(
                    {
                        "proof_digest": exact.digest,
                        "approval_revision": revision,
                        "run_id": run_id,
                        "worker_generation": worker_generation,
                    }
                )
            ).hexdigest()
        )
        self._enter_waiter()
        try:
            command = self._active_call(lambda: self._enqueue(key, digest, exact, revision))
            with self._condition:
                while command.receipt is None and not self._closed and time.monotonic() < cutoff:
                    self._condition.wait(timeout=max(0, cutoff - time.monotonic()))
                return command.receipt or FunctionToolDecisionReceipt(
                    identity,
                    "unavailable" if self._closed else "pending",
                    self._snapshot.approval_revision,
                )
        finally:
            self._leave_waiter()

    def _selectors(self, action, origin, job_id, presenter_id, shell_origin):
        # Check the command origin before parsing selectors or touching custody.
        try:
            self._policy.require_allowed(
                CommandRequest("kernel.agent_tools.operation_approval." + action, origin)
            )
        except CommandPolicyDenied, ValueError, TypeError:
            raise FunctionToolPresenterUnavailable("tool_presenter_origin_denied") from None
        binding = self._owner._presenter
        if (
            binding is None
            or type(job_id) is not str
            or type(presenter_id) is not str
            or type(shell_origin) is not str
            or job_id != self._owner._admission._job_id
            or presenter_id != binding.presenter_session_id
            or shell_origin != binding.shell_origin
        ):
            raise FunctionToolPresenterUnavailable("tool_presenter_selector_unavailable")

    def _deliver_snapshot(self, snapshot, revision):
        # Wake-ups confer no authority. Re-read the exact binding once when a
        # response carries a review, under registry -> snapshot lock ordering.
        if snapshot.review is not None:
            return self._active_call(lambda: self._read_snapshot(revision), for_review=True)
        return snapshot

    def _active_call(self, operation, *, preliminary=False, for_review=False):
        try:
            return self._owner._presenters.run_while_tool_operation_session_active(
                job_id=self._owner._admission._job_id,
                binding=self._owner._presenter,
                operation=operation,
                preliminary=preliminary,
                for_review=for_review,
            )
        except WebShellPresenterUnavailableError:
            raise FunctionToolPresenterUnavailable("tool_presenter_session_unavailable") from None

    def _read_snapshot(self, revision):
        with self._condition:
            if self._closed:
                raise FunctionToolPresenterUnavailable("tool_presenter_closed")
            if revision > self._snapshot.approval_revision:
                raise FunctionToolPresenterUnavailable("tool_presenter_revision_unavailable")
            return self._snapshot

    def _enqueue(self, key, digest, proof, revision):
        with self._condition:
            previous = self._commands.get(key)
            if previous is not None:
                if previous.digest != digest:
                    raise FunctionToolPresenterUnavailable("tool_presenter_idempotency_conflict")
                return previous
            snapshot = self._snapshot
            if (
                self._closed
                or not self._running
                or self._queued is not None
                or self._in_flight
                or snapshot.state != "pending"
                or snapshot.approval_revision != revision
                or proof.payload["approval_id"] != snapshot.approval_id
                or len(self._commands) >= MAX_PRESENTER_COMMANDS
            ):
                raise FunctionToolPresenterUnavailable("tool_presenter_decision_unavailable")
            command = _Decision(digest, proof, snapshot.approval_id)
            self._commands[key] = self._queued = command
            self._wake.signal("decision")
            return command

    def _publish(self, state, approval_id, review=None):
        with self._condition:
            if self._closed:
                raise FunctionToolPresenterUnavailable("tool_presenter_closed")
            self._publish_locked(state, approval_id, review)

    def _publish_locked(self, state, approval_id, review=None):
        self._snapshot = FunctionToolApprovalSnapshot(
            self._snapshot.approval_revision + 1,
            state,
            approval_id,
            review,
        )
        self._wake.signal("publication")

    def _complete(self, command, state):
        with self._condition:
            self._complete_locked(command, state)

    def _complete_locked(self, command, state):
        command.proof = None
        command.receipt = FunctionToolDecisionReceipt(
            command.approval_id,
            state,
            self._snapshot.approval_revision,
        )
        self._in_flight = False
        self._condition.notify_all()

    def _wait_deadline(self, milliseconds):
        if type(milliseconds) is not int or milliseconds < 0:
            raise FunctionToolPresenterUnavailable("tool_presenter_wait_invalid")
        if milliseconds and current_thread() is self._thread:
            raise FunctionToolPresenterUnavailable("tool_presenter_owner_cannot_wait_on_transport")
        return time.monotonic() + min(milliseconds, MAX_PRESENTER_WAIT_MS) / 1000

    def _enter_waiter(self):
        with self._condition:
            if self._waiters >= MAX_PRESENTER_WAITERS:
                raise FunctionToolPresenterUnavailable("tool_presenter_waiter_limit")
            self._waiters += 1

    def _leave_waiter(self):
        with self._condition:
            self._waiters -= 1

    def close(self):
        """Explicit host shutdown, never an HTTP waiter's timeout or disconnect."""
        with self._condition:
            if self._closed:
                return
        try:
            with suppress(Exception):
                # Match the reader's registry -> condition lock order. Publish
                # the closure receipt before waking present(), whose finally
                # also retires the session through owner.close(). Failure of
                # this optional notification read must not interrupt cleanup.
                self._active_call(lambda: self._close_delivery(deliver_receipt=True))
        finally:
            self._close_delivery(deliver_receipt=False)
            self._owner.close()
            self._wake.close()

    def _close_delivery(self, *, deliver_receipt):
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._publish_locked("closed", None)
            if deliver_receipt:
                # This ends only an already admitted wait. It contains no
                # review or approval identity and grants no further reads.
                self._closed_receipt = self._snapshot
            for command in self._commands.values():
                if command.receipt is None:
                    self._complete_locked(command, "unavailable")
            self._queued = None

    def __repr__(self):
        return "<private tool operation presenter bridge>"

    def __copy__(self):
        raise TypeError("tool_operation_presenter_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_operation_presenter_is_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("tool_operation_presenter_is_nonserializable")


def _revision(value, *, allow_zero=False):
    if type(value) is not int or not int(not allow_zero) <= value < 2**63:
        raise FunctionToolPresenterUnavailable("tool_presenter_revision_invalid")
    return value
