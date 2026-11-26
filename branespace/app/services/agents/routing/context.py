"""Canonical conversation custody for one independently admitted routing attempt."""

from dataclasses import dataclass, field

from branespace.app.services.agents.routing.inspection import RouterBinding
from branespace.app.services.agents.routing_profiles.authority import (
    checked_routing_grant_states,
    compaction_grants,
    compaction_grants_for_selection,
    compaction_record,
    require_active_routing_grants,
    require_routing_profile_authority,
    routing_profile_grant_requests,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.tools.authority.grants import read_current_grant_set
from branespace.app.services.models.context.journal import _require_owned
from branespace.app.services.models.context.sources import read_context_source
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionCancelled


@dataclass(frozen=True, slots=True)
class RoutingContextOwner:
    storage_provider: object
    principal: object
    conversation_id: str
    attempt_id: str
    profile: object
    binding: object
    generation_id: str
    progress_sink: object = None
    reasoning_effort: str | None = field(default=None, kw_only=True)
    prompt_observations: object | None = field(
        default=None, repr=False, compare=False, kw_only=True
    )
    memory_candidate_aliases: tuple[str, ...] = field(default=(), kw_only=True)

    @property
    def model_id(self):
        return self.binding.classifier.model_id

    @property
    def journal_parent(self):
        return {"routing_attempt_id": self.attempt_id}

    def require_current(self):
        with (
            self.storage_provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.binding.require_runtime_current(
                self.binding.home, self.binding.source_roots, storage_session=session
            )
            return self.require_in_session(session)

    def require_in_session(self, session, *, scope=None):
        session.require_coherent_read()
        if require_personal_scope(session) != self.principal:
            raise ContextBudgetError("routing context principal changed")
        _require_owned(session, self.conversation_id, self.principal, "core.conversation")
        attempt = session.routing_attempts.get(self.attempt_id)
        if attempt is None or attempt.cancellation_requested:
            raise CompactionCancelled("routing context cancelled")
        if (
            attempt.state not in {"reserved", "classifying"}
            or attempt.session_id != self.conversation_id
            or attempt.router_profile_id != self.profile.profile_id
            or attempt.router_profile_revision != self.profile.revision
            or session.routing_profiles.get(self.profile.profile_id) != self.profile
        ):
            raise ContextBudgetError("routing context binding changed")
        self.binding.require_session_current(session, scope=scope)
        store = session.scoped_permissions
        route = routing_profile_grant_requests(record=self.profile, binding=self.binding)
        try:
            record = self.compaction_record()
            grants, _ = compaction_grants(record, self.binding.runtime, session)
        except Exception:
            # Preserve the route owner's preceding refusal if selecting the
            # compactor also failed. No model or tool has been released.
            require_routing_profile_authority(store, record=self.profile, binding=self.binding)
            raise
        states = read_current_grant_set(
            store, tuple(request.grant for _, request, _, _ in (*route, *grants))
        )
        require_active_routing_grants(checked_routing_grant_states(route, states[: len(route)]))
        if any(
            grant is None or grant.status.value != "active"
            for grant, _ in checked_routing_grant_states(grants, states[len(route) :])
        ):
            raise ContextBudgetError("routing context permission required")
        return record

    def read_source(self, session, source, *, scope=None):
        return read_context_source(self, session, source, scope=scope)

    def compaction_record(self):
        record = compaction_record(self.profile, self.binding)
        if record is None:
            raise ContextBudgetError("deterministic routing has no model context")
        return record

    def currentness_selector(self):
        from branespace.kernel.ports.models.currentness import RoutingContextSelector

        return RoutingContextSelector(self.attempt_id, self.profile, self.generation_id)

    def currentness_grants(self, selection):
        compact, _ = compaction_grants_for_selection(self.compaction_record(), selection)
        return (
            *routing_profile_grant_requests(record=self.profile, binding=self.binding),
            *compact,
        )

    def require_closed_facts(self, facts):
        from branespace.app.services.models.context.provider import _require_scoped_context_grant
        from branespace.app.services.models.context.sources import _require_context_owner_facts
        from branespace.kernel.ports.models.currentness import RoutingContextFacts

        _require_context_owner_facts(self, facts, self.currentness_selector())
        if type(facts.owner) is not RoutingContextFacts:
            raise ContextBudgetError("routing context owner facts changed")
        attempt = facts.owner.attempt
        if attempt is None or attempt.cancellation_requested:
            raise CompactionCancelled("routing context cancelled")
        if (
            attempt.attempt_id != self.attempt_id
            or attempt.state not in {"reserved", "classifying"}
            or attempt.session_id != self.conversation_id
            or attempt.router_profile_id != self.profile.profile_id
            or attempt.router_profile_revision != self.profile.revision
            or facts.owner.profile != self.profile
        ):
            raise ContextBudgetError("routing context binding changed")
        publication = self.binding.runtime._publication_metadata
        if (
            publication is None
            or publication.storage_provider is not self.storage_provider
            or publication.home != self.binding.home
            or publication.history != facts.history
            or publication.cursor not in facts.request.authority.runtime_cursors
        ):
            raise ContextBudgetError("routing context publication changed")
        settings = dict(facts.authority.settings)
        if self.binding.plugin_id not in settings:
            raise ContextBudgetError("routing context settings unavailable")
        snapshot = settings[self.binding.plugin_id]
        if (
            (None if snapshot is None else snapshot.revision) != self.binding.settings_revision
            or snapshot is not None
            and (
                snapshot.manifest_digest != self.binding.manifest_digest
                or snapshot.settings != self.binding.plugin_settings["settings"]
            )
        ):
            raise ContextBudgetError("routing context settings changed")
        for _, request, _, _ in routing_profile_grant_requests(
            record=self.profile, binding=self.binding
        ):
            _require_scoped_context_grant(facts.authority, request.grant, request.authority_scope)
        return self.compaction_record()

    def require_compaction_grants(self, facts, selection):
        from branespace.app.services.models.context.provider import _require_scoped_context_grant

        requests, _ = compaction_grants_for_selection(self.compaction_record(), selection)
        for _, request, _, _ in requests:
            _require_scoped_context_grant(facts.authority, request.grant, request.authority_scope)

    def validate_source(self, session, scope, source):
        session.require_participants(scope)
        self.read_source(session, source, scope=scope)


_ROUTING_PROFILE_AUTHORITY = RoutingContextOwner.require_in_session
_ROUTING_SOURCE_VALIDATOR = RoutingContextOwner.validate_source
_ROUTING_HISTORY_METHODS = (
    ("read_source", RoutingContextOwner.read_source),
    ("require_in_session", _ROUTING_PROFILE_AUTHORITY),
)

_ROUTING_BINDING_METHODS = tuple(
    (name, getattr(RouterBinding, name))
    for name in (
        "require_current",
        "require_runtime_current",
        "require_session_current",
    )
)
_ROUTING_CLOSED_FACTS = RoutingContextOwner.require_closed_facts


def read_routing_context_current(*, owner, binding, request, storage_session=None, changes=None):
    """One fresh closed acquisition for the original routing and Context owners.

    The existing Context contract already includes routing Profile, settings,
    classifier/disclosure grants, cancellation and the complete runtime suffix.
    Reapply host policy to those facts after cleanup instead of acquiring the
    same evidence through scalar readers first. Custom owners retain their path.
    """
    from branespace.app.services.extensions.runtime.loading.queries import (
        _revalidate_exact_provider_runtime_route,
    )
    from branespace.app.services.extensions.runtime.mounted.observations import (
        _require_publication_changes,
    )
    from branespace.app.services.models.context.provider import _require_scoped_context_grant
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityFacts
    from branespace.kernel.ports.models.currentness import (
        ContextCurrentnessFacts,
        ContextCurrentnessRequest,
        RoutingContextFacts,
    )

    if (
        type(owner) is not RoutingContextOwner
        or type(binding) is not RouterBinding
        or any(
            getattr(RouterBinding, name) is not method for name, method in _ROUTING_BINDING_METHODS
        )
        or RoutingContextOwner.require_closed_facts is not _ROUTING_CLOSED_FACTS
        or RoutingContextOwner.require_in_session is not _ROUTING_PROFILE_AUTHORITY
    ):
        return NotImplemented
    publication = binding.runtime._publication_metadata
    if (
        type(request) is not ContextCurrentnessRequest
        or publication is None
        or binding.publication is None
        or owner.storage_provider is not binding.storage_provider
        or owner.binding.runtime is not binding.runtime
        or request.principal != owner.principal
        or request.conversation_id != owner.conversation_id
        or request.owner != owner.currentness_selector()
        or request.history != publication.history
        or publication.cursor not in request.authority.runtime_cursors
        or binding.plugin_id not in request.authority.settings_plugin_ids
    ):
        raise ContextBudgetError("routing context selectors changed")
    grants = routing_profile_grant_requests(record=owner.profile, binding=binding)
    if any(value.grant not in request.authority.scoped_grants for _, value, _, _ in grants):
        raise ContextBudgetError("routing context grants unavailable")

    def require_local():
        if binding.runtime._publication_metadata is not publication:
            raise ContextBudgetError("routing context publication changed")
        for route in (
            binding.route,
            None if binding.classifier is None else binding.classifier.route,
        ):
            if route is not None:
                _revalidate_exact_provider_runtime_route(
                    runtime_snapshot=binding.runtime, seal=route
                )
        binding.publication._require_local_identity(
            runtime_snapshot=binding.runtime,
            home=binding.home,
            plugin_source_roots=binding.source_roots,
        )

    require_local()
    if storage_session is None:
        from branespace.app.services.governance.permissions.storage import (
            read_published_scoped_admission,
        )

        joined = read_published_scoped_admission(
            binding.home,
            storage_provider=owner.storage_provider,
            runtime_loading_result=binding.runtime,
            selectors=tuple(grant.grant for _, grant, _, _ in grants),
            context=request,
        )
        if joined is NotImplemented:
            facts = owner.storage_provider.context_currentness_facts(request)
        else:
            _, facts = joined
    else:
        facts = storage_session.context_currentness_facts(request, scope=None)
    require_local()
    if (
        type(facts) is not ContextCurrentnessFacts
        or facts.request != request
        or type(facts.authority) is not RuntimeAuthorityFacts
        or facts.authority.request != request.authority
        or len(facts.authority.runtime_changes) != len(request.authority.runtime_cursors)
        or tuple(key for key, _ in facts.authority.settings)
        != request.authority.settings_plugin_ids
        or tuple(value.selector for value in facts.authority.scoped_grants)
        != request.authority.scoped_grants
        or facts.authority.permissions is not None
    ):
        raise ContextBudgetError("routing context facts changed")
    for cursor, change in zip(
        request.authority.runtime_cursors, facts.authority.runtime_changes, strict=True
    ):
        _require_publication_changes(cursor, change)
        if change.invalidate_all or change.changed_keys:
            raise ContextBudgetError("routing context runtime changed")
    if type(facts.owner) is not RoutingContextFacts:
        raise ContextBudgetError("routing context owner changed")
    if changes is not None and facts.owner.profile != owner.profile:
        changes("failed", "routing_profile_changed")
    settings = dict(facts.authority.settings)[binding.plugin_id]
    if (
        changes is not None
        and (None if settings is None else settings.revision) != binding.settings_revision
    ):
        changes("failed", "routing_settings_changed")
    if (
        (None if settings is None else settings.revision) != binding.settings_revision
        or settings is not None
        and (
            settings.manifest_digest != binding.manifest_digest
            or settings.settings != binding.plugin_settings["settings"]
        )
    ):
        raise ContextBudgetError("routing context settings changed")
    owner.require_closed_facts(facts)
    for _, grant, _, _ in grants:
        _require_scoped_context_grant(facts.authority, grant.grant, grant.authority_scope)
    return facts
