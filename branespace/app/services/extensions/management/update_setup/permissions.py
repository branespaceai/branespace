"""One bounded consent, followed by explicit sequential existing-owner commands.

This is transient application composition, not a durable workflow or grant owner.
Each command requires a fresh owner review and stops permanently on any uncertainty.
"""

from dataclasses import asdict, dataclass, field
from threading import Lock
from time import monotonic
from uuid import uuid4

from branespace.app.services.agents.routing_profiles.renewal import require_reviewed_router
from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_revision

from .permission_contracts import (
    UpdatePermissionConflict,
    UpdatePermissionUnavailable,
    public_requirements,
    read_states,
)
from .permission_profiles import ProfilePermissions, reviewed_destination_replacements
from .permission_relevance import RelevancePermissions

_PROFILE_KINDS = frozenset({"basic_profile", "agent_profile", "routing_profile"})
_RELEVANCE_KINDS = frozenset({"semantic_indexing", "conversation_relevance"})
_REVIEW_LIFETIME_SECONDS = 300


@dataclass(slots=True)
class _Review:
    identity: str
    surface: dict
    context: dict
    deadline: float
    entries: dict
    initial_states: dict
    include_routing_updates: bool
    produced_states: dict = field(default_factory=dict)
    completed: set = field(default_factory=set)
    used_keys: set = field(default_factory=set)
    stopped: bool = False


class UpdateSetupPermissions:
    """Memory-only review bound to the current presenter and exact reviewed owners."""

    def __init__(
        self, *, inspection, router_reviews, query_authorization, require_surface, clock=monotonic
    ):
        self.inspection = inspection
        self.profiles = ProfilePermissions(inspection, router_reviews)
        self.relevance = RelevancePermissions(inspection.maintenance, query_authorization)
        self.require_surface, self.clock = require_surface, clock
        self.lock, self.reviews = Lock(), {}

    def _owner(self, item):
        if item.owner_kind in _PROFILE_KINDS:
            return self.profiles
        if item.owner_kind in _RELEVANCE_KINDS:
            return self.relevance
        return None

    def review(self, *, surface, context, include_routing_updates=False):
        self.require_surface(**surface, mutation=False)
        snapshot = self.inspection.inspect(**surface, **context)
        entries, rows, states = {}, [], {}
        for item in snapshot.items:
            key = f"{item.owner_kind}:{item.owner_id}"
            owner, observation = self._owner(item), None
            state = "ready" if item.state == "ready" else "needs_attention"
            reason = next(iter(item.reason_codes), None)
            if owner is not None and (
                item.state in {"ready", "permissions"}
                or include_routing_updates
                and self.profiles.can_renew_router(item)
            ):
                try:
                    observation = owner.observe(item, context, surface)
                    if not observation.states:
                        raise ValueError("permission_review_empty")
                    for grant, current in observation.states.items():
                        if grant in states and states[grant] != current:
                            raise UpdatePermissionConflict("permissions_changed_during_review")
                        states[grant] = current
                    state = (
                        "ready"
                        if all(
                            record is not None and record.status.value == "active"
                            for record, _ in observation.states.values()
                        )
                        else "eligible"
                    )
                    reason = "routing_profile_renewal" if observation.renewal_revision else None
                except UpdatePermissionConflict:
                    raise
                except Exception:
                    observation, state, reason = None, "needs_attention", "review_required"
            entries[key] = (item, observation, reason)
            rows.append(
                dict(
                    owner_key=key,
                    owner_kind=item.owner_kind,
                    display_name=item.display_name,
                    state=state,
                    reason_code=reason,
                    target=asdict(item.target),
                    requirements=[] if observation is None else public_requirements(observation),
                    routing_destinations=[
                        dict(
                            family=row.candidate.family,
                            profile_id=row.candidate.preset_id,
                            profile_revision=row.candidate.preset_revision,
                        )
                        for row in observation.action[1].destinations
                        if row.resolved is not None
                    ]
                    if observation is not None and item.owner_kind == "routing_profile"
                    else [],
                )
            )
        self.require_surface(**surface, mutation=False)
        review = _Review(
            str(uuid4()),
            dict(surface),
            dict(context),
            self.clock() + _REVIEW_LIFETIME_SECONDS,
            entries,
            states,
            include_routing_updates,
        )
        with self.lock:
            self.reviews = {
                key: value
                for key, value in self.reviews.items()
                if self.clock() < value.deadline and value.surface != surface
            }
            self.reviews[review.identity] = review
        return dict(
            review_id=review.identity,
            expires_in_seconds=_REVIEW_LIFETIME_SECONDS,
            entries=rows,
            setup_complete=snapshot.complete,
        )

    def authorize(self, *, surface, review_id, owner_key, idempotency_key, renewed_destinations=()):
        # The entire local command is serialized; no concurrent consent continuation.
        if not self.lock.acquire(blocking=False):
            raise UpdatePermissionConflict("permission_review_busy")
        review = None
        current, owner = None, None
        dispatched = False
        confirmed = False
        try:
            self.require_surface(**surface, mutation=True)
            review = self.reviews.get(review_id)
            if (
                review is None
                or review.stopped
                or self.clock() >= review.deadline
                or review.surface != surface
                or owner_key not in review.entries
                or owner_key in review.completed
                or idempotency_key in review.used_keys
            ):
                raise UpdatePermissionConflict("permission_review_expired_or_changed")
            item, before, _ = review.entries[owner_key]
            owner = self._owner(item)
            if owner is None or before is None:
                raise UpdatePermissionConflict("permission_owner_needs_attention")
            review.used_keys.add(idempotency_key)
            revision = before.renewal_revision
            replacements = {}
            if renewed_destinations:
                if item.owner_kind != "routing_profile" or not review.include_routing_updates:
                    raise UpdatePermissionConflict("permission_owner_changed")
                replacements = reviewed_destination_replacements(
                    review.entries, renewed_destinations, review.context
                )
                revision = revision or new_preset_revision()
            renewal = {"renewal_revision": revision} if revision else {}
            current = owner.observe(item, review.context, surface, actionable=True, **renewal)
            expected = dict(review.initial_states)
            expected.update(review.produced_states)
            superseded = {}
            if replacements:
                require_reviewed_router(before.action[1], current.action[1], replacements)
                superseded = {
                    grant: expected[grant] for grant in before.states if grant not in current.states
                }
                # Only new revision-bound scopes can differ. A pre-existing grant or
                # revocation for one of those scopes requires a fresh review.
                for grant in current.states:
                    expected.setdefault(grant, (None, None))
            elif current.commitment != before.commitment:
                raise UpdatePermissionConflict("permission_owner_changed")
            actual = read_states(self.inspection.storage_provider, expected)
            if actual != expected or any(
                actual.get(grant) != value for grant, value in current.states.items()
            ):
                raise UpdatePermissionConflict("permission_grants_changed")
            self.require_surface(**surface, mutation=True)
            if self.clock() >= review.deadline:
                raise UpdatePermissionConflict("permission_review_expired_or_changed")
            already_active = all(
                record is not None and record.status.value == "active"
                for record, _ in current.states.values()
            )
            # Even active grants pass through the owner's exact transaction fence.
            dispatched = True

            def require_review_current(*, storage_session):
                self.require_surface(**surface, mutation=True, _storage_session=storage_session)
                if review.stopped or self.clock() >= review.deadline:
                    raise UpdatePermissionConflict("permission_review_expired_or_changed")
                if superseded and read_current_grant_set(
                    storage_session.scoped_permissions, superseded
                ) != tuple(superseded.values()):
                    raise UpdatePermissionConflict("permission_grants_changed")

            committed = owner.authorize(
                current, idempotency_key, surface, require_review_current=require_review_current
            )
            after = read_states(self.inspection.storage_provider, current.states)
            observed = {
                grant: ("missing" if record is None else record.status.value, revision)
                for grant, (record, revision) in after.items()
            }
            if committed != observed or any(
                record is None or record.status.value != "active" for record, _ in after.values()
            ):
                raise UpdatePermissionUnavailable("permission_outcome_unconfirmed")
            self.require_surface(**surface, mutation=True)
            review.produced_states.update(after)
            review.completed.add(owner_key)
            confirmed = True
            return dict(
                owner_key=owner_key, state="already_active" if already_active else "authorized"
            )
        except UpdatePermissionConflict:
            if review is not None:
                review.stopped = True
            raise
        except Exception:
            if review is not None:
                review.stopped = True
            if dispatched:
                raise UpdatePermissionUnavailable("permission_outcome_unconfirmed") from None
            raise UpdatePermissionConflict("permission_review_unavailable_or_changed") from None
        finally:
            try:
                if current is not None and owner is self.profiles and (confirmed or not dispatched):
                    try:
                        owner.release(current, surface)
                    except Exception:
                        # Cleanup cannot change an established grant outcome. The owner's
                        # bounded snapshot expires normally; no later batch step proceeds.
                        if review is not None:
                            review.stopped = True
            finally:
                self.lock.release()
