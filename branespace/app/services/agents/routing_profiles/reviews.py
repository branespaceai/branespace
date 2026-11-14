"""Short detached consent reviews; no provider calls, idle custody or target grants."""

from dataclasses import dataclass
from threading import RLock
from time import monotonic
from uuid import uuid4

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

from .authority import (
    canonical_grants,
    compaction_grants,
    compaction_record,
    routing_grant_states,
    routing_profile_grant_requests,
)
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
    configurations: tuple
    request_profiles: tuple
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
        with self._profiles.read() as session:
            binding.require_runtime_current(self._profiles.home, self._profiles.roots,
                                            storage_session=session)
            if self._profiles.get(profile_id, session=session) != record:
                raise RoutingProfileConflict("routing_profile_revision_changed")
            binding.require_session_current(session)
            requests, configurations, destinations, request_profiles = routing_review_requirements(
                record, binding, session
            )
            states = routing_grant_states(session.scoped_permissions, requests)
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
                configurations,
                request_profiles,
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

    def authorize(
        self,
        *,
        profile_id,
        expected_revision,
        review_id,
        idempotency_key,
        return_grant_states=False,
        require_review_current=None,
        **surface,
    ):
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
        with self._profiles.read() as session:
            if command.completed(session.idempotency) is not None:
                if return_grant_states:
                    raise RoutingProfileConflict("routing_permission_receipt_unavailable")
                return True
        with self._lock:
            self._expire()
            review = self._reviews.get(review_id)
            self._require_review(review, profile_id, expected_revision, surface)
        binding = self._profiles.binding(review.record.document.router_provider_id)
        duplicate = False
        with self._profiles.transaction() as (session, scope):
            reservation = command.reserve(session.idempotency)
            if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                if return_grant_states:
                    raise RoutingProfileConflict("routing_permission_receipt_unavailable")
                duplicate = True
            else:
                self._presenter(mutation=True, _storage_session=session, **surface)
                if require_review_current is not None:
                    require_review_current(storage_session=session)
                with self._lock:
                    self._require_review(review, profile_id, expected_revision, surface)
                if self._profiles.get(profile_id, session=session) != review.record:
                    raise RoutingProfileConflict("routing_profile_revision_changed")
                binding.require_current(session, scope=scope)
                requests, configurations, destinations, request_profiles = (
                    routing_review_requirements(review.record, binding, session)
                )
                if (requests, configurations, destinations, request_profiles) != (
                    review.requests,
                    review.configurations,
                    review.destinations,
                    review.request_profiles,
                ):
                    raise RoutingProfileConflict("routing_review_changed")
                resolve_routing_candidates(review.record.document.candidates, session=session)
                if routing_grant_states(session.scoped_permissions, requests) != review.states:
                    raise RoutingProfileConflict("routing_review_grants_changed")
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                ).grant_many_in_current_transaction(
                    scope=scope,
                    requests=canonical_grants(requests),
                    actor_id="local.node.operator",
                )
                binding.require_current(session, scope=scope)
                if routing_review_requirements(review.record, binding, session) != (
                    requests,
                    configurations,
                    destinations,
                    request_profiles,
                ):
                    raise RoutingProfileConflict("routing_review_changed")
                committed_states = routing_grant_states(session.scoped_permissions, requests)
                if any(row is None or row.status.value != "active" for row, _ in committed_states):
                    raise RoutingProfileUnavailable("routing_permission_unconfirmed")
                self._presenter(mutation=True, _storage_session=session, **surface)
                with self._lock:
                    self._require_review(review, profile_id, expected_revision, surface)
                command.complete(session.idempotency, reservation)
                if require_review_current is not None:
                    require_review_current(storage_session=session)
        try:
            with self._profiles.read() as session:
                if command.completed(session.idempotency) is None:
                    raise ValueError
        except Exception:
            raise RoutingProfileOutcomeUnknown("routing_permission_command_unconfirmed") from None
        if return_grant_states:
            return tuple(
                (request.grant, row, revision)
                for (_, request, _, _), (row, revision) in zip(
                    requests, committed_states, strict=True
                )
            )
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


def routing_review_requirements(record, binding, session):
    """Derive all current review scopes without retaining consent or calling providers."""
    requests = list(routing_profile_grant_requests(record=record, binding=binding))
    configurations, destinations = [], []
    profile = (record.profile_id, record.document.display_name)
    request_profiles = [profile] * len(requests)
    router_context = compaction_record(record, binding)
    if router_context is not None:
        grants, configuration = compaction_grants(router_context, binding.runtime, session)
        requests.extend(grants)
        request_profiles.extend([profile] * len(grants))
        configurations.append((record.profile_id, configuration))
    for candidate in record.document.candidates:
        try:
            (resolved,) = resolve_routing_candidates((candidate,), session=session)
        except RoutingProfileConflict:
            resolved = None
        destinations.append((candidate, resolved))
        if resolved is not None and resolved.record.document.compaction_provider_id is not None:
            grants, configuration = compaction_grants(resolved.record, binding.runtime, session)
            requests.extend(grants)
            request_profiles.extend(
                [(resolved.record.preset_id, resolved.record.document.display_name)] * len(grants)
            )
            configurations.append((resolved.record.preset_id, configuration))
    canonical_grants(requests)
    return tuple(requests), tuple(configurations), tuple(destinations), tuple(request_profiles)
