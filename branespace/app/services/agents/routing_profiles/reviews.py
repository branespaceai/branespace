"""Short detached consent reviews; no provider calls, idle custody or target grants."""

from contextlib import closing
from dataclasses import dataclass
from threading import RLock
from time import monotonic
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

from .authority import routing_grant_states, routing_profile_grant_requests
from .candidates import resolve_routing_candidates
from .commands import RoutingCommand
from .errors import RoutingProfileConflict, RoutingProfileOutcomeUnknown, RoutingProfileUnavailable


@dataclass(frozen=True, slots=True)
class RoutingReview:
    review_id: str
    record: object
    requests: tuple
    states: tuple
    destinations: tuple
    presenter: str
    deadline: float


class RoutingProfileReviews:
    def __init__(self, profiles, *, require_presenter, clock=monotonic):
        self._profiles, self._presenter, self._clock = profiles, require_presenter, clock
        self._lock, self._reviews, self._closed = RLock(), {}, False

    def inspect(self, *, profile_id, expected_revision, **surface):
        self._presenter(mutation=False, **surface)
        record = self._profiles.get(profile_id)
        if record.revision != expected_revision:
            raise RoutingProfileConflict("routing_profile_revision_changed")
        binding = self._profiles.binding(record.document.router_provider_id)
        requests = routing_profile_grant_requests(record=record, binding=binding)
        with (
            closing(connect_readonly_database(self._profiles.database)) as database,
            sqlite_read_snapshot(database),
        ):
            if self._profiles.get(profile_id, connection=database) != record:
                raise RoutingProfileConflict("routing_profile_revision_changed")
            binding.require_current(database)
            states = routing_grant_states(database, requests)
            destinations = []
            for candidate in record.document.candidates:
                try:
                    (resolved,) = resolve_routing_candidates(
                        self._profiles.home, (candidate,), connection=database
                    )
                except RoutingProfileConflict:
                    resolved = None
                destinations.append((candidate, resolved))
        self._presenter(mutation=False, **surface)
        with self._lock:
            self._expire()
            if self._closed:
                raise RoutingProfileUnavailable("routing_review_unavailable")
            review = RoutingReview(
                str(uuid4()),
                record,
                requests,
                states,
                tuple(destinations),
                surface["presenter_session_id"],
                self._clock() + 60,
            )
            self._reviews = {
                key: value
                for key, value in self._reviews.items()
                if (value.presenter, value.record.profile_id)
                != (review.presenter, record.profile_id)
            }
            self._reviews[review.review_id] = review
            return review

    def authorize(self, *, profile_id, expected_revision, review_id, idempotency_key, **surface):
        self._presenter(mutation=True, **surface)
        command = RoutingCommand(
            "authorize",
            "local.http",
            idempotency_key,
            {
                "profile_id": profile_id,
                "expected_revision": expected_revision,
                "review_id": review_id,
            },
        )
        with closing(connect_readonly_database(self._profiles.database)) as database:
            if command.completed(database) is not None:
                return True
        with self._lock:
            self._expire()
            review = self._reviews.get(review_id)
            self._require_review(review, profile_id, expected_revision, surface)
        binding = self._profiles.binding(review.record.document.router_provider_id)
        requests = routing_profile_grant_requests(record=review.record, binding=binding)
        if requests != review.requests:
            raise RoutingProfileConflict("routing_review_changed")
        duplicate = False
        with closing(connect_existing_database(self._profiles.database)) as database:
            transactions = SQLiteUnitOfWork(database)
            with runtime_currentness_transaction(transactions) as scope:
                reservation = command.reserve(database)
                if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                    duplicate = True
                else:
                    self._presenter(mutation=True, **surface)
                    with self._lock:
                        self._require_review(review, profile_id, expected_revision, surface)
                    if self._profiles.get(profile_id, connection=database) != review.record:
                        raise RoutingProfileConflict("routing_profile_revision_changed")
                    binding.require_current(database)
                    resolve_routing_candidates(
                        self._profiles.home, review.record.document.candidates, connection=database
                    )
                    if routing_grant_states(database, requests) != review.states:
                        raise RoutingProfileConflict("routing_review_grants_changed")
                    ScopedPermissionGrantService(
                        grants=SQLiteScopedPermissionGrantStore(database),
                        events=SQLiteEventStore(database),
                        transactions=transactions,
                    ).grant_many_in_current_transaction(
                        scope=scope,
                        requests=tuple(item[1] for item in requests),
                        actor_id="local.node.operator",
                    )
                    binding.require_current(database)
                    if any(
                        row is None or row.status.value != "active"
                        for row, _ in routing_grant_states(database, requests)
                    ):
                        raise RoutingProfileUnavailable("routing_permission_unconfirmed")
                    self._presenter(mutation=True, **surface)
                    with self._lock:
                        self._require_review(review, profile_id, expected_revision, surface)
                    command.complete(database, reservation)
        try:
            with closing(connect_readonly_database(self._profiles.database)) as database:
                if command.completed(database) is None:
                    raise ValueError
        except Exception:
            raise RoutingProfileOutcomeUnknown("routing_permission_command_unconfirmed") from None
        return duplicate

    def _require_review(self, review, profile_id, revision, surface):
        if (
            self._closed
            or review is None
            or self._clock() >= review.deadline
            or review.record.profile_id != profile_id
            or review.record.revision != revision
            or review.presenter != surface["presenter_session_id"]
            or self._reviews.get(review.review_id) is not review
        ):
            raise RoutingProfileConflict("routing_review_expired_or_changed")

    def _expire(self):
        now = self._clock()
        self._reviews = {
            key: review for key, review in self._reviews.items() if now < review.deadline
        }

    def close(self):
        with self._lock:
            self._closed = True
            self._reviews.clear()
