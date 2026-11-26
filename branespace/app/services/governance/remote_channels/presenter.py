"""Run-owned phone presentation and atomic revalidation of received decisions.

The transport never receives this owner. Its result is useful only to the
original pending action owner, on that owner's thread and selected storage transaction.
"""

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event, RLock, current_thread
from uuid import uuid4

from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_RECEIVE_CAPABILITY,
    CHANNEL_SEND_CAPABILITY,
)
from branespace.kernel.domain.governance.remote_channels import (
    RemoteActionBinding,
    RemoteChannelUnavailable,
    parse_remote_input,
    require_identity,
    text_commitment,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .commands import RemoteApprovalRendezvous, _ChannelRouteTransport
from .queries import _authority_from_session, _channel_records


class _ChannelRouteControls:
    """Host dispatcher; record fresh input before offering an approval candidate."""

    def __init__(self, transport):
        if type(transport) is not _ChannelRouteTransport:
            raise RemoteChannelUnavailable("channel_control_unavailable")
        self.transport = transport
        self.approvals = RemoteApprovalRendezvous(transport.binding)

    def receive_decision(self, message):
        self.transport.require_current(CHANNEL_RECEIVE_CAPABILITY)
        control = parse_remote_input(message.text)
        if control.kind not in ("approve", "deny"):
            raise RemoteChannelUnavailable("channel_decision_unavailable")
        action = self.approvals.pending_action()
        with (
            _channel_records(self.transport.calls._storage_provider, readonly=False) as (
                authority,
                transactions,
            ),
            transactions.transaction() as scope,
        ):
            _, fresh = authority.record_control(
                self.transport.binding,
                message,
                action=action,
                not_before=self.transport.receiver._enabled_at,
                now=datetime.now(UTC),
                scope=scope,
            )
            self.transport.receive_admitted(transactions, authority, message, scope)
        if not fresh:
            return False
        return self.approvals.offer(
            route=self.transport.binding,
            message_id=message.external_id,
            code=control.value,
            decision=control.kind,
        )

    def close(self):
        self.approvals.revoke()


@dataclass(frozen=True, slots=True)
class _RemotePresenterSession:
    presenter_session_id: str
    expires_at: str


class _RemoteRunPresenter:
    """One exact Run on one enabled route. No caller Boolean can approve it."""

    def __init__(self, controls, *, turn_id, run_id, deadline, cancelled, _session=None):
        if type(controls) is not _ChannelRouteControls or type(cancelled) is not Event:
            raise RemoteChannelUnavailable("remote_presenter_unavailable")
        require_identity(turn_id)
        require_identity(run_id)
        self.controls, self.turn_id, self.run_id = controls, turn_id, run_id
        self._storage_provider = controls.transport.calls._storage_provider
        with (
            self._storage_provider.session(readonly=True) as storage,
            storage.read_snapshot(),
        ):
            self._history = storage.history.current()
        self.route = controls.transport.binding
        self.context = self.route.approval_context(turn_id)
        if _session is not None and (
            type(_session) is not _RemotePresenterSession or _session.expires_at != deadline
        ):
            raise RemoteChannelUnavailable("remote_presenter_unavailable")
        self.session = _session or _RemotePresenterSession(str(uuid4()), deadline)
        self._thread, self._lock = current_thread(), RLock()
        self._cancelled, self._closed = cancelled, Event()
        self._action = self._decision = None
        self.require_current()
        self._wake = ReviewWake(
            controls.approvals._condition,
            changes=getattr(self._storage_provider, "local_changes", None),
        )
        self._remove_wait = controls.approvals._wake.subscribe(
            lambda: self._wake.signal("decision"),
        )

    def require_current(self):
        if (
            current_thread() is not self._thread
            or self._closed.is_set()
            or self._cancelled.is_set()
            or datetime.now(UTC) >= datetime.fromisoformat(self.session.expires_at)
            or not self.controls.transport.receiver.active
        ):
            raise RemoteChannelUnavailable("remote_presenter_unavailable")
        self.controls.transport.require_current(CHANNEL_SEND_CAPABILITY)
        return self.session

    def present(self, *, operation_id, review, deadline, source_event_id):
        """Send complete host bytes once, then wait for a fresh admitted control."""
        self.require_current()
        action = RemoteActionBinding(
            self.route,
            self.turn_id,
            self.run_id,
            operation_id,
            text_commitment(review),
        )
        remaining = min(
            300.0,
            (datetime.fromisoformat(deadline) - datetime.now(UTC)).total_seconds(),
            (datetime.fromisoformat(self.session.expires_at) - datetime.now(UTC)).total_seconds(),
        )
        holder = self.controls.approvals
        with self._lock:
            self._action, self._decision = action, None
        try:
            text = holder.prepare(
                action,
                review,
                lifetime=remaining,
                command_prefix="!brane "
                if self.controls.transport.route.configuration.direction == "self"
                else "",
            )
            delivery = self.controls.transport.send(
                source_event_id=source_event_id,
                purpose="approval",
                text="[Branespace] " + text,
            )
            if delivery.state != "accepted":
                raise RemoteChannelUnavailable("remote_review_delivery_unknown")
            self.require_current()
            holder.delivered(action)
            cutoff = time.monotonic() + max(
                0,
                min(
                    remaining,
                    (datetime.fromisoformat(deadline) - datetime.now(UTC)).total_seconds(),
                    holder._pending.deadline - holder._clock(),
                ),
            )
            while True:
                observed = self._wake.checkpoint()
                if time.monotonic() >= cutoff:
                    raise RemoteChannelUnavailable("remote_approval_expired")
                try:
                    self.require_current()
                except CoreStorageUnavailable, TransactionScopeError:
                    self._wake.failed()
                    self._wake.wait(observed, cutoff)
                    continue
                decision = holder.take(action)
                if decision is not None:
                    with self._lock:
                        self._decision = decision
                    return decision
                self._wake.wait(observed, cutoff)
        finally:
            holder.finish(action)

    def require_in_transaction(self, storage, scope, *, approval=None):
        """Fence approval and pre-effect admission in their selected transaction."""
        self.require_current()
        storage.require_participants(scope)
        storage.history.require_current(self._history, scope=scope)
        authority = _authority_from_session(storage)
        route = authority.require_active(self.route.route_id, self.route.revision)
        if (
            not route.configuration.allow_review
            or route.configuration.binding(
                revision=route.revision,
                host_generation=self.route.host_generation,
            )
            != self.route
        ):
            raise RemoteChannelUnavailable("remote_presenter_unavailable")
        if approval is None:
            return
        value = approval.payload
        if (
            not approval.remote
            or value["run_id"] != self.run_id
            or value["remote_channel"] != self.context
            or value["presenter_session_id"] != self.session.presenter_session_id
        ):
            raise RemoteChannelUnavailable("remote_approval_unavailable")
        if value["state"] == "prepared":
            return
        if self._decision is None or (
            value["state"] in ("approved", "consumed")
            and self._decision.decision != "approve"
            or value["state"] == "denied"
            and self._decision.decision != "deny"
        ):
            raise RemoteChannelUnavailable("remote_approval_unavailable")
        proof = self.decision_proof(storage, scope, approval=approval)
        if proof != value["presenter_decision_proof_digest"]:
            raise RemoteChannelUnavailable("remote_approval_unavailable")

    def decision_proof(self, storage, scope, *, approval):
        self.require_current()
        storage.require_participants(scope)
        storage.history.require_current(self._history, scope=scope)
        action, decision = self._action, self._decision
        if (
            action is None
            or decision is None
            or decision.binding != action
            or action.operation_id != approval.payload["approval_id"]
            or action.review_commitment != approval.payload["trusted_rendering_digest"]
            or approval.payload["remote_channel"] != self.context
            or approval.payload["run_id"] != self.run_id
            or approval.payload["presenter_session_id"] != self.session.presenter_session_id
        ):
            raise RemoteChannelUnavailable("remote_approval_unavailable")
        return _authority_from_session(storage).require_control_decision(
            action,
            message_id=decision.message_id,
            decision=decision.decision,
            message_commitment=decision.message_commitment,
            scope=scope,
        )

    def run_while_current(self, operation):
        with self._lock:
            self.require_current()
            return operation()

    def computer_decision_proof(self, storage, scope, *, approval, packet, review):
        from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
            validate_sequential_computer_operation_approval_packet_record,
        )

        self.require_in_transaction(storage, scope)
        validate_sequential_computer_operation_approval_packet_record(approval, packet=packet)
        action, decision, value = self._action, self._decision, approval.payload
        if (
            action is None
            or decision is None
            or decision.binding != action
            or action.operation_id != approval.approval_id
            or action.review_commitment != text_commitment(review)
            or value.get("remote_channel") != self.context
            or value["run_id"] != self.run_id
            or value["presenter_session_id"] != self.session.presenter_session_id
            or value["state"] in ("approved", "consumed")
            and decision.decision != "approve"
            or value["invalidation_code"] == "presenter_denied"
            and decision.decision != "deny"
        ):
            raise RemoteChannelUnavailable("remote_computer_decision_unavailable")
        proof = _authority_from_session(storage).require_control_decision(
            action,
            message_id=decision.message_id,
            decision=decision.decision,
            message_commitment=decision.message_commitment,
            scope=scope,
        )
        if value["state"] != "prepared" and proof != value.get("presenter_decision_proof_digest"):
            raise RemoteChannelUnavailable("remote_computer_decision_unavailable")
        return proof

    def notify_cancellation(self):
        self._wake.signal("cancellation")

    def close(self):
        self._closed.set()
        self._wake.close()
        self._remove_wait()
        with self._lock:
            if self._action is not None:
                self.controls.approvals.finish(self._action)
            self._decision = None

    def __repr__(self):
        return "<private route-bound Run presenter>"

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_presenter_not_serializable")
