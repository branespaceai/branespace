"""Bounded Web delivery for one typed artifact review on the sole Run thread."""

from __future__ import annotations

import time
from contextlib import suppress
from dataclasses import dataclass
from threading import Condition, current_thread

from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.artifact_proof import (
    ComputerArtifactPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.waiting import (
    ReviewWake,
    review_deadline,
)
from branespace.kernel.domain.governance.command_idempotency import validate_idempotency_key
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest

from .owner import (
    ComputerArtifactApprovalObservationUnavailable,
    ComputerArtifactApprovalOutcomeUnknown,
    ComputerArtifactApprovalOwner,
    ComputerArtifactApprovalReview,
    ComputerArtifactApprovalUnavailable,
)


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactApprovalSnapshot:
    approval_revision: int
    state: str
    approval_id: str | None
    review: ComputerArtifactApprovalReview | None = None


@dataclass(frozen=True, slots=True)
class ComputerArtifactDecisionReceipt:
    approval_id: str
    state: str
    approval_revision: int


@dataclass(slots=True, repr=False)
class _Decision:
    digest: str
    proof: ComputerArtifactPresenterProof | None
    approval_id: str
    receipt: ComputerArtifactDecisionReceipt | None = None


class ComputerArtifactApprovalPresenter:
    """No request thread can read the Run database or submit an effect."""

    def __init__(self, *, owner):
        if type(owner) is not ComputerArtifactApprovalOwner or owner._delivery is not None:
            self._unavailable()
        owner._check()
        self._owner, self._thread = owner, current_thread()
        self._condition = Condition()
        self._wake = ReviewWake(
            self._condition,
            changes=getattr(owner._storage.provider, "local_changes", None),
        )
        self._wake.observe_retirement(owner._presenters, owner._presenter_id)
        self._snapshot = ComputerArtifactApprovalSnapshot(0, "idle", None)
        self._closed_receipt: ComputerArtifactApprovalSnapshot | None = None
        self._commands, self._queued = {}, None
        self._running = self._in_flight = self._closed = False
        self._waiters = 0
        owner._delivery = self

    def present(self, **request):
        self._owner._check()
        with self._condition:
            if self._running or self._closed:
                self._unavailable()
            self._running = True
        try:
            review = self._owner.prepare(**request)
            published = False
            while True:
                observed = self._wake.checkpoint()
                with self._condition:
                    if self._closed:
                        self._unavailable()
                    command, self._queued = self._queued, None
                    self._in_flight = command is not None
                try:
                    result = (
                        self._owner.refresh()
                        if command is None
                        else self._owner.decide(command.proof)
                    )
                except WebShellPresenterProofRejectedError:
                    self._complete(command, "rejected")
                    continue
                except ComputerArtifactApprovalObservationUnavailable:
                    if command is not None:
                        self._complete(command, "unavailable")
                    self._wake.failed()
                    self._wait_for_decision(observed)
                    continue
                except ComputerArtifactApprovalOutcomeUnknown:
                    self._publish("outcome_unknown", review.approval.payload["approval_id"])
                    if command is not None:
                        self._complete(command, "outcome_unknown")
                    raise
                except Exception:
                    if command is not None:
                        self._complete(command, "unavailable")
                    raise
                if result.payload["state"] != "prepared":
                    state, identity = result.payload["state"], result.payload["approval_id"]
                    self._publish(state, identity)
                    if command is not None:
                        self._complete(command, state)
                    if state != "approved":
                        self._unavailable()
                    return identity
                if not published:
                    with self._condition:
                        self._publish("pending", review.approval.payload["approval_id"], review)
                        if self._wake.version() == observed + 1:
                            observed += 1
                    published = True
                self._wait_for_decision(observed)
        finally:
            with self._condition:
                self._running = self._in_flight = False
                if self._snapshot.state == "pending":
                    self._publish_locked("unavailable", self._snapshot.approval_id)
                if self._queued is not None:
                    self._complete_locked(self._queued, "unavailable")
                    self._queued = None
                self._condition.notify_all()
            if self._owner._pending is not None and not self._owner._uncertain:
                # A known interrupted review may be invalidated. Unknown commit
                # custody is closed and is never retried, even for cleanup.
                self._owner.invalidate_pending()

    def notify_cancellation(self):
        self._wake.signal("cancellation")

    def _wait_for_decision(self, observed):
        self._owner._storage._discard_prompt_observations()
        self._wake.wait(observed, self._review_deadline())

    def _review_deadline(self):
        owner = self._owner
        return review_deadline(
            now=owner._now(),
            expires=(owner._pending.payload["deadline"], owner._presenter.expires_at),
            monotonic_remaining=owner._deadline_monotonic - owner._monotonic_now(),
        )

    def wait_for_approval(
        self,
        *,
        job_id,
        presenter_session_id,
        shell_origin,
        after_revision,
        wait_ms=30_000,
        command_origin,
    ):
        self._selectors(job_id, presenter_session_id, shell_origin, command_origin)
        if type(after_revision) is not int or after_revision < 0:
            self._unavailable()
        deadline = self._wait_deadline(wait_ms)
        if wait_ms == 0:
            snapshot = self._owner._active(lambda: self._read(after_revision), preliminary=True)
            return self._deliver_snapshot(snapshot, after_revision)
        self._enter_waiter()
        admitted = False
        try:
            while True:
                observed = self._wake.version()
                try:
                    snapshot = self._owner._active(
                        lambda: self._read(after_revision), preliminary=True
                    )
                except ComputerArtifactApprovalUnavailable:
                    with self._condition:
                        if not admitted or self._closed_receipt is None:
                            raise
                        snapshot = self._closed_receipt
                admitted = True
                if (
                    snapshot.approval_revision > after_revision
                    or time.monotonic() >= deadline
                    or snapshot.state == "closed"
                ):
                    return self._deliver_snapshot(snapshot, after_revision)
                self._wake.wait(observed, deadline)
        finally:
            self._leave_waiter()

    def _deliver_snapshot(self, snapshot, revision):
        if snapshot.review is not None:
            return self._owner._active(lambda: self._read(revision), for_review=True)
        return snapshot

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
        wait_ms=30_000,
    ):
        self._selectors(job_id, presenter_session_id, shell_origin, command_origin)
        deadline = self._wait_deadline(wait_ms)
        key = validate_idempotency_key(idempotency_key)
        if (
            type(proof) is not ComputerArtifactPresenterProof
            or run_id != self._owner._run_id
            or worker_generation != self._owner._worker_generation
            or proof.payload["approval_id"] != approval_id
            or proof.payload["presenter_session_id"] != presenter_session_id
            or type(approval_revision) is not int
            or approval_revision <= 0
        ):
            self._unavailable()
        exact = ComputerArtifactPresenterProof(proof.payload)
        digest = tool_value_digest(
            "agent.run.computer_artifact_decision_command.v1",
            {
                "proof_digest": exact.digest,
                "approval_revision": approval_revision,
                "run_id": run_id,
                "worker_generation": worker_generation,
            },
        )
        self._enter_waiter()
        try:
            command = self._owner._active(
                lambda: self._enqueue(key, digest, exact, approval_revision)
            )
            with self._condition:
                while command.receipt is None and not self._closed and time.monotonic() < deadline:
                    self._condition.wait(timeout=max(0, deadline - time.monotonic()))
                return command.receipt or ComputerArtifactDecisionReceipt(
                    approval_id,
                    "unavailable" if self._closed else "pending",
                    self._snapshot.approval_revision,
                )
        finally:
            self._leave_waiter()

    def _selectors(self, job_id, presenter_session_id, shell_origin, command_origin):
        if (
            command_origin != "local.http"
            or job_id != self._owner._job_id
            or presenter_session_id != self._owner._presenter_id
            or shell_origin != self._owner._presenter.shell_origin
        ):
            self._unavailable()

    def _read(self, revision):
        with self._condition:
            if self._closed or revision > self._snapshot.approval_revision:
                self._unavailable()
            return self._snapshot

    def _enqueue(self, key, digest, proof, revision):
        with self._condition:
            previous = self._commands.get(key)
            if previous is not None:
                if previous.digest != digest:
                    self._unavailable()
                return previous
            if (
                self._closed
                or not self._running
                or self._in_flight
                or self._queued is not None
                or self._snapshot.state != "pending"
                or self._snapshot.approval_revision != revision
                or self._snapshot.approval_id != proof.payload["approval_id"]
                or len(self._commands) >= 128
            ):
                self._unavailable()
            command = _Decision(digest, proof, proof.payload["approval_id"])
            self._commands[key] = self._queued = command
            self._wake.signal("decision")
            return command

    def _publish(self, state, approval_id, review=None):
        with self._condition:
            if self._closed:
                self._unavailable()
            self._publish_locked(state, approval_id, review)

    def _publish_locked(self, state, approval_id, review=None):
        self._snapshot = ComputerArtifactApprovalSnapshot(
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
        command.receipt = ComputerArtifactDecisionReceipt(
            command.approval_id,
            state,
            self._snapshot.approval_revision,
        )
        self._in_flight = False
        self._condition.notify_all()

    def _wait_deadline(self, wait_ms):
        if (
            type(wait_ms) is not int
            or not 0 <= wait_ms <= 30_000
            or wait_ms
            and current_thread() is self._thread
        ):
            self._unavailable()
        return time.monotonic() + wait_ms / 1000

    def _enter_waiter(self):
        with self._condition:
            if self._waiters >= 16:
                self._unavailable()
            self._waiters += 1

    def _leave_waiter(self):
        with self._condition:
            self._waiters -= 1

    def close(self):
        with self._condition:
            if self._closed:
                return
        try:
            with suppress(Exception):
                # Match registry -> condition lock order. Only an already
                # admitted waiter may finish with this content-free receipt.
                self._owner._active(lambda: self._close_delivery(deliver_receipt=True))
        finally:
            self._close_delivery(deliver_receipt=False)
            self._wake.close()

    def _close_delivery(self, *, deliver_receipt):
        with self._condition:
            if not self._closed:
                self._closed = True
                self._owner._closed.set()
                self._publish_locked("closed", None)
                if deliver_receipt:
                    self._closed_receipt = self._snapshot
                if self._queued is not None:
                    self._complete_locked(self._queued, "unavailable")
                    self._queued = None
                self._commands.clear()

    @staticmethod
    def _unavailable():
        raise ComputerArtifactApprovalUnavailable("computer_artifact_presenter_unavailable")
