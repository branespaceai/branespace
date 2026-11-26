"""Exact known writes of one personal submission; any fragment failure poisons it."""

from contextlib import contextmanager

from branespace.data_layer.transactions.phase import poison_failed_fragment, repository_write


class SubmissionWrites:
    def __init__(self, phase):
        self.phase, self.session = phase, phase.session
        self._transactions = self.session.transactions

    @contextmanager
    def fragment(self):
        with (
            poison_failed_fragment(self.phase),
            repository_write(
                self,
                self.phase.scope,
                prompt_unchanged=("catalog", "authorization"),
            ),
        ):
            yield

    def append(self, **values):
        with self.fragment():
            return self.session.events.append(**values)

    def reserve(self, request):
        # Native reserve owns global expiry deletion as well as this exact key.
        # No idempotency observation is retained through this fragment.
        with self.fragment():
            return self.session.idempotency.reserve(
                scope=request.receipt_scope,
                idempotency_key=request.idempotency_key,
                request_digest=request.request_digest,
                selected_provider_id=request.selection.agent_provider_id,
                invocation_id=None,
                now=request.receipt_now,
                expires_at=request.expires_at,
            )

    def complete(self, request, reservation, record):
        with self.fragment():
            return self.session.idempotency.complete(
                expected_reservation=reservation.record,
                scope=request.receipt_scope,
                idempotency_key=request.idempotency_key,
                selected_provider_id=request.selection.agent_provider_id,
                invocation_id=record.turn_id,
                trace_event_id=record.accepted_event_id,
                trace_event_sequence=record.accepted_event_sequence,
                now=request.receipt_now,
            )

    def insert_queued(self, request, record):
        with self.fragment():
            return self.session.personal_turns.insert_queued(
                record,
                principal_scope=request.principal,
                allowed_profiles=(request.execution_profile,),
                scope=self.phase.scope,
                attachment_relation_ids=(),
            )

    def mark_running(self, request, record, event):
        with self.fragment():
            return self.session.personal_turns.mark_running(
                principal_scope=request.principal,
                allowed_profiles=(request.execution_profile,),
                scope=self.phase.scope,
                turn_id=record.turn_id,
                expected_revision=record.revision,
                generation_id=request.generation_id,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=request.timestamp,
            )
