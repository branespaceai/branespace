"""Short detached consent reviews; no provider calls, idle custody or target grants."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from threading import RLock
from time import monotonic
from typing import NamedTuple
from uuid import uuid4

from branespace.app.services.agents.routing.inspection import RouterBindingUnavailable
from branespace.app.services.agents.tools.preparation.tools import selected_typed_release_issue
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileRecord
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

from .authority import (
    canonical_grants,
    compaction_grants,
    compaction_record,
    routing_grant_states,
    routing_profile_grant_requests,
)
from .candidates import (
    RoutingDestinationReview,
    current_candidate_versions,
    resolve_routing_candidates,
    review_routing_candidate,
)
from .commands import RoutingCommand
from .errors import RoutingProfileConflict, RoutingProfileOutcomeUnknown, RoutingProfileUnavailable


@dataclass(frozen=True, slots=True)
class RoutingReview:
    review_id: str
    record: RoutingProfileRecord
    requests: tuple
    states: tuple
    destinations: tuple[RoutingDestinationReview, ...]
    configurations: tuple
    request_profiles: tuple
    presenter: str
    deadline: float
    previous: RoutingProfileRecord | None = None


class _RoutingAccess(NamedTuple):
    requests: tuple
    states: tuple
    destinations: tuple[RoutingDestinationReview, ...]
    configurations: tuple
    request_profiles: tuple


def _read_current_access(profiles, record, renewal_revision=None):
    binding = profiles.binding(record.document.router_provider_id)
    with profiles.read() as session:
        if profiles.get(record.profile_id, session=session) != record:
            raise RoutingProfileConflict("routing_profile_revision_changed")
        return _access_in_snapshot(
            profiles, record, binding, session, renewal_revision=renewal_revision
        )


def _access_in_snapshot(
    profiles, record, binding, session, *, renewal_revision=None, destinations=None
):
    binding.require_runtime_current(profiles.home, profiles.roots, storage_session=session)
    binding.require_session_current(session)
    if renewal_revision is not None:
        doc = record.document
        if (
            binding.plugin_id != doc.router_plugin_id
            or binding.provider_id != doc.router_provider_id
        ):
            raise RoutingProfileConflict("routing_profile_router_changed")
        updated = replace(
            doc,
            candidates=current_candidate_versions(doc.candidates, session=session),
            router_manifest_digest=binding.manifest_digest,
            router_runtime_artifact_revision=binding.runtime_artifact_revision,
            router_settings_revision=binding.settings_revision,
        )
        if updated == doc:
            raise RoutingProfileConflict("routing_profile_renewal_unavailable")
        record = replace(record, revision=renewal_revision, document=updated)
    requests, configurations, destinations, request_profiles = routing_review_requirements(
        record, binding, session, destinations=destinations
    )
    if renewal_revision is not None and any(item.resolved is None for item in destinations):
        raise RoutingProfileConflict("routing_destination_unavailable")
    states = routing_grant_states(session.scoped_permissions, requests)
    return record, _RoutingAccess(requests, states, destinations, configurations, request_profiles)


class RoutingProfileReviews:
    def __init__(self, profiles, *, require_presenter, clock=monotonic):
        self._profiles, self._presenter, self._clock = profiles, require_presenter, clock
        self._lock, self._reviews, self._closed = RLock(), {}, False

    def inspect(self, *, profile_id, expected_revision, renewal_revision=None, **surface):
        self._presenter(mutation=False, **surface)
        record = self._profiles.get(profile_id)
        if record.revision != expected_revision:
            raise RoutingProfileConflict("routing_profile_revision_changed")
        proposed, access = _read_current_access(self._profiles, record, renewal_revision)
        self._presenter(mutation=False, **surface)
        with self._lock:
            self._expire()
            if self._closed:
                raise RoutingProfileUnavailable("routing_review_unavailable")
            review = RoutingReview(
                str(uuid4()),
                proposed,
                access.requests,
                access.states,
                access.destinations,
                access.configurations,
                access.request_profiles,
                surface["presenter_session_id"],
                self._clock() + 60,
                record if renewal_revision is not None else None,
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
        mutation = None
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
                if self._profiles.get(profile_id, session=session) != (
                    review.previous or review.record
                ):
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
                if review.previous is not None:
                    # The disclosure and compaction grants name the revision shown in this
                    # review. Save that exact configuration and its grants in one transaction.
                    mutation = RoutingProfileCommands(
                        profiles=session.routing_profiles,
                        events=session.events,
                        transactions=session.transactions,
                        revision_factory=lambda: review.record.revision,
                    ).mutate_in_current_transaction(
                        scope=scope,
                        operation="replace",
                        profile_id=profile_id,
                        document=review.record.document,
                        expected_revision=expected_revision,
                        timestamp=datetime.now(UTC)
                        .isoformat(timespec="milliseconds")
                        .replace("+00:00", "Z"),
                        command_origin="local.http",
                        actor_id="local.node.operator",
                    )
                    if not mutation.changed or mutation.record.revision != review.record.revision:
                        raise RoutingProfileConflict("routing_profile_revision_changed")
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
                command.complete(
                    session.idempotency,
                    reservation,
                    mutation.event_id if mutation else None,
                    mutation.event_sequence if mutation else None,
                )
                if require_review_current is not None:
                    require_review_current(storage_session=session)
        try:
            with self._profiles.read() as session:
                receipt = command.completed(session.idempotency)
                if receipt is None or (
                    mutation is not None
                    and session.routing_profiles.record_at_event(receipt.trace_event_id)
                    != mutation.record
                ):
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
            or (review.previous or review.record).revision != revision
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


def routing_profile_availability(profiles, record):
    return routing_profile_readiness(profiles, record)[0]


def routing_profile_readiness(profiles, record):
    """Inspect the saved routing configuration and its grants without preparing consent."""
    access = None
    try:
        with profiles.read() as session:
            if profiles.get(record.profile_id, session=session) != record:
                raise RoutingProfileConflict("routing_profile_revision_changed")
            destinations = tuple(
                review_routing_candidate(candidate, session=session)
                for candidate in record.document.candidates
            )
            if any(target.resolved is None for target in destinations):
                return "configuration_changed", ()
            if profiles.mounted is not None:
                binding = profiles.binding(
                    record.document.router_provider_id, storage_session=session
                )
                _, access = _access_in_snapshot(
                    profiles, record, binding, session, destinations=destinations
                )
        if access is None:
            # Loading a detached runtime can open storage. Release the first
            # snapshot before loading it, then check all facts together again.
            _, access = _read_current_access(profiles, record)
    except RouterBindingUnavailable:
        return "unavailable", ()
    except RoutingProfileConflict as exc:
        if exc.args == ("routing_profile_router_changed",):
            return "configuration_changed", ()
        raise
    if any(target.resolved is None for target in access.destinations):
        return "configuration_changed", ()
    changed = tuple(
        target
        for target in access.destinations
        if target.reason == "routing_destination_tools_changed"
    )
    if changed:
        return "destination_tools_changed", changed
    if any(grant is None or grant.status.value != "active" for grant, _ in access.states):
        return "needs_permission", ()
    return "available", ()


def routing_review_requirements(record, binding, session, *, destinations=None):
    """Derive all current review scopes without retaining consent or calling providers."""
    requests = list(routing_profile_grant_requests(record=record, binding=binding))
    configurations, reviewed = [], []
    profile = (record.profile_id, record.document.display_name)
    request_profiles = [profile] * len(requests)
    router_context = compaction_record(record, binding)
    if router_context is not None:
        grants, configuration = compaction_grants(router_context, binding.runtime, session)
        requests.extend(grants)
        request_profiles.extend([profile] * len(grants))
        configurations.append((record.profile_id, configuration))
    if destinations is None:
        destinations = (
            review_routing_candidate(candidate, session=session)
            for candidate in record.document.candidates
        )
    for destination in destinations:
        resolved = destination.resolved
        if (
            resolved is not None
            and resolved.family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            issue = selected_typed_release_issue(
                resolved.record.document.function_tool_bindings.bindings,
                binding.runtime.activated_manifest_digests,
            )
            if issue:
                destination = replace(
                    destination,
                    reason="routing_destination_tools_changed",
                    repair_plugin_id=issue[1],
                )
        reviewed.append(destination)
        if resolved is not None and resolved.record.document.compaction_provider_id is not None:
            grants, configuration = compaction_grants(resolved.record, binding.runtime, session)
            requests.extend(grants)
            request_profiles.extend(
                [(resolved.record.preset_id, resolved.record.document.display_name)] * len(grants)
            )
            configurations.append((resolved.record.preset_id, configuration))
    canonical_grants(requests)
    return tuple(requests), tuple(configurations), tuple(reviewed), tuple(request_profiles)
